#!/usr/bin/env python3
"""Check the artifacts on disk. Exit code 0 means every check passed.

It does not trust the pipeline: preprocessing, rules and duplicates are computed again
from the ticket file and compared with what was saved.
"""
import argparse
import json
import sys
from pathlib import Path

from triage import ingest
from triage.consistency import artifact_errors, decision_errors, duplicate_errors, rule_errors
from triage.dedup import find_duplicates
from triage.io_utils import read_json, read_jsonl, sha256_file
from triage.pipeline import ROOT
from triage.preprocess import preprocess
from triage.rules import apply_rules
from triage.stages import STAGES

REQUIRED = ("preprocessed_tickets.json", "rule_decisions.json", "triage_output.json", "duplicates.json",
            "final_results.json", "llm_calls.jsonl", "run_manifest.json", "fallback_audit.json")
LOG_FIELDS = ("stage", "ticket_ids", "timestamp", "provider", "model", "prompt_hash", "input_artifacts", "output_artifact")


def run_checks(out):
    checks = []

    def check(name, errors):
        checks.append((name, errors))
        return not errors

    missing = [n for n in REQUIRED if not (out / n).exists()] + ([] if (out / "responses").is_dir() else ["responses/"])
    if not check("required artifacts exist", [f"missing {n}" for n in missing]):
        return checks

    manifest = read_json(out / "run_manifest.json")
    source = (out / manifest["input_path"]).resolve()
    try:
        tickets = ingest.validate(ingest.load_raw(source))
        check("input JSONL parses", [])
    except ingest.InputError as exc:
        check("input JSONL parses", [str(exc)])
        return checks
    ids = [t["ticket_id"] for t in tickets]
    check("artifacts belong to the current ticket file",
          [] if sha256_file(source) == manifest["input_sha256"] else ["ticket file changed since the run, run the pipeline again"])

    preps, rules = read_json(out / "preprocessed_tickets.json"), read_json(out / "rule_decisions.json")
    triage, groups = read_json(out / "triage_output.json"), read_json(out / "duplicates.json")
    finals, logs = read_json(out / "final_results.json"), read_jsonl(out / "llm_calls.jsonl")

    # Stage order
    history = manifest["stage_history"]
    names, times = [h["stage"] for h in history], {h["stage"]: h["at"] for h in history}
    check("all stages ran in order", [] if names == list(STAGES) and manifest["status"] == "COMPLETE"
          and [h["at"] for h in history] == sorted(h["at"] for h in history) else [f"history is {names}"])
    check("LLM call logs have every field", [f"record {i}: missing {f}" for i, r in enumerate(logs, 1) for f in LOG_FIELDS if f not in r])
    stage1 = [r for r in logs if r.get("stage", "").startswith("stage1")]
    stage2 = [r for r in logs if r.get("stage", "").startswith("stage2")]
    errors = []
    if not stage1 or set(ids) - {t for r in stage1 for t in r["ticket_ids"]}:
        errors.append("stage 1 logs do not cover every ticket")
    by_llm = {r["ticket_id"] for r in finals if r.get("response_generated_by") != "duplicate_rule"}
    if by_llm - {t for r in stage2 for t in r["ticket_ids"]}:
        errors.append("stage 2 logs do not cover every generated response")
    check("LLM calls are logged for both stages", errors)
    check("preprocessing and rules finished before LLM triage",
          [f"{r['stage']} at {r['timestamp']} is too early" for r in stage1 if r["timestamp"] < times.get("RULES_APPLIED", "~")])
    check("responses started after routing, policy and duplicate checks",
          [f"{r['stage']} at {r['timestamp']} is too early" for r in stage2 if r["timestamp"] < times.get("DEDUP_CHECK_COMPLETE", "~")])

    # Reproducible stages
    fresh = [preprocess(t) for t in tickets]
    check("preprocessing is reproducible", [] if fresh == preps else ["saved preprocessing differs from a fresh run"])
    check("rules are reproducible", [] if [apply_rules(p) for p in fresh] == rules else ["saved rules differ from a fresh run"])
    check("duplicates are reproducible", [] if find_duplicates(fresh) == groups else ["saved duplicates differ from a fresh run"])

    # Decisions
    check("every ticket has one triage record", [] if [r["ticket_id"] for r in triage] == ids else ["ticket ids do not match the input"])
    if not check("every ticket has one final result", [] if [r["ticket_id"] for r in finals] == ids else ["ticket ids do not match the input"]):
        return checks
    check("triage output uses allowed values and never auto-answers flagged tickets", [e for r in triage for e in decision_errors(r)])
    vocabulary_ok = check("final results use allowed values and never auto-answer flagged tickets", [e for r in finals for e in decision_errors(r)])
    if vocabulary_ok:
        rule_by_id = {r["ticket_id"]: r for r in rules}
        check("final results respect the rules", [e for r in finals for e in rule_errors(r, rule_by_id[r["ticket_id"]])])
    errors = []
    triage_by_id = {r["ticket_id"]: r for r in triage}
    for r in finals:
        before = triage_by_id.get(r["ticket_id"], {})
        for field in ("final_queue", "priority", "policy_flags", "resolution_mode"):
            logged = any(o["check"] == "duplicate" and o["field"] == field for o in r["overrides"])
            if r[field] != before.get(field) and not logged:
                errors.append(f"{r['ticket_id']}: {field} changed after triage without an audit entry")
        if r["human_review_required"] != (r["resolution_mode"] == "human_escalation"):
            errors.append(f"{r['ticket_id']}: human_review_required does not match resolution_mode")
    check("changes after triage are explained", errors)

    # Duplicates and responses
    errors = duplicate_errors(groups, ids)
    group_of = {t: g["group_id"] for g in groups for t in g["ticket_ids"]}
    errors += [f"{r['ticket_id']}: wrong duplicate_group_id" for r in finals if r["duplicate_group_id"] != group_of.get(r["ticket_id"])]
    check("duplicate references are consistent", errors)
    errors = []
    for r in finals:
        path = (out / r["response_artifact"]).resolve()
        if path.parent != (out / "responses").resolve() or not path.exists():
            errors.append(f"{r['ticket_id']}: no artifact at {r['response_artifact']}")
        else:
            errors += artifact_errors(r, read_json(path))
    check("every ticket has a valid response artifact", errors)
    return checks


def main():
    parser = argparse.ArgumentParser(description="Validate pipeline artifacts.")
    parser.add_argument("--out", default=str(ROOT), help="artifact folder (default: this folder)")
    out = Path(parser.parse_args().out).resolve()
    try:
        checks = run_checks(out)
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as exc:
        checks = [("artifacts are well formed", [f"{type(exc).__name__}: {exc}"])]
    for name, errors in checks:
        print(f"[{'FAIL' if errors else 'PASS'}] {name}")
        for error in errors[:10]:
            print(f"       - {error}")
    failed = sum(bool(errors) for _, errors in checks)
    print(f"\n{len(checks) - failed} of {len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    sys.exit(main())
