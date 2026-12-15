"""Deterministic preprocessing. No LLM here."""
import hashlib
import math
import re
import unicodedata

from .signals import detect_signals

# Small function-word lists. Enough to tell support messages apart without a dependency.
LANGUAGE_WORDS = {
    "en": "the and is my i to it for not have can you this that with was are please in on of a me what how your".split(),
    "es": "el la los las de que no mi en es y por para con una un se ha puedo desde como cuenta hola pero me mas su".split(),
    "fr": "le les des est je ne pas mon ma une et pour avec vous dans sur que bonjour mais depuis suis".split(),
    "pt": "o os as nao meu minha uma e para com voce em que esta desde mas ola estou".split(),
    "de": "der die das ist ich nicht mein meine und ein eine zu mit auf sie kann seit aber bitte".split(),
    "ms": "saya tidak boleh akaun untuk dan ini itu yang di ke sudah belum dengan tolong".split(),
}
STOPWORDS = set(LANGUAGE_WORDS["en"]) | set(LANGUAGE_WORDS["es"]) | {"hi", "hello", "thanks", "thank", "gracias"}


def redact(text):
    """Mask card-like numbers before anything is saved or sent to a model."""
    def mask(match):
        digits = re.sub(r"\D", "", match.group())
        if not 13 <= len(digits) <= 19:
            return match.group()
        total = 0
        for i, char in enumerate(reversed(digits)):
            n = int(char) * (2 if i % 2 else 1)
            total += n - 9 if n > 9 else n
        return "[card number removed]" if total % 10 == 0 else match.group()
    return re.sub(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)", mask, text)


def tidy(text):
    """Readable cleanup: consistent unicode, no control characters, single spaces."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c if c in "\n\t" or unicodedata.category(c)[0] != "C" else "" for c in text)
    return re.sub(r"\s+", " ", redact(text)).strip()


def normalize(text):
    """Matching form: lower case, no punctuation. Accents are kept."""
    text = re.sub(r"[’'`´]", "", tidy(text).lower())
    return re.sub(r"\s+", " ", re.sub(r"[\W_]+", " ", text)).strip()


def fold(text):
    """Drop accents so 'sesión' and 'sesion' match the same rule."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def detect_language(declared, text):
    """Return (language, source). The text only overrules the declared value on clear evidence."""
    letters = [c for c in text if c.isalpha()]
    if letters and sum("LATIN" in unicodedata.name(c, "") for c in letters) / len(letters) < 0.5:
        return (declared, "declared") if declared and declared not in LANGUAGE_WORDS else ("und", "detected_script")
    words = fold(text).split()
    scores = {lang: sum(w in vocab for w in words) for lang, vocab in LANGUAGE_WORDS.items()}
    best = max(scores, key=lambda lang: (scores[lang], lang == declared))
    if not declared:
        return (best, "detected_text") if scores[best] else ("en", "default")
    if best != declared and scores[best] >= 3 and scores[best] >= 2 * scores.get(declared, 0):
        return best, "detected_text"
    return declared, "declared"


def content_tokens(normalized):
    return [w for w in fold(normalized).split() if w not in STOPWORDS]


def preprocess(ticket):
    subject, message = tidy(ticket["subject"]), tidy(ticket["message"])
    norm_subject, norm_message = normalize(subject), normalize(message)
    subject_missing = not norm_subject
    joined = " ".join(part for part in (subject, message) if part)
    normalized_text = " ".join(part for part in (norm_subject, norm_message) if part)
    language, source = detect_language(ticket["language"], normalized_text)
    preview = joined if len(joined) <= 100 else joined[:100].rsplit(" ", 1)[0] + " ..."
    tokens = content_tokens(norm_message)
    return {
        "ticket_id": ticket["ticket_id"],
        "created_at": ticket["created_at"],
        "channel": ticket["channel"],
        "customer_tier": ticket["customer_tier"],
        "normalized_subject": norm_subject,
        "normalized_message": norm_message,
        "normalized_text": normalized_text,
        "clean_message": message,
        "subject_missing": subject_missing,
        "display_subject": subject if not subject_missing else (message[:60].strip() or "(no subject)"),
        "preview": preview,
        "declared_language": ticket["language"],
        "detected_language": language,
        "language_source": source,
        "reply_language": language if language in ("en", "es") else "en",
        "char_length": len(normalized_text),
        "token_estimate": math.ceil(len(normalized_text) / 4),
        "fingerprint": hashlib.sha256(" ".join(sorted(tokens)).encode("utf-8")).hexdigest()[:16],
        "attachment_count": len(ticket["attachments"]),
        "rule_signals": sorted(detect_signals(fold(normalized_text))),
        "input_issues": ticket["input_issues"],
    }
