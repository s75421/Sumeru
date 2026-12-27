"""Attach source context for explicit field queries, independent of the calling model."""

import re

from sumeru.vault.chinese import FIELD, canonical
from sumeru.vault.packet import bundle, verify_packet

from .capture import dates, parse


def lookup(app, event):
    text = event["text"]
    header, start = parse(text)
    project = event.get("project") or header.get("project")
    if not project or not re.search("誰|什麼|哪|如何|多少|[?？]", text[start:]):
        return None
    fields = {canonical(v) for v in re.findall(FIELD, text[start:])}
    if len(fields) > 1:
        return None
    field = fields.pop() if fields else ""
    # Only use an explicit repeated noun phrase or quoted literal, never an inferred name.
    needle = ""
    if not field:
        tail = text[start:].strip()
        match = re.search(r"[「『“](.{2,50}?)[」』”]", tail)
        if not match:
            match = re.fullmatch(
                r"(?:那個|這個|那|這)?([\w\-]{3,24}?)(?:現在|後來|到底|目前|之前)?(?:交給誰|給誰|是誰|放哪|在哪|誰拿|誰在|誰負責).{0,16}[?？]?",
                tail,
            )
        if not match:
            return None
        needle = match[1]
    try:
        days = dates(text)
    except ValueError:
        days = [None, None]
    if len(days) > 1 or re.search("當時知道|當時收錄|已知時間", text):
        return None
    if needle and days:
        return None
    packet = bundle(
        app,
        project=project,
        subject=header.get("subject") or "預設",
        field=field,
        query=needle,
        valid=days[0] if days else None,
    )
    if not packet["source_ids"]:
        return None
    ok = verify_packet(app, packet)["ok"]
    view = dict(
        專案=project,
        欄位=field or ("原文含「" + needle + "」"),
        原話=packet["context"] if ok else "",
        判定=packet["status"] if ok or not packet["complete"] else "無法核對",
    )
    return dict(
        memory_check=True,
        context=view,
        minimal=view,
        status=view["判定"],
        evidence=packet["evidence"] if ok else [],
    )
