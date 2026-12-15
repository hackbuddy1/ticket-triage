# Support Ticket Triage Pipeline

Reads support tickets, applies safety rules in code, uses an LLM for classification and drafting only, and saves every step. See `SPEC.md` for the design and the reasons behind it.

## Run it

Tested on Python 3.11 and 3.13. There is nothing to install.

```
python run_pipeline.py
python validate.py
python evaluate.py
python report.py --html
python -m unittest
```

`report.py` alone prints a table, and `report.py --ticket T-1008` shows one ticket in full.

## Use a real LLM

Copy `.env.example` to `.env` and set one key: `GEMINI_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`. Set `LLM_MODEL` to change the model.

**Without a key the pipeline runs an offline stub.** The stub is keyword logic and templates, not a language model. It exists so the pipeline can be run and tested anywhere. It prints a warning, and the logs show `offline_stub` as the provider.

## Use other tickets

Replace `tickets.jsonl` and run again, or keep both:

```
python run_pipeline.py --input fixtures.jsonl --out runs/fixture
python validate.py --out runs/fixture
```

## Replay

Each prompt and raw answer is saved in `llm_recordings/`. `python run_pipeline.py --replay` runs all the code again using those answers, with no network calls, and gives the same decisions and drafts. If the tickets or prompts changed, replay stops with an error instead of guessing.

## Outputs

| File | Content |
|---|---|
| `preprocessed_tickets.json` | Cleaned text, language, fingerprint, signals |
| `rule_decisions.json` | Rule queue, priority, flags, evidence |
| `triage_output.json` | Triage after rules are enforced. `llm_proposed` keeps the model's answer |
| `duplicates.json` | Duplicate groups |
| `responses/` | One reply draft or escalation summary per ticket |
| `final_results.json` | Everything combined |
| `fallback_audit.json` | Each change made to a model answer, and why |
| `llm_calls.jsonl` | One record per LLM call |
| `run_manifest.json` | Stage order, timestamps, input hash |
| `evaluation_report.json` | Quality checks and metrics |

## Code map

| File in `triage/` | Job |
|---|---|
| `vocab.py`, `stages.py` | Allowed values, stage order |
| `ingest.py`, `preprocess.py`, `signals.py`, `rules.py` | Deterministic steps before the LLM |
| `llm.py`, `prompts.py`, `stub.py` | LLM access, prompts, offline stub |
| `classify.py`, `fallback.py` | Stage 1 triage, then rule enforcement |
| `dedup.py` | Duplicate detection |
| `respond.py`, `draft_checks.py`, `templates.py` | Stage 2 drafts, safety checks, safe wording |
| `consistency.py`, `pipeline.py` | Final invariants, stage runner |

## Known limits

- Keyword rules cover English and Spanish only, and can miss unusual wording or misspellings. The LLM can add a flag the rules missed. Other languages always go to a human.
- Near-duplicates that use different words are not found.
- `help_articles.json` is sample content. Replace it with real product help before use.
- The confidence threshold (0.70) and duplicate threshold (0.80) are starting values. They need tuning on labelled tickets.
- `evaluate.py` uses heuristics. It does not measure whether the chosen queue is right.
