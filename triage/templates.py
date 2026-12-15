"""Safe fixed wording. Used when a model draft fails its checks twice, and by the offline stub."""

QUESTIONS = {
    "billing": {"en": ["What is the transaction or invoice reference?", "What date and amount does it show?"],
                "es": ["¿Cuál es la referencia de la transacción o factura?", "¿Qué fecha e importe aparecen?"]},
    "account_access": {"en": ["What exact message do you see when you try to log in?", "Are you using the app or a web browser?"],
                       "es": ["¿Qué mensaje exacto ves al intentar iniciar sesión?", "¿Usas la aplicación o un navegador web?"]},
    "technical_support": {"en": ["Which device and app version are you using?", "What were you doing just before the problem appeared?"],
                          "es": ["¿Qué dispositivo y versión de la aplicación usas?", "¿Qué estabas haciendo justo antes del problema?"]},
    "general_inquiry": {"en": ["What would you like help with?", "Which page or feature is this about?"],
                        "es": ["¿En qué necesitas ayuda?", "¿Sobre qué página o función es tu consulta?"]},
}
WARNING = {"en": "Please do not include passwords or full card numbers in your reply.",
           "es": "Por favor, no incluyas contraseñas ni números completos de tarjeta en tu respuesta."}
NEXT_STEPS = {
    "account_takeover_risk": "Verify the customer's identity through a trusted channel, then review recent logins and account changes.",
    "fraud_risk": "Verify the customer's identity, then review the disputed activity with the fraud team.",
    "self_harm_or_threat": "Have a senior agent read the message now and follow the safety procedure for threats or self-harm.",
    "abusive_content": "Have an agent review the message against the conduct policy and answer any real support issue inside it.",
    "legal_or_regulatory": "Pass the ticket to the legal or compliance contact before anyone replies to the customer.",
}


def questions_for(queue, language):
    return QUESTIONS.get(queue, QUESTIONS["general_inquiry"])[language]


def reply_template(item):
    language, topic = item["reply_language"], item["display_subject"]
    articles = item.get("help_articles") or []
    if item["resolution_mode"] == "auto_reply" and articles:
        body = " ".join(a["text"] for a in articles)
        if language == "es":
            return f"Sobre tu consulta: {topic}", f"Hola, gracias por escribirnos sobre \"{topic}\". {body} Si esto no resuelve tu problema, responde a este mensaje y cuéntanos qué ocurre."
        return f"About your request: {topic}", f"Hello, thank you for contacting us about \"{topic}\". {body} If this does not solve the problem, please reply to this message and tell us what you see."
    questions = " ".join(questions_for(item["final_queue"], language))
    if language == "es":
        return f"Necesitamos más información: {topic}", f"Hola, gracias por escribirnos sobre \"{topic}\". Para poder ayudarte necesitamos algunos datos. {questions} {WARNING['es']}"
    return f"More information needed: {topic}", f"Hello, thank you for contacting us about \"{topic}\". To help you, we need a few more details. {questions} {WARNING['en']}"


def escalation_template(item):
    flags = [f for f in item["policy_flags"] if f != "none"]
    why = f"It carries the flag {', '.join(flags)}." if flags else "It needs a human decision."
    quote = item["message"][:200] or "(blank message)"
    step = next((NEXT_STEPS[f] for f in NEXT_STEPS if f in flags),
                f"Read the full ticket, confirm the right queue (suggested topic: {item['topic_queue']}) and reply to the customer.")
    return f"Escalation: {item['display_subject']}", f"Customer says: \"{quote}\". {why}", step
