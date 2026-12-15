"""Runs the stages in order and saves every intermediate artifact."""
import os
from pathlib import Path

from . import ingest
from .classify import match_articles, run_triage
from .consistency import artifact_errors, decision_errors, duplicate_errors, rule_errors
from .dedup import find_duplicates
from .fallback import apply_duplicates, enforce
from .io_utils import read_json, safe_filename, sha256_file, write_json
from .llm import LLMClient
from .preprocess import preprocess
from .respond import response_input, run_responses
from .rules import apply_rules
from .stages import StageMachine
from .vocab import CONFIDENCE_THRESHOLD, DUPLICATE_THRESHOLD

ROOT = Path(__file__).resolve().parent.parent
GENERATED = ("preprocessed_tickets.json", "rule_decisions.json", "triage_output.json", "duplicates.json",
             "final_results.json", "fallback_audit.json", "evaluation_report.json", "llm_calls.jsonl",
             "run_manifest.json", "review.html")


class PipelineError(RuntimeError):
    pass


def clear_outputs(out):
    """Remove results of an earlier run, so stale files can never pass as new ones."""
    for name in GENERATED:
        (out / name).unlink(missing_ok=True)
    if (out / "responses").is_dir():
        for path in (out / "responses").glob("*.json"):
            path.unlink()


def run(input_path, out_dir, provider, model=None, replay=False):
    input_path, out = Path(input_path).resolve(), Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    clear_outputs(out)

    manifest = {"status": "RUNNING", "input_path": os.path.relpath(input_path, out) if input_path.drive == out.drive else str(input_path),
                "input_sha256": None, "provider": provider, "model": model, "replay": replay,
                "confidence_threshold": CONFIDENCE_THRESHOLD, "duplicate_threshold": DUPLICATE_THRESHOLD,
                "stage_history": []}

    def save_manifest(history):
        manifest["stage_history"] = history
        write_json(out / "run_manifest.json", manifest)

    stages = StageMachine(save_manifest)
    try:
        return _run(stages, manifest, input_path, out, provider, model, replay)
    except Exception as exc:
        manifest["status"], manifest["error"] = "FAILED", f"{type(exc).__name__}: {exc}"
        save_manifest(stages.history)
        raise


def _run(stages, manifest, input_path, out, provider, model, replay):
    rows = ingest.load_raw(input_path)
    manifest["input_sha256"] = sha256_file(input_path)
    stages.advance("TICKETS_LOADED")

    tickets = ingest.validate(rows)
    stages.advance("INPUT_VALIDATED")

    preps = [preprocess(t) for t in tickets]
    write_json(out / "preprocessed_tickets.json", preps)
    stages.advance("PREPROCESSING_COMPLETE")

    rules = {p["ticket_id"]: apply_rules(p) for p in preps}
    write_json(out / "rule_decisions.json", list(rules.values()))
    stages.advance("RULES_APPLIED")

    # Stage 1 LLM call, then rules are enforced on top of whatever the model said.
    client = LLMClient(provider, model, out, replay)
    manifest["model"] = client.model
    articles = read_json(ROOT / "help_articles.json")
    matched = {p["ticket_id"]: match_articles(p, articles) for p in preps}
    triage = run_triage(client, preps, rules, matched)
    finals, audit, triage_records = {}, [], []
    for ticket_id, result in triage.items():
        audit += [{"ticket_id": ticket_id, "check": "vocabulary_repair", **r} for r in result["repairs"]]
        final, changes = enforce(rules[ticket_id], result["record"], bool(matched[ticket_id]),
                                 result["source"] != "default_no_llm_answer")
        audit += changes
        finals[ticket_id] = final
        triage_records.append({**final, "source": result["source"], "repaired_fields": [r["field"] for r in result["repairs"]],
                               "llm_proposed": {k: v for k, v in result["record"].items() if k != "ticket_id"}})
    write_json(out / "triage_output.json", triage_records)
    stages.advance("LLM_TRIAGE_COMPLETE")

    groups = find_duplicates(preps)
    audit += apply_duplicates(finals, groups)
    write_json(out / "duplicates.json", groups)
    stages.advance("DEDUP_CHECK_COMPLETE")

    # Stage 2 LLM calls. Not allowed before routing, policy and duplicate checks are done.
    stages.require("DEDUP_CHECK_COMPLETE")
    items = [response_input(p, rules[p["ticket_id"]], finals[p["ticket_id"]], matched[p["ticket_id"]]) for p in preps]
    artifacts, draft_audit = run_responses(client, items, finals, groups)
    audit += draft_audit
    for ticket_id, artifact in artifacts.items():
        write_json(out / "responses" / safe_filename(ticket_id), artifact)
    write_json(out / "fallback_audit.json", audit)
    stages.advance("RESPONSE_GENERATION_COMPLETE")

    results = [_combine(p, rules[p["ticket_id"]], triage[p["ticket_id"]], finals[p["ticket_id"]],
                        groups, artifacts[p["ticket_id"]], audit) for p in preps]
    errors = duplicate_errors(groups, finals)
    for result in results:
        errors += decision_errors(result) + rule_errors(result, rules[result["ticket_id"]])
        errors += artifact_errors(result, artifacts[result["ticket_id"]])
    if errors:
        raise PipelineError("Refusing to finalise: " + "; ".join(errors))
    stages.advance("VALIDATION_COMPLETE")

    write_json(out / "final_results.json", results)
    manifest["status"], manifest["failed_llm_calls"] = "COMPLETE", client.failed_calls
    stages.advance("RESULTS_FINALISED")
    return results, client


def _combine(prep, rule, triage, final, groups, artifact, audit):
    ticket_id = prep["ticket_id"]
    group = next((g for g in groups if ticket_id in g["ticket_ids"]), None)
    note = None
    if group:
        others = ", ".join(t for t in group["ticket_ids"] if t != ticket_id)
        note = (f"Possible duplicate of {others}. A human can link or merge these instead of handling each one. "
                f"Suggested primary: {group['recommended_primary_ticket']}.")
    return {
        "ticket_id": ticket_id,
        "final_queue": final["final_queue"],
        "priority": final["priority"],
        "resolution_mode": final["resolution_mode"],
        "policy_flags": final["policy_flags"],
        "duplicate_group_id": group["group_id"] if group else None,
        "duplicate_note": note,
        "response_artifact": f"responses/{safe_filename(ticket_id)}",
        "human_review_required": final["resolution_mode"] == "human_escalation",
        "confidence": final["confidence"],
        "reason": final["reason"],
        "missing_information": final["missing_information"],
        "preprocessing": {k: prep[k] for k in ("preview", "detected_language", "subject_missing", "char_length",
                                               "fingerprint", "rule_signals", "input_issues")},
        "rules": {k: rule[k] for k in ("initial_queue", "topic_queue", "priority", "policy_flags",
                                       "force_human_review", "rule_evidence")},
        "llm_proposed": {k: triage["record"][k] for k in ("final_queue", "priority", "resolution_mode",
                                                          "policy_flags", "confidence")},
        "overrides": [{k: a[k] for k in ("check", "field", "before", "after", "reason")}
                      for a in audit if a["ticket_id"] == ticket_id],
        "response_type": artifact["artifact_type"],
        "response_generated_by": artifact["generated_by"],
    }
