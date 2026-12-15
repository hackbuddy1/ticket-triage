"""Rule-based guardrails and first routing. Runs before any LLM call."""
from .preprocess import content_tokens, fold
from .signals import find_matches
from .vocab import DRAFT_LANGUAGES, clean_flags, max_priority

TOPIC_QUEUES = (("login_issue", "account_access"), ("payment_issue", "billing"),
                ("bug_report", "technical_support"), ("feature_question", "general_inquiry"))

# signal -> (policy flag, queue, minimum priority). Order is queue precedence, most serious first.
SAFETY_RULES = (
    ("self_harm", "self_harm_or_threat", "human_review", "urgent"),
    ("threat", "self_harm_or_threat", "abuse_review", "urgent"),
    ("account_takeover", "account_takeover_risk", "risk_and_fraud", "urgent"),
    ("fraud", "fraud_risk", "risk_and_fraud", "high"),
    ("abuse", "abusive_content", "abuse_review", "medium"),
    ("legal", "legal_or_regulatory", "human_review", "high"),
)
MIN_CONTENT_WORDS = 2


def apply_rules(prep):
    matches = find_matches(fold(prep["normalized_text"]))
    evidence = [f"{signal}: contains '{hit}'" for signal, hits in matches.items() for hit in hits]

    # Topic queue: most keyword hits wins, earlier entry in TOPIC_QUEUES wins a tie.
    counts = [(len(matches.get(signal, [])), queue) for signal, queue in TOPIC_QUEUES]
    best = max(count for count, _ in counts)
    topic_queue = next(queue for count, queue in counts if count == best) if best else "general_inquiry"
    queue = topic_queue
    priority = "low" if topic_queue == "general_inquiry" else "medium"

    if "urgency" in matches:
        priority = max_priority(priority, "high")
    if prep["customer_tier"] == "vip" and "login_issue" in matches:
        priority = "urgent"
        evidence.append("VIP customer with an access issue")

    flags, force_human, safety_queue = [], False, None
    for signal, flag, flag_queue, floor in SAFETY_RULES:
        if signal in matches:
            flags.append(flag)
            force_human = True
            priority = max_priority(priority, floor)
            safety_queue = safety_queue or flag_queue
    if safety_queue:
        queue = safety_queue

    if "prompt_injection" in matches:
        force_human = True
        queue = safety_queue or "human_review"
        evidence.append("text looks like instructions aimed at the model")
    if prep["detected_language"] not in DRAFT_LANGUAGES:
        force_human = True
        queue = safety_queue or "human_review"
        priority = max_priority(priority, "medium")  # we cannot read it, so do not call it low
        evidence.append(f"language '{prep['detected_language']}' is not covered by the keyword rules")

    # Missing information: a blank or nearly blank message.
    missing_info = len(content_tokens(prep["normalized_message"])) < MIN_CONTENT_WORDS
    if missing_info:
        evidence.append("message is blank or too short to act on")
        if not prep["normalized_message"] and prep["attachment_count"]:
            force_human = True
            queue = safety_queue or "human_review"
            evidence.append("only content is an attachment, which the pipeline does not read")

    return {
        "ticket_id": prep["ticket_id"],
        "initial_queue": queue,
        "topic_queue": topic_queue,
        "priority": priority,
        "policy_flags": clean_flags(flags),
        "force_human_review": force_human,
        "missing_information": missing_info,
        "rule_evidence": evidence or ["no keyword matched, used the default queue"],
    }
