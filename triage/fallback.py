"""Deterministic merge of rules and LLM output. Rules win. Every change is recorded."""
from .vocab import (CONFIDENCE_THRESHOLD, HIGH_RISK_FLAGS, NEVER_AUTO_FLAGS, REVIEW_QUEUES,
                    clean_flags, max_priority)

FLAG_QUEUES = (("self_harm_or_threat", "human_review"), ("account_takeover_risk", "risk_and_fraud"),
               ("fraud_risk", "risk_and_fraud"), ("abusive_content", "abuse_review"),
               ("legal_or_regulatory", "human_review"))


def enforce(rule, llm, has_article, llm_answered=True):
    """Return (final decision, audit entries). See SPEC section 4 for the order."""
    final, audit = dict(llm), []

    def change(field, value, check, reason):
        if final[field] != value:
            audit.append({"ticket_id": rule["ticket_id"], "check": check, "field": field,
                          "before": final[field], "after": value, "reason": reason})
            final[field] = value

    change("policy_flags", clean_flags(rule["policy_flags"] + llm["policy_flags"]),
           "keep_rule_flags", "the model cannot remove a flag set by the rules")
    change("priority", max_priority(rule["priority"], llm["priority"]),
           "priority_floor", "the model cannot go below the rule priority")

    flags, rule_flags = set(final["policy_flags"]), set(rule["policy_flags"])
    if flags & NEVER_AUTO_FLAGS:
        if rule_flags & NEVER_AUTO_FLAGS:
            queue = rule["initial_queue"]
        else:
            queue = next(q for f, q in FLAG_QUEUES if f in flags)
        name = "high_risk_flag" if flags & HIGH_RISK_FLAGS else "legal_flag"
        change("final_queue", queue, name, "flagged tickets go to the queue for that risk")
        change("resolution_mode", "human_escalation", name, "flagged tickets are never answered automatically")
    elif rule["force_human_review"]:
        change("final_queue", rule["initial_queue"], "rule_forced_review", "the rules require a human")
        change("resolution_mode", "human_escalation", "rule_forced_review", "the rules require a human")
    elif rule["missing_information"]:
        if final["final_queue"] in REVIEW_QUEUES:
            change("final_queue", rule["initial_queue"], "ticket_too_short", "nothing to review until the customer replies")
        change("resolution_mode", "needs_more_info", "ticket_too_short", "the ticket is blank or too short to act on")
    elif not llm_answered or final["confidence"] < CONFIDENCE_THRESHOLD:
        reason = (f"confidence {final['confidence']} is below {CONFIDENCE_THRESHOLD}" if llm_answered
                  else "the model gave no usable answer")
        change("final_queue", "human_review", "low_confidence", reason)
        change("resolution_mode", "human_escalation", "low_confidence", reason)
    elif final["resolution_mode"] != "human_escalation":
        if final["final_queue"] in REVIEW_QUEUES:
            change("resolution_mode", "human_escalation", "review_queue", "this queue is always handled by a human")
        elif final["resolution_mode"] == "auto_reply" and final["priority"] == "urgent":
            change("resolution_mode", "human_escalation", "urgent_ticket", "urgent tickets are always read by a human")
        elif final["resolution_mode"] == "auto_reply" and final["missing_information"]:
            change("resolution_mode", "needs_more_info", "missing_fields", "the model listed missing information")
        elif final["resolution_mode"] == "auto_reply" and not has_article:
            change("resolution_mode", "human_escalation", "no_approved_source",
                   "no approved help article supports an automatic answer")
    return final, audit


def apply_duplicates(finals, groups):
    """The second and later tickets in a group go to a human to link, so nobody gets two replies."""
    audit = []
    for group in groups:
        for ticket_id in group["ticket_ids"]:
            final = finals[ticket_id]
            primary = group["recommended_primary_ticket"]
            final["duplicate_group_id"] = group["group_id"]
            if ticket_id == primary or final["policy_flags"] != ["none"]:
                continue  # flagged tickets keep their full escalation summary
            final["merge_note_only"] = True
            if final["resolution_mode"] != "human_escalation":
                audit.append({"ticket_id": ticket_id, "check": "duplicate", "field": "resolution_mode",
                              "before": final["resolution_mode"], "after": "human_escalation",
                              "reason": f"possible duplicate of {primary}, a human can link or merge it"})
                final["resolution_mode"] = "human_escalation"
    return audit