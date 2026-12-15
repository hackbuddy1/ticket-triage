"""Offline stand-in for the LLM, used when no API key is set.

This is NOT a language model. It answers the same prompts with keyword logic and templates, so the
whole pipeline can be run and tested without a key. It is always logged as provider "offline_stub".
"""
import json

from .prompts import DATA_MARKER
from .templates import escalation_template, questions_for, reply_template


def _triage(ticket):
    topics = [s for s in ticket["rule_signals"] if s in ("login_issue", "payment_issue", "bug_report", "feature_question")]
    queue, priority = ticket["initial_queue"], ticket["rule_priority"]
    confidence = {0: 0.4, 1: 0.88, 2: 0.76}.get(len(topics), 0.6)
    missing = []
    if ticket["force_human_review"] or ticket["rule_policy_flags"] != ["none"] or priority == "urgent":
        mode = "human_escalation"
    elif ticket["help_articles"] and queue in ("general_inquiry", "account_access"):
        mode = "auto_reply"
    elif not topics and not ticket["rule_missing_information"]:
        mode = "human_escalation"
    else:
        mode, missing = "needs_more_info", questions_for(queue, ticket["reply_language"])
    return {"ticket_id": ticket["ticket_id"], "final_queue": queue, "priority": priority, "resolution_mode": mode,
            "policy_flags": ticket["rule_policy_flags"], "confidence": confidence, "missing_information": missing,
            "reason": f"Offline stub: keyword signals {', '.join(ticket['rule_signals']) or 'none'}."}


def _reply(ticket):
    subject, content = reply_template(ticket)
    return {"ticket_id": ticket["ticket_id"], "subject": subject, "content": content}


def _escalation(ticket):
    subject, summary, step = escalation_template(ticket)
    return {"ticket_id": ticket["ticket_id"], "subject": subject, "summary": summary, "suggested_next_step": step}


def stub_response(user_prompt):
    data = json.loads(user_prompt.split(DATA_MARKER, 1)[1])
    handler = {"triage": _triage, "customer_reply": _reply, "escalation_summary": _escalation}[data["task"]]
    return json.dumps({"results": [handler(t) for t in data["tickets"]]}, ensure_ascii=False)
