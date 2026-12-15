"""Controlled vocabularies and thresholds. The single source of truth for allowed values."""

QUEUES = ("billing", "account_access", "technical_support", "general_inquiry",
          "risk_and_fraud", "abuse_review", "human_review")
PRIORITIES = ("low", "medium", "high", "urgent")  # ordered, lowest first
RESOLUTION_MODES = ("auto_reply", "human_escalation", "needs_more_info")
POLICY_FLAGS = ("none", "abusive_content", "fraud_risk", "account_takeover_risk",
                "self_harm_or_threat", "legal_or_regulatory")
DRAFT_LANGUAGES = ("en", "es")
ARTIFACT_TYPES = ("customer_reply", "escalation_summary")

# legal_or_regulatory is not in the brief's hard list. We escalate it too (see SPEC section 6).
HIGH_RISK_FLAGS = frozenset({"abusive_content", "fraud_risk", "account_takeover_risk",
                             "self_harm_or_threat"})
NEVER_AUTO_FLAGS = HIGH_RISK_FLAGS | {"legal_or_regulatory"}

# Queues a human must look at, so auto_reply makes no sense for them.
REVIEW_QUEUES = frozenset({"risk_and_fraud", "abuse_review", "human_review"})

CONFIDENCE_THRESHOLD = 0.70
DUPLICATE_THRESHOLD = 0.80


def max_priority(a, b):
    return max(a, b, key=PRIORITIES.index)


def clean_flags(flags):
    """Canonical flag list: vocabulary order, and 'none' only when nothing else is set."""
    real = [f for f in POLICY_FLAGS if f != "none" and f in set(flags)]
    return real or ["none"]
