"""Duplicate and near-duplicate detection inside one batch. Deterministic."""
import re

from .preprocess import content_tokens, fold
from .vocab import DUPLICATE_THRESHOLD

MIN_TOKENS = 3  # "please help" from two people is not a duplicate


def _trigrams(text):
    return {text[i:i + 3] for i in range(len(text) - 2)}


def similarity(a, b):
    """Highest of token Jaccard (ignores word order) and trigram Dice (tolerates typos)."""
    if a["fingerprint"] == b["fingerprint"]:
        return 1.0
    ta, tb = set(content_tokens(a["normalized_message"])), set(content_tokens(b["normalized_message"]))
    ga, gb = _trigrams(fold(a["normalized_message"])), _trigrams(fold(b["normalized_message"]))
    jaccard = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    dice = 2 * len(ga & gb) / (len(ga) + len(gb)) if ga or gb else 0.0
    return round(max(jaccard, dice), 4)


def _references(prep):
    """Order or invoice numbers: tokens holding at least 4 digits."""
    return {t for t in prep["normalized_text"].split() if len(re.findall(r"\d", t)) >= 4}


def find_duplicates(preps):
    candidates = [p for p in preps if len(content_tokens(p["normalized_message"])) >= MIN_TOKENS]
    candidates.sort(key=lambda p: (p["created_at"], p["ticket_id"]))
    groups = []  # each group: [(prep, score against primary), ...], primary first
    for prep in candidates:
        best_group, best_score = None, 0.0
        for group in groups:
            primary = group[0][0]
            refs_a, refs_b = _references(primary), _references(prep)
            if refs_a and refs_b and not refs_a & refs_b:
                continue  # same wording about two different invoices
            score = similarity(primary, prep)
            if score >= DUPLICATE_THRESHOLD and score > best_score:
                best_group, best_score = group, score
        if best_group is None:
            groups.append([(prep, 1.0)])
        else:
            best_group.append((prep, best_score))
    result = []
    for group in groups:
        if len(group) < 2:
            continue
        exact = all(p["fingerprint"] == group[0][0]["fingerprint"] for p, _ in group)
        result.append({
            "group_id": f"D-{len(result) + 1:03d}",
            "ticket_ids": [p["ticket_id"] for p, _ in group],
            "method": "exact_fingerprint" if exact else "fingerprint_similarity",
            "score": round(min(score for _, score in group), 2),
            "recommended_primary_ticket": group[0][0]["ticket_id"],
        })
    return result
