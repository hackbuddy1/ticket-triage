"""Load and validate tickets.

Unrecoverable problems (bad JSON, no ticket_id, repeated ticket_id) stop the run before any
LLM call. Recoverable ones (missing optional fields, wrong types) get defaults and are recorded.
"""
import json
from pathlib import Path


class InputError(ValueError):
    pass


def load_raw(path):
    path = Path(path)
    if not path.exists():
        raise InputError(f"Input file not found: {path}")
    rows, errors = [], []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").split("\n"), 1):
        if not line.strip():
            continue
        try:
            rows.append((number, json.loads(line)))
        except json.JSONDecodeError as exc:
            errors.append(f"line {number}: invalid JSON ({exc.msg})")
    if errors:
        raise InputError("; ".join(errors))
    if not rows:
        raise InputError("Input file has no tickets")
    return rows


def _text(row, key, default, issues):
    value = row.get(key)
    if isinstance(value, str):
        return value
    issues.append(f"{key} missing or not text, used {default!r}")
    return default if value is None or isinstance(value, (dict, list)) else str(value)


def validate(rows):
    tickets, errors, seen = [], [], {}
    for number, row in rows:
        if not isinstance(row, dict):
            errors.append(f"line {number}: not a JSON object")
            continue
        ticket_id = row.get("ticket_id")
        if not isinstance(ticket_id, str) or not ticket_id.strip():
            errors.append(f"line {number}: missing ticket_id")
            continue
        if ticket_id in seen:
            errors.append(f"line {number}: ticket_id {ticket_id} already used on line {seen[ticket_id]}")
            continue
        seen[ticket_id] = number
        issues = []
        attachments, metadata = row.get("attachments"), row.get("metadata")
        if not isinstance(attachments, list):
            issues.append("attachments missing or not a list, used []")
            attachments = []
        if not isinstance(metadata, dict):
            issues.append("metadata missing or not an object, used {}")
            metadata = {}
        tickets.append({
            "ticket_id": ticket_id,
            "created_at": _text(row, "created_at", "", issues),
            "channel": _text(row, "channel", "unknown", issues),
            "language": _text(row, "language", "", issues).strip().lower()[:2],
            "customer_tier": _text(row, "customer_tier", "standard", issues).strip().lower(),
            "subject": _text(row, "subject", "", issues),
            "message": _text(row, "message", "", issues),
            "attachments": attachments,
            "metadata": metadata,
            "input_issues": issues,
        })
    if errors:
        raise InputError("; ".join(errors))
    return tickets
