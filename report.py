#!/usr/bin/env python3
"""Review results. Table: report.py   One ticket: report.py --ticket T-1001   Web page: report.py --html"""
import argparse
import sys
from html import escape
from pathlib import Path

from triage.io_utils import read_json
from triage.pipeline import ROOT

CSS = """body{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1d2530;background:#f6f7f9}
details{background:#fff;border:1px solid #d9dee5;border-radius:6px;margin:.5rem 0;padding:.6rem .9rem}
summary{cursor:pointer}summary b{display:inline-block;min-width:5rem}.tag{font-size:13px;padding:1px 7px;border-radius:4px;background:#e8ecf1;margin-left:.3rem}
.urgent,.high{background:#fbdcd6}.human_escalation{background:#fdeccb}.auto_reply{background:#d8f0dd}
pre{white-space:pre-wrap;font:inherit;background:#f6f7f9;padding:.7rem;border-radius:4px}h3{font-size:14px;margin:.8rem 0 .2rem}
input{font:inherit;padding:.4rem .6rem;width:100%;box-sizing:border-box;border:1px solid #b9c1cc;border-radius:6px}"""


def table(results):
    print(f"{'TICKET':<10} {'QUEUE':<18} {'PRIORITY':<9} {'MODE':<17} {'CONF':<5} {'DUP':<6} FLAGS")
    for r in results:
        print(f"{r['ticket_id']:<10} {r['final_queue']:<18} {r['priority']:<9} {r['resolution_mode']:<17} "
              f"{r['confidence']:<5} {r['duplicate_group_id'] or '-':<6} {', '.join(r['policy_flags'])}")


def detail(r, artifact):
    print(f"{r['ticket_id']}: {r['preprocessing']['preview']}\n")
    print(f"Queue {r['final_queue']}, priority {r['priority']}, mode {r['resolution_mode']}, flags {', '.join(r['policy_flags'])}")
    print(f"Reason: {r['reason']}\nRule evidence: {'; '.join(r['rules']['rule_evidence'])}")
    for o in r["overrides"]:
        print(f"Override [{o['check']}] {o['field']}: {o['before']} -> {o['after']} ({o['reason']})")
    if r["duplicate_note"]:
        print(r["duplicate_note"])
    print(f"\n{artifact['artifact_type']} ({artifact['language']}, by {artifact['generated_by']})\nSubject: {artifact['subject']}\n{artifact['content']}")


def html_page(results, artifacts, groups):
    """Ticket text is untrusted, so everything goes through escape()."""
    def tag(value):
        return f'<span class="tag {escape(str(value))}">{escape(str(value))}</span>'
    parts = [f"<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>Ticket review</title><style>{CSS}</style>",
             f"<h1>Ticket review</h1><p>{len(results)} tickets, {sum(r['human_review_required'] for r in results)} need a human, {len(groups)} duplicate groups.</p>",
             "<input id='q' aria-label='Filter tickets' placeholder='Filter by text, queue, flag or priority'>"]
    for r in results:
        a = artifacts[r["ticket_id"]]
        tags = "".join(tag(v) for v in [r["final_queue"], r["priority"], r["resolution_mode"],
                                        *[f for f in r["policy_flags"] if f != "none"], *([r["duplicate_group_id"]] if r["duplicate_group_id"] else [])])
        overrides = "".join(f"<li>{escape(o['check'])}: {escape(o['field'])} {escape(str(o['before']))} to {escape(str(o['after']))}. {escape(o['reason'])}</li>" for o in r["overrides"])
        parts.append(f"<details><summary><b>{escape(r['ticket_id'])}</b> {escape(r['preprocessing']['preview'])} {tags}</summary>"
                     f"<h3>Decision</h3><p>{escape(r['reason'])} Confidence {r['confidence']}.</p>"
                     f"<h3>Rule evidence</h3><p>{escape('; '.join(r['rules']['rule_evidence']))}</p>"
                     + (f"<h3>Overrides</h3><ul>{overrides}</ul>" if overrides else "")
                     + (f"<h3>Duplicate</h3><p>{escape(r['duplicate_note'])}</p>" if r["duplicate_note"] else "")
                     + f"<h3>{escape(a['artifact_type'])} ({escape(a['language'])}, by {escape(a['generated_by'])})</h3><pre><b>{escape(a['subject'])}</b>\n\n{escape(a['content'])}</pre></details>")
    parts.append("<script>q.oninput=()=>document.querySelectorAll('details').forEach(d=>d.hidden=!d.textContent.toLowerCase().includes(q.value.toLowerCase()))</script></html>")
    return "\n".join(parts)


def main():
    parser = argparse.ArgumentParser(description="Inspect triage results.")
    parser.add_argument("--out", default=str(ROOT))
    parser.add_argument("--ticket", help="show one ticket in full")
    parser.add_argument("--html", action="store_true", help="write review.html")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    if not (out / "final_results.json").exists():
        print("final_results.json not found. Run the pipeline first.", file=sys.stderr)
        return 2
    results = read_json(out / "final_results.json")
    artifacts = {r["ticket_id"]: read_json(out / r["response_artifact"]) for r in results}
    if args.ticket:
        match = next((r for r in results if r["ticket_id"] == args.ticket), None)
        if not match:
            print(f"No ticket {args.ticket}", file=sys.stderr)
            return 2
        detail(match, artifacts[args.ticket])
    elif args.html:
        (out / "review.html").write_text(html_page(results, artifacts, read_json(out / "duplicates.json")), encoding="utf-8")
        print(f"Wrote {out / 'review.html'}")
    else:
        table(results)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    sys.exit(main())
