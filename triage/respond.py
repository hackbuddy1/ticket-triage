"""Stage 2: reply drafts and escalation summaries, checked by code before they are saved."""
from .draft_checks import check_escalation, check_reply
from .llm import batches, index_results, parse_results
from .prompts import ESCALATION_SYSTEM, REPLY_SYSTEM, build_user_prompt
from .templates import escalation_template, reply_template

BATCH_SIZE = 5
INPUTS = ["preprocessed_tickets.json", "rule_decisions.json", "triage_output.json", "duplicates.json"]
NOT_SENT = "Draft only. Nothing was sent and no account action was taken."


def response_input(prep, rule, final, articles):
    return {
        "ticket_id": prep["ticket_id"], "display_subject": prep["display_subject"],
        "message": prep["clean_message"][:3000], "reply_language": prep["reply_language"],
        "customer_tier": prep["customer_tier"], "final_queue": final["final_queue"],
        "topic_queue": rule["topic_queue"], "priority": final["priority"],
        "resolution_mode": final["resolution_mode"], "policy_flags": final["policy_flags"],
        "triage_reason": final["reason"], "missing_information": final["missing_information"],
        "help_articles": articles if final["resolution_mode"] == "auto_reply" else [],
    }


def _text(item, key):
    value = (item or {}).get(key)
    return value.strip() if isinstance(value, str) else ""


def _artifact(item, kind, answer, made_by, notes):
    if kind == "customer_reply":
        return {"ticket_id": item["ticket_id"], "artifact_type": kind, "language": item["reply_language"],
                "subject": _text(answer, "subject"), "content": _text(answer, "content"),
                "safety_notes": [NOT_SENT] + notes, "generated_by": made_by}
    summary, step = _text(answer, "summary"), _text(answer, "suggested_next_step")
    flags = [f for f in item["policy_flags"] if f != "none"]
    return {"ticket_id": item["ticket_id"], "artifact_type": kind, "language": "en",
            "subject": _text(answer, "subject"),
            "content": f"Summary: {summary}\n\nSuggested next step: {step}",
            "summary": summary, "suggested_next_step": step,
            "safety_notes": ["Internal note. Do not send to the customer."] +
                            ([f"Policy flags: {', '.join(flags)}"] if flags else []) + notes,
            "generated_by": made_by}


def _check(item, kind, answer):
    if answer is None:
        return ["no answer from the model"]
    if kind == "customer_reply":
        return check_reply(_text(answer, "subject"), _text(answer, "content"), item)
    return check_escalation(_text(answer, "subject"), _text(answer, "summary"), _text(answer, "suggested_next_step"))


def merge_note(item, group):
    primary = group["recommended_primary_ticket"]
    answer = {"subject": f"Possible duplicate of {primary}",
              "summary": f"This ticket looks like {primary} (group {group['group_id']}, similarity {group['score']}). "
                         "No customer reply was drafted, to avoid answering the same issue twice.",
              "suggested_next_step": f"Check that both tickets come from the same customer, then link or merge this one into {primary}. "
                                     "If they are different customers, handle this ticket on its own."}
    return _artifact(item, "escalation_summary", answer, "duplicate_rule", [])


def run_responses(client, items, finals, groups):
    """Return ({ticket_id: artifact}, audit entries)."""
    artifacts, audit = {}, []
    group_of = {t: g for g in groups for t in g["ticket_ids"]}
    work = {"customer_reply": [], "escalation_summary": []}
    for item in items:
        if finals[item["ticket_id"]].get("merge_note_only"):
            artifacts[item["ticket_id"]] = merge_note(item, group_of[item["ticket_id"]])
        elif item["resolution_mode"] == "human_escalation":
            work["escalation_summary"].append(item)
        else:
            work["customer_reply"].append(item)

    for kind, todo in work.items():
        system = REPLY_SYSTEM if kind == "customer_reply" else ESCALATION_SYSTEM

        def ask(stage, group):
            ids = [i["ticket_id"] for i in group]
            text = client.call(stage, ids, system, build_user_prompt(kind, group), INPUTS, "responses/")
            return index_results(parse_results(text), set(ids))

        for group in batches(todo, BATCH_SIZE):
            answers = ask(f"stage2_{kind}", group)
            for item in group:
                ticket_id = item["ticket_id"]
                answer, made_by = answers.get(ticket_id), client.answered_by
                problems = _check(item, kind, answer)
                if problems:
                    first = problems
                    answer = ask(f"stage2_{kind}_repair", [{**item, "fix_these_problems": problems}]).get(ticket_id)
                    problems, made_by = _check(item, kind, answer), f"{client.answered_by} (repair call)"
                    audit.append({"ticket_id": ticket_id, "check": "draft_check", "field": "response",
                                  "before": first, "after": "safe template" if problems else "repaired by a second call",
                                  "reason": "the first draft failed the safety checks"})
                notes = []
                if problems:
                    made_by = "template_fallback"
                    notes = ["The model draft failed the checks, so fixed safe wording was used."]
                    if kind == "customer_reply":
                        subject, content = reply_template(item)
                        answer = {"subject": subject, "content": content}
                    else:
                        subject, summary, step = escalation_template(item)
                        answer = {"subject": subject, "summary": summary, "suggested_next_step": step}
                artifacts[ticket_id] = _artifact(item, kind, answer, made_by, notes)
    return artifacts, audit
