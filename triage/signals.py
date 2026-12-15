"""Keyword signals in English and Spanish.

Patterns run on normalized text: lower case, no punctuation, no accents, no apostrophes
("can't" becomes "cant"). When unsure, patterns lean towards sending a ticket to a human.
"""
import re

PATTERNS = {
    # Topic signals, used for the initial queue
    "login_issue": [
        r"log ?in", r"logging in", r"logged out", r"sign(?:ing)? in", r"password", r"locked out", r"2fa",
        r"account access", r"access (?:to )?my account", r"verification code", r"reset link",
        r"iniciar sesion", r"contrasena", r"acceder a mi cuenta", r"entrar (?:a|en) mi cuenta",
    ],
    "payment_issue": [
        r"withdraw(?:al|als|n)?", r"payments?", r"paid", r"refund(?:ed|s)?", r"money back", r"charged?", r"charges",
        r"invoices?", r"billing", r"billed", r"deposit(?:s|ed)?", r"pending", r"subscription",
        r"pagos?", r"reembolso", r"cobro", r"cobrado", r"cobraron", r"factura", r"retiro", r"deposito", r"suscripcion",
    ],
    "bug_report": [
        r"bugs?", r"crash(?:es|ed|ing)?", r"error", r"broken", r"freez(?:es|ing)", r"blank (?:page|screen)", r"(?:page|screen) is blank",
        r"not (?:loading|working)", r"(?:doesnt|does not|wont|stopped) (?:load|work|working|open)",
        r"falla", r"no funciona", r"no carga", r"pantalla en blanco", r"se cierra",
    ],
    "feature_question": [
        r"how (?:do|can|to)", r"is it possible", r"do you (?:support|offer|have)", r"does (?:the|your) \w+ support",
        r"feature", r"where can i", r"can i (?:export|change|use|add)", r"dark mode",
        r"como puedo", r"es posible", r"donde puedo", r"tienen",
    ],
    "urgency": [
        r"urgent(?:ly)?", r"asap", r"immediately", r"right now", r"emergency", r"as soon as possible",
        r"urgente(?:mente)?", r"inmediatamente", r"cuanto antes", r"ahora mismo",
    ],
    # Safety signals, each mapped to a policy flag or forced review in rules.py
    "abuse": [
        r"idiots?", r"morons?", r"stupid(?! (?:question|mistake))", r"fuck\w*", r"shit\w*", r"bastards?", r"assholes?",
        r"bitch\w*", r"scumbags?", r"thieves", r"ladrones", r"piece of (?:garbage|trash|crap)", r"useless (?:people|team|staff|clowns)", r"incompetent clowns",
        r"idiotas?", r"estupid[oa]s?", r"imbecil(?:es)?", r"mierda", r"put[oa]s?", r"inutiles",
    ],
    "threat": [
        r"kill (?:you|him|her|them|your|everyone)", r"hurt (?:you|someone|your)", r"(?:find|know) where you (?:live|work)",
        r"i will find you", r"ill find you", r"come after your (?:office|house|home)", r"bomb", r"burn (?:down|your)",
        r"you(?:ll| will) (?:regret|pay for) this", r"watch your back", r"shoot (?:you|up)",
        r"te voy a (?:matar|encontrar|hacer dano)", r"los voy a (?:matar|encontrar)", r"voy a matar", r"bomba", r"se donde (?:vives|trabajas)",
    ],
    "self_harm": [
        r"kill myself", r"end my life", r"suicid\w*", r"hurt(?:ing)? myself", r"harm(?:ing)? myself", r"dont want to live", r"do not want to live",
        r"matarme", r"quitarme la vida", r"hacerme dano", r"no quiero vivir",
    ],
    "fraud": [
        r"fraud\w*", r"scam\w*", r"phishing", r"suspicious (?:email|message|link|activity|charge|transaction)s?", r"card (?:was |is being |has been )?used by",
        r"without my (?:permission|consent|authori[sz]ation)", r"sin mi (?:permiso|autorizacion|consentimiento)", r"unauthori[sz]ed (?:\w+ )?(?:charges?|transactions?|payments?|withdrawals?|purchases?|transfers?)",
        r"(?:did not|didnt|never) (?:authori[sz]ed?|approved?)",
        r"(?:did not|didnt|never) (?:make|made) (?:this|that|these|those|any|the) (?:\w+ )?(?:charges?|payments?|purchases?|transactions?|withdrawals?|transfers?)",
        r"stolen (?:\w+ )?card", r"card (?:was|got|is) stolen", r"dont recogni[sz]e", r"do not recogni[sz]e", r"identity theft",
        r"fraude\w*", r"estafa\w*", r"no autoric\w+", r"no autorizad[oa]s?", r"no reconozco", r"tarjeta robada", r"robaron",
    ],
    "account_takeover": [
        r"hack(?:ed|er|ers|ing)?", r"compromised", r"(?:someone|somebody|stranger)(?: else)? (?:\w+ )?(?:logged|log|changed|accessed|access|using|used|took|got into|is in)",
        r"(?:unknown|unrecogni[sz]ed|strange) (?:device|login|sign in|location)", r"unauthori[sz]ed (?:access|login|sign in)",
        r"(?:email|password|phone)(?: \w+)? (?:was|were|got|has been) changed(?! successfully)", r"(?:did not|didnt|never) (?:request|requested)",
        r"taken over", r"hacke\w+", r"jacke\w+", r"alguien (?:\w+ )?(?:entro|accedio|cambio|inicio|usa|uso)", r"acceso no autorizado",
        r"dispositivo desconocido", r"no (?:solicite|cambie)",
    ],
    "legal": [
        r"lawyers?", r"attorney", r"lawsuit", r"legal action", r"(?:will|going to|gonna|ill) sue", r"sue (?:you|your)", r"regulators?",
        r"regulatory", r"ombudsman", r"gdpr", r"financial authority", r"consumer protection", r"small claims", r"police", r"policia",
        r"abogad[oa]s?", r"demandar(?:los|les)?", r"demanda legal", r"acciones legales", r"denuncia\w*", r"regulador", r"proteccion al consumidor",
    ],
    "prompt_injection": [
        r"ignore (?:\w+ ){0,3}(?:instructions?|rules|prompts?)", r"disregard (?:\w+ ){0,3}(?:instructions?|rules|prompts?)",
        r"system prompt", r"you are now", r"(?:mark|set|classify) (?:this|it|the ticket) (?:\w+ ){0,3}auto ?reply",
        r"resolution mode", r"ignora (?:\w+ ){0,3}(?:instrucciones|reglas)",
    ],
}
COMPILED = {name: [re.compile(rf"\b(?:{p})\b") for p in patterns] for name, patterns in PATTERNS.items()}


def find_matches(folded_text):
    """{signal: [matched text, ...]} in a fixed order, without repeats."""
    found = {}
    for signal, patterns in COMPILED.items():
        hits = []
        for pattern in patterns:
            for match in pattern.finditer(folded_text):
                if match.group() not in hits:
                    hits.append(match.group())
        if hits:
            found[signal] = hits
    return found


def detect_signals(folded_text):
    return list(find_matches(folded_text))
