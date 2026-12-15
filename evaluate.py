#!/usr/bin/env python3
"""Quality report for a finished run. validate.py asks "is it correct?", this asks "is it any good?"."""
import argparse
import sys
from collections import Counter
from pathlib import Path

from triage.draft_checks import check_escalation, check_reply
from triage.io_utils import read_json, read_jsonl, write_json
from triage.pipeline import ROOT
from triage.preprocess import content_tokens
from triage.vocab import DRAFT_LANGUAGES, HIGH_RISK_FLAGS, PRIORITIES


def evaluate(out):
    finals = read_json(out / "final_results.json")
    preps = {p["ticket_id"]: p for p in read_json(out / "preprocessed_tickets.json")}
    groups, audit = read_json(out / "duplicates.json"), read_json(out / "fallback_audit.json")
    logs = read_jsonl(out / "llm_calls.jsonl")
    responses = {r["ticket_id"]: read_json(out / r["response_artifact"]) for r in finals}
    articles = read_json(ROOT / "help_articles.json")
    replies = [r for r in finals if r["response_type"] == "customer_reply"]
    notes = [r for r in finals if r["response_type"] == "escalation_summary"]
    checks = []

    def check(name, failures):
        checks.append({"check": name, "passed": not failures, "failures": failures})

    check("every ticket appears in final results", sorted(set(preps) ^ {r["ticket_id"] for r in finals}))
    check("no high-risk ticket is auto_reply",
          [r["ticket_id"] for r in finals if set(r["policy_flags"]) & HIGH_RISK_FLAGS and r["resolution_mode"] == "auto_reply"])
    check("all priorities are valid", [r["ticket_id"] for r in finals if r["priority"] not in PRIORITIES])
    check("duplicate groups reference existing tickets", [t for g in groups for t in g["ticket_ids"] if t not in preps])
    check("reply language is allowed and matches the ticket",
          [r["ticket_id"] for r in replies if responses[r["ticket_id"]]["language"] not in DRAFT_LANGUAGES
           or responses[r["ticket_id"]]["language"] != preps[r["ticket_id"]]["reply_language"]])
    check("empty subject lines are handled",
          [i for i, p in preps.items() if p["subject_missing"] and not (p["display_subject"] and responses[i]["subject"])])
    check("escalation summaries have a next step",
          [f"{r['ticket_id']}: {e}" for r in notes for a in [responses[r["ticket_id"]]]
           for e in check_escalation(a["subject"], a.get("summary", ""), a.get("suggested_next_step", ""))])
    failures = []
    for r in replies:
        a, p = responses[r["ticket_id"]], preps[r["ticket_id"]]
        item = {"message": p["clean_message"], "reply_language": p["reply_language"], "resolution_mode": r["resolution_mode"],
                "help_articles": [{"text": x[p["reply_language"]]} for x in articles]}
        failures += [f"{r['ticket_id']}: {e}" for e in check_reply(a["subject"], a["content"], item)]
    check("replies make no false claims or promises and ask questions when needed", failures)
    generic = []
    for r in replies:
        p = preps[r["ticket_id"]]
        ticket_words = set(content_tokens(p["normalized_text"]))
        a = responses[r["ticket_id"]]
        if ticket_words and not ticket_words & {w for w in content_tokens(f"{a['subject']} {a['content']}".lower().replace('"', " "))}:
            generic.append(r["ticket_id"])
    check("replies mention something from the ticket", generic)

    total = len(finals) or 1
    return {
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "metrics": {
            "tickets": len(finals),
            "by_resolution_mode": dict(sorted(Counter(r["resolution_mode"] for r in finals).items())),
            "by_queue": dict(sorted(Counter(r["final_queue"] for r in finals).items())),
            "human_review_rate": round(sum(r["human_review_required"] for r in finals) / total, 3),
            "average_llm_confidence": round(sum(r["llm_proposed"]["confidence"] for r in finals) / total, 3),
            "tickets_changed_by_rules": len({a["ticket_id"] for a in audit}),
            "overrides_by_check": dict(sorted(Counter(a["check"] for a in audit).items())),
            "template_fallbacks": sum(r["response_generated_by"] == "template_fallback" for r in finals),
            "llm_calls": len(logs), "failed_llm_calls": sum(l["status"] == "error" for l in logs),
            "providers": sorted({f"{l['provider']}/{l['model']}" for l in logs}),
        },
        "limits": "These are heuristics. They do not prove that a queue or a draft is right. That needs human-labelled tickets.",
    }


def main():
    parser = argparse.ArgumentParser(description="Write evaluation_report.json.")
    parser.add_argument("--out", default=str(ROOT))
    out = Path(parser.parse_args().out).resolve()
    if not (out / "final_results.json").exists():
        print("final_results.json not found. Run the pipeline first.", file=sys.stderr)
        return 2
    report = evaluate(out)
    write_json(out / "evaluation_report.json", report)
    for c in report["checks"]:
        print(f"[{'PASS' if c['passed'] else 'FAIL'}] {c['check']}" + (f": {c['failures']}" if c["failures"] else ""))
    for key, value in report["metrics"].items():
        print(f"{key}: {value}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    sys.exit(main())
