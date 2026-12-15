"""Stage 1: bounded LLM triage, then deterministic repair of anything invalid."""
import math

from .llm import batches, index_results, parse_results
from .preprocess import fold
from .prompts import TRIAGE_SYSTEM, build_user_prompt
from .vocab import POLICY_FLAGS, PRIORITIES, QUEUES, RESOLUTION_MODES, clean_flags

BATCH_SIZE = 8
MAX_PROMPT_CHARS = 3000
INPUTS = ["preprocessed_tickets.json", "rule_decisions.json"]


def match_articles(prep, articles):
    """Approved help text whose keywords appear in the ticket. At most two."""
    text = f" {fold(prep['normalized_text'])} "
    scored = [(sum(f" {k} " in text for k in a["keywords"]), i, a) for i, a in enumerate(articles)]
    best = sorted((s for s in scored if s[0]), key=lambda s: (-s[0], s[1]))[:2]
    return [{"id": a["id"], "text": a[prep["reply_language"]]} for _, _, a in best]


def triage_input(prep, rule, articles):
    message = prep["normalized_message"]
    return {
        "ticket_id": prep["ticket_id"],
        "normalized_subject": prep["normalized_subject"],
        "normalized_message": message[:MAX_PROMPT_CHARS],
        "message_was_cut": len(message) > MAX_PROMPT_CHARS,
        "language": prep["detected_language"],
        "reply_language": prep["reply_language"],
        "customer_tier": prep["customer_tier"],
        "attachment_count": prep["attachment_count"],
        "rule_signals": prep["rule_signals"],
        "initial_queue": rule["initial_queue"],
        "rule_priority": rule["priority"],
        "rule_policy_flags": rule["policy_flags"],
        "force_human_review": rule["force_human_review"],
        "rule_missing_information": rule["missing_information"],
        "help_articles": articles,
    }


def repair(item, rule):
    """Force a model answer into the schema. Returns (record, list of repairs)."""
    repairs = []

    def choose(field, allowed, default):
        value = item.get(field)
        if isinstance(value, str) and value.strip().lower() in allowed:
            return value.strip().lower()
        repairs.append({"field": field, "before": value, "after": default, "reason": "value not allowed"})
        return default

    queue = choose("final_queue", QUEUES, rule["initial_queue"])
    priority = choose("priority", PRIORITIES, rule["priority"])
    mode = choose("resolution_mode", RESOLUTION_MODES, "human_escalation")

    raw_flags = item.get("policy_flags")
    raw_list = [raw_flags] if isinstance(raw_flags, str) else raw_flags if isinstance(raw_flags, list) else []
    valid = [f for f in raw_list if isinstance(f, str) and f in POLICY_FLAGS]
    flags = clean_flags(valid)
    if not valid or len(valid) != len(raw_list):
        repairs.append({"field": "policy_flags", "before": raw_flags, "after": flags, "reason": "value not allowed"})

    confidence = item.get("confidence")
    try:
        number = float(confidence) if not isinstance(confidence, bool) else math.nan
    except (TypeError, ValueError, OverflowError):
        number = math.nan
    if not 0.0 <= number <= 1.0:  # also false for NaN
        repairs.append({"field": "confidence", "before": str(confidence), "after": 0.0, "reason": "not a number from 0 to 1"})
        number = 0.0

    missing = item.get("missing_information")
    missing = [m.strip() for m in missing if isinstance(m, str) and m.strip()] if isinstance(missing, list) else []
    reason = item.get("reason") if isinstance(item.get("reason"), str) and item.get("reason").strip() else "No reason given by the model."
    return {"ticket_id": rule["ticket_id"], "final_queue": queue, "priority": priority, "resolution_mode": mode,
            "policy_flags": flags, "reason": reason, "confidence": round(number, 3),
            "missing_information": missing}, repairs


def default_record(rule):
    return {"ticket_id": rule["ticket_id"], "final_queue": "human_review", "priority": rule["priority"],
            "resolution_mode": "human_escalation", "policy_flags": rule["policy_flags"],
            "reason": "The model gave no usable answer, so a human must triage this ticket.",
            "confidence": 0.0, "missing_information": []}


def run_triage(client, preps, rules, articles_by_id):
    """Return {ticket_id: {"record", "repairs", "source"}}."""
    inputs = {p["ticket_id"]: triage_input(p, rules[p["ticket_id"]], articles_by_id[p["ticket_id"]]) for p in preps}

    def ask(stage, ids):
        text = client.call(stage, ids, TRIAGE_SYSTEM, build_user_prompt("triage", [inputs[i] for i in ids]),
                           INPUTS, "triage_output.json")
        return index_results(parse_results(text), set(ids))

    answers, sources = {}, {}
    for ids in batches(list(inputs), BATCH_SIZE):
        answers.update(ask("stage1_triage_classification", ids))
    sources.update({i: client.answered_by for i in answers})
    for ticket_id in [i for i in inputs if i not in answers]:
        # One at a time, so a single ticket that breaks a batch cannot take the others down.
        found = ask("stage1_triage_repair", [ticket_id])
        answers.update(found)
        sources.update({i: f"{client.answered_by} (repair call)" for i in found})

    output = {}
    for ticket_id in inputs:
        if ticket_id in answers:
            record, repairs = repair(answers[ticket_id], rules[ticket_id])
            output[ticket_id] = {"record": record, "repairs": repairs, "source": sources[ticket_id]}
        else:
            output[ticket_id] = {"record": default_record(rules[ticket_id]), "repairs": [], "source": "default_no_llm_answer"}
    return output
