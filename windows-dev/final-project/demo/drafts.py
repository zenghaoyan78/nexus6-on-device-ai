"""Offline English draft baseline. Drafts are editable and never executed."""

import re

EMAIL = re.compile(r"\b(?:e-?mail(?:ing)?|draft (?:a |an )?(?:letter|message))\b", re.I)
CALENDAR = re.compile(r"\b(?:calendar|remind(?:er)?|schedule|(?:add|set up|create) (?:a |an )?(?:meeting|event)|book (?:a |an )?appointment)\b", re.I)
EMAIL_TO = re.compile(r"(?:please )?e-?mail ([a-z][a-z'-]{0,48}) that ((?:i|we) [^.!?\n]+[.!]?)", re.I)
CALL = re.compile(
    r"(?:please )?remind me to call ([a-z][a-z'-]{0,48})"
    r"( (?:today|tonight|tomorrow)(?: at (?:[a-z]+|\d{1,2}(?::\d{2})?)(?: (?:am|pm))?)?)?([.!]?)", re.I)


def generate_draft(utterance_id, text):
    text = text.strip()
    if not text:
        raise ValueError("Cannot draft an empty transcript")
    email, calendar = EMAIL.search(text), CALENDAR.search(text)
    if email and (not calendar or email.start() < calendar.start()):
        kind, title = "email", "Email draft"
    elif calendar:
        kind, title = "calendar", "Calendar draft"
    else:
        kind, title = "note", "Note"
    body = text
    mail = EMAIL_TO.fullmatch(text)
    call = CALL.fullmatch(text)
    if mail and not re.search(r"\b(?:or|actually|instead|then|remind|email|schedule)\b", mail[2], re.I):
        title = "Email to " + mail[1]
        body = mail[2][0].upper() + mail[2][1:]
    elif call:
        title = "Call " + call[1]
        body = title + (call[2] or "") + call[3]
    return {"utterance_id": utterance_id, "type": kind, "title": title, "body": body}
