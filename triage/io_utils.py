"""File helpers."""
import hashlib
import json
import os
import re
from pathlib import Path


def write_json(path, data):
    """Write through a temp file, so a crash never leaves a half-written artifact."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    # Split on \n only: str.splitlines() would also break on characters such as U+2028.
    text = Path(path).read_text(encoding="utf-8-sig")
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def safe_filename(ticket_id):
    """Ticket ids come from outside, so they must never be able to escape responses/."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", ticket_id)[:80]
    if safe != ticket_id:
        safe += "_" + hashlib.sha256(ticket_id.encode("utf-8")).hexdigest()[:8]
    return safe + ".json"


def load_dotenv(path):
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.strip().strip("'\"")
            if value:
                os.environ.setdefault(key.strip(), value)
