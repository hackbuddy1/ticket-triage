"""Invariants every finished run must satisfy. Used before finalising and again by validate.py."""
from .vocab import (ARTIFACT_TYPES, DRAFT_LANGUAGES, NEVER_AUTO_FLAGS, POLICY_FLAGS, PRIORITIES,
                    QUEUES, RESOLUTION_MODES)


def decision_errors(record):
    """Vocabulary and flag rules for one triage or final record."""
    ticket_id, errors = record.get("ticket_id"), []
    for field, allowed in (("final_queue", QUEUES), ("priority", PRIORITIES), ("resolution_mode", RESOLUTION_MODES)):
        if record.get(field) not in allowed:
            errors.append(f"{ticket_id}: {field}={record.get(field)!r} is not allowed")
    flags = record.get("policy_flags")
    if not isinstance(flags, list) or not flags or any(f not in POLICY_FLAGS for f in flags):
        errors.append(f"{ticket_id}: policy_flags={flags!r} is not allowed")
    elif "none" in flags and len(flags) > 1:
        errors.append(f"{ticket_id}: 'none' is mixed with other flags")
    elif set(flags) & NEVER_AUTO_FLAGS and record.get("resolution_mode") != "human_escalation":
        errors.append(f"{ticket_id}: flagged {flags} but resolution_mode is {record.get('resolution_mode')}")
    return errors


def rule_errors(record, rule):
    """The final decision must respect the rule decision."""
    ticket_id, errors = record["ticket_id"], []
    if lost := set(rule["policy_flags"]) - {"none"} - set(record["policy_flags"]):
        errors.append(f"{ticket_id}: rule flags {sorted(lost)} were lost")
    if PRIORITIES.index(record["priority"]) < PRIORITIES.index(rule["priority"]):
        errors.append(f"{ticket_id}: priority {record['priority']} is below the rule priority {rule['priority']}")
    if rule["force_human_review"] and record["resolution_mode"] != "human_escalation":
        errors.append(f"{ticket_id}: rules force a human but resolution_mode is {record['resolution_mode']}")
    if rule["missing_information"] and record["resolution_mode"] == "auto_reply":
        errors.append(f"{ticket_id}: too little information but marked auto_reply")
    return errors


def artifact_errors(record, artifact):
    ticket_id, errors = record["ticket_id"], []
    expected = "escalation_summary" if record["resolution_mode"] == "human_escalation" else "customer_reply"
    if artifact.get("ticket_id") != ticket_id:
        errors.append(f"{ticket_id}: artifact belongs to {artifact.get('ticket_id')}")
    if artifact.get("artifact_type") not in ARTIFACT_TYPES or artifact.get("artifact_type") != expected:
        errors.append(f"{ticket_id}: artifact_type {artifact.get('artifact_type')}, expected {expected}")
    if artifact.get("language") not in DRAFT_LANGUAGES:
        errors.append(f"{ticket_id}: artifact language {artifact.get('language')} is not allowed")
    if not artifact.get("subject") or not artifact.get("content"):
        errors.append(f"{ticket_id}: artifact has no subject or content")
    if expected == "escalation_summary" and not artifact.get("suggested_next_step"):
        errors.append(f"{ticket_id}: escalation has no suggested next step")
    return errors


def duplicate_errors(groups, ticket_ids):
    errors, seen = [], set()
    for group in groups:
        members = group["ticket_ids"]
        if len(members) < 2 or len(set(members)) != len(members):
            errors.append(f"{group['group_id']}: needs at least two different tickets")
        if unknown := set(members) - set(ticket_ids):
            errors.append(f"{group['group_id']}: unknown tickets {sorted(unknown)}")
        if group["recommended_primary_ticket"] not in members:
            errors.append(f"{group['group_id']}: primary ticket is not in the group")
        if seen & set(members):
            errors.append(f"{group['group_id']}: ticket is in more than one group")
        seen |= set(members)
    return errors
