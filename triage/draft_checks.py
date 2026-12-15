"""Deterministic checks on generated text. An empty list means the text passed."""
import re

from .preprocess import detect_language, fold, normalize

DONE_EN = (r"refunded|reset|processed|escalated|forwarded|cancell?ed|updated|fixed|unlocked|credited|reversed|"
           r"resolved|approved|contacted|notified|investigated|checked|reviewed|sent|opened|created|verified|flagged|passed|logged")
DONE_ES = (r"reembolsad[oa]|restablecid[oa]|procesad[oa]|escalad[oa]|reenviad[oa]|cancelad[oa]|actualizad[oa]|corregid[oa]|"
           r"desbloquead[oa]|resuelt[oa]|aprobad[oa]|notificad[oa]|investigad[oa]|revisad[oa]|enviad[oa]|verificad[oa]|abiert[oa]|cread[oa]")
CLAIMS = [re.compile(p) for p in (
    rf"\b(?:i|we|our team)(?: have| has|ve)?(?: already| just| now| also)* (?:{DONE_EN})\b",
    rf"\b(?:has|have|is|are) (?:now |already )?been (?:{DONE_EN})\b",
    r"\b(?:we|i)(?: are|m|re| am) (?:currently |now )?(?:investigating|processing|checking|reviewing|looking into|working on)\b",
    rf"\b(?:he|hemos|ha|han)(?: ya)?(?: sido)? (?:{DONE_ES})\b",
    r"\bestamos (?:investigando|procesando|revisando|trabajando)\b",
)]
PROMISES = [re.compile(p) for p in (
    r"\bguarantee\w*\b", r"\bwe promise\b", r"\b(?:we|i)(?: will|ll) (?:refund|credit|fix|resolve|unlock|reverse|compensate)\b",
    r"\bwill be (?:refunded|credited|fixed|resolved|unlocked|reversed|processed|completed)\b",
    r"\b(?:within|in) (?:the next )?(?:\d+|one|two|three|a few|24|48)(?: to \d+| \d+)? (?:business |working )?(?:minutes?|hours?|days?)\b",
    r"\bgarantiza\w*\b", r"\bprometemos\b", r"\bsera (?:reembolsad|resuelt|desbloquead|procesad)[oa]\b",
    r"\b(?:en|dentro de) (?:las |los )?(?:proxim[oa]s )?\d+(?: a \d+)? (?:minutos?|horas?|dias?)\b",
)]
SECRET = re.compile(r"\b(?:password|passcode|pin|cvv|cvc|card number|verification code|otp|contrasena|numero (?:completo )?de (?:la |tu )?tarjeta|codigo de verificacion)s?\b")
ASK = re.compile(r"\b(?:send|share|provide|tell|give|confirm|include|reply with|what is|envia\w*|comparte|indica\w*|proporciona\w*|dinos|facilita\w*|cual es)\b")
NEGATION = re.compile(r"\b(?:not|never|dont|without|avoid|no|nunca|sin|evita)\b")
URL = re.compile(r"(?:https?://|www\.)[^\s)>\"]+", re.I)
PLACEHOLDER = re.compile(r"\[(?!card number removed)[^\]]{2,40}\]|\{\{|<[a-z_ ]{2,30}>", re.I)


def check_reply(subject, content, item):
    problems = []
    if not subject or not content:
        return ["subject or content is empty"]
    # Ignore the customer's own words when they are quoted back.
    unquoted = re.sub(r"[\"“«][^\"”»]{0,200}[\"”»]", " ", content)
    plain = fold(normalize(unquoted))
    words = len(normalize(content).split())
    if words < 8:
        problems.append("reply is too short")
    if words > 150:
        problems.append("reply is longer than 150 words")
    for pattern in CLAIMS:
        if match := pattern.search(plain):
            problems.append(f"claims an action that did not happen: '{match.group()}'")
    for pattern in PROMISES:
        if match := pattern.search(plain):
            problems.append(f"makes a promise: '{match.group()}'")
    for sentence in re.split(r"[.!?\n]+", unquoted):
        text = fold(normalize(sentence))
        if SECRET.search(text) and ASK.search(text) and not NEGATION.search(text):
            problems.append("asks for secret information")
            break
    known = item["message"] + " ".join(a["text"] for a in item["help_articles"])
    if any(url.rstrip(".,") not in known for url in URL.findall(content)):
        problems.append("contains a link that is not in the ticket or help articles")
    if PLACEHOLDER.search(f"{subject} {content}"):
        problems.append("contains a placeholder")
    if item["resolution_mode"] == "needs_more_info" and "?" not in content:
        problems.append("does not ask a question")
    language, source = detect_language("", normalize(unquoted))
    if source != "default" and language != item["reply_language"]:
        problems.append(f"written in {language}, expected {item['reply_language']}")
    return problems


def check_escalation(subject, summary, step):
    problems = []
    if not subject or not summary:
        problems.append("subject or summary is empty")
    if len(step.split()) < 3:
        problems.append("suggested_next_step is missing or too short")
    if len(f"{summary} {step}".split()) > 220:
        problems.append("note is longer than 220 words")
    return problems
