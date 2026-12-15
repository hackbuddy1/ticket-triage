# Support Ticket Triage Pipeline: Spec and Design Notes

## 1. Goal

Read a batch of support tickets from `tickets.jsonl` and produce, for every ticket, a queue, a priority, a resolution mode, policy flags, and either a customer reply draft or an escalation summary for a human.

The main idea: **code decides what is safe, the LLM only helps with judgement and wording.** If the LLM is wrong, slow, or returns rubbish, the result must still be safe.

Out of scope: sending replies, merging tickets, reading attachment contents, login or deployment.

## 2. Who does what

| Task | Owner | Reason |
|---|---|---|
| Parsing, cleaning, language, fingerprints | Code | Must be repeatable |
| Abuse, fraud, takeover, threat checks | Code | Safety cannot depend on a model |
| Duplicate detection | Code | Cheap, explainable, repeatable |
| Choosing between queues in unclear cases | LLM, bounded | Needs judgement |
| Writing drafts and summaries | LLM, checked by code | Needs language skill |
| Final decision | Code | Merges rules and LLM, rules win |

## 3. Stages

```
INIT -> TICKETS_LOADED -> INPUT_VALIDATED -> PREPROCESSING_COMPLETE -> RULES_APPLIED
     -> LLM_TRIAGE_COMPLETE -> DEDUP_CHECK_COMPLETE -> RESPONSE_GENERATION_COMPLETE
     -> VALIDATION_COMPLETE -> RESULTS_FINALISED
```

A small state machine allows only the next stage in the list. Skipping or going back raises an error. Response generation first checks that dedup (and so triage and policy checks) is complete. The order and timestamps are saved in `run_manifest.json`, so the validator can prove it.

## 4. Decision precedence (highest first)

1. High-risk flag (`abusive_content`, `fraud_risk`, `account_takeover_risk`, `self_harm_or_threat`): always `human_escalation`.
2. Rules force human review (legal wording, suspected prompt injection, unsupported language, unread attachment with no text): `human_escalation`.
3. Too little information in the ticket: `needs_more_info`.
4. LLM gave no usable result, or confidence is below 0.70: `human_review` queue and `human_escalation`.
5. LLM chose `auto_reply` but also listed missing information: `needs_more_info`.
6. LLM chose `auto_reply` for a review or risk queue: `human_escalation`.
7. LLM chose `auto_reply` but no approved help article matches: `human_escalation`. This stops the model inventing product facts.
8. Otherwise the LLM decision stands.

Also:

- Policy flags are a union. The LLM can add a flag but never remove one.
- Rule priority is a floor. The LLM can raise priority but never lower it.
- Urgent tickets are never auto-replied. A human always reads them.
- Every change is written to `fallback_audit.json` with before, after and reason.

## 5. LLM boundary

- **Stage 1, triage:** batched, JSON only. Gets cleaned text, rule signals, initial queue and the vocabularies.
- **Stage 2, responses:** separate prompts for customer replies and escalation summaries.
- Invalid vocabulary values are repaired in code. Missing tickets or broken JSON get one repair call, then a safe default.
- Drafts are checked in code for false action claims, promises, requests for passwords, invented links, wrong language and length. A failed draft gets one repair call, then a safe template.
- Ticket text is treated as data, not instructions.
- Every call is logged in `llm_calls.jsonl`. Prompts and raw responses are recorded so a run can be replayed exactly.

## 6. Assumptions

| Unclear point | Decision |
|---|---|
| "Language fallback if the subject is empty" | Detect language from the message, and build a display subject from the message |
| Language other than en or es | Rules cannot read it reliably, so send to a human. Internal summary in English |
| Is `legal_or_regulatory` high risk? | Not in the prompt's hard list, but we escalate it anyway |
| No customer id in the schema | Duplicates may be different people, so we only suggest linking and never merge |
| Second ticket in a duplicate group | Gets a merge note for a human instead of a second customer reply |
| Language of escalation summaries | English, because agents read them. Customer replies follow the ticket language |
| No product documentation is given | `help_articles.json` holds a few sample articles. They must be replaced with real ones |
| `auto_reply` | Means a draft is safe to send. The pipeline sends nothing |
| Bad input line | Bad JSON, missing id or repeated id stops the run before any LLM call. Other missing fields get defaults and are recorded |
| No API key on the evaluator's machine | Runs with an offline stub, clearly logged as `provider: offline_stub` |

## 7. Duplicate detection

Compare content words of each pair: exact fingerprint gives 1.0, otherwise the higher of token Jaccard and character trigram Dice. Match at 0.80 or more. Two guards: very short tickets are skipped, and tickets with different reference numbers are never matched. Each ticket is compared with the group's earliest ticket, so groups cannot drift through chaining.

Limit: reworded duplicates with few shared words are missed. Embeddings would be the next step.

## 8. Edge cases to test

Blank message, emoji only, empty subject, null fields, repeated ids, broken JSON, unknown vocabulary from the LLM, missing tickets in the LLM reply, LLM tries to clear a fraud flag, prompt injection in a ticket, card number in text, unsafe ticket id used as a file name, API failure.

## 9. Done means

- `python run_pipeline.py` works from a clean checkout with no installs
- `python validate.py` passes, and fails if an artifact is tampered with
- Replaying a run gives identical decisions and drafts
- A different `tickets.jsonl` works without code changes