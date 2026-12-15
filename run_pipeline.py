#!/usr/bin/env python3
"""Run the ticket triage pipeline. Try: python run_pipeline.py --help"""
import argparse
import sys
from collections import Counter

from triage.ingest import InputError
from triage.io_utils import load_dotenv
from triage.llm import DEFAULT_MODELS, LLMConfigError, choose_provider
from triage.pipeline import ROOT, PipelineError, run


def main():
    parser = argparse.ArgumentParser(description="Triage a batch of support tickets.")
    parser.add_argument("--input", default=str(ROOT / "tickets.jsonl"), help="ticket file (default: tickets.jsonl)")
    parser.add_argument("--out", default=str(ROOT), help="where to write artifacts (default: this folder)")
    parser.add_argument("--provider", choices=list(DEFAULT_MODELS), help="default: first API key found, else offline_stub")
    parser.add_argument("--model", help="model name, overrides LLM_MODEL")
    parser.add_argument("--replay", action="store_true", help="reuse recorded LLM answers, make no network calls")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    try:
        provider = "offline_stub" if args.replay else choose_provider(args.provider)
        if args.replay:
            print("Replay: using recorded answers from llm_recordings/")
        elif provider == "offline_stub":
            print("WARNING: no LLM in use. Running the offline stub (keywords and templates).\n"
                  "         Set GEMINI_API_KEY, OPENAI_API_KEY or ANTHROPIC_API_KEY for a real model.")
        results, client = run(args.input, args.out, provider, args.model, args.replay)
    except (InputError, LLMConfigError, PipelineError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 2
    if not args.replay:
        print(f"Provider: {provider}, model: {client.model}")
    print(f"Tickets: {len(results)}")
    for field in ("resolution_mode", "final_queue"):
        print(f"{field}: " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(r[field] for r in results).items())))
    if client.failed_calls:
        print(f"WARNING: {client.failed_calls} LLM calls failed. Affected tickets used safe fallbacks. See llm_calls.jsonl.")
    print("Done. Next: python validate.py")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    sys.exit(main())
