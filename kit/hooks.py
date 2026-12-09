"""Hook verdicts: what a tool answers when the AGI runs it as a hook, before
a message reaches it or before it uses a tool: let it pass, add a note
for the AGI, change the message, or block it and say why."""

import json


def allow(note: str = "") -> str:
    return json.dumps({"add": note}, ensure_ascii=False) if note else "{}"


def block(reason: str) -> str:
    return json.dumps({"block": reason}, ensure_ascii=False)


def change(text: str, note: str = "") -> str:
    verdict = {"text": text}
    if note:
        verdict["add"] = note
    return json.dumps(verdict, ensure_ascii=False)
