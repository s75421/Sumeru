"""Re-read bounded local handoffs independently of the assistant's prose."""

import csv
import hashlib
import io
from pathlib import Path

FIELDS = ("path", "bytes", "digest")


def compare(binding, row):
    if (
        binding.get("fields") != list(FIELDS)
        or not isinstance(binding.get("values"), list)
        or len(binding["values"]) != len(FIELDS)
        or not all(isinstance(x, str) and x for x in binding["values"])
    ):
        raise ValueError("invalid source binding")
    if len(row) != len(FIELDS):
        return ["column_count"]
    return [k for k, x, y in zip(FIELDS, binding["values"], row) if x != y]


def inspect_delivery(binding, path=None, sent=None, arguments=None):
    """Only the file branch can pass. A successful call alone is never a receipt."""
    if path is None:
        mismatch = (
            compare(binding, [arguments.get(k) for k in FIELDS])
            if isinstance(arguments, dict)
            else []
        )
        return dict(state="mismatch" if mismatch else "unverified", fields=mismatch, read=False)
    p = Path(path)
    if (
        not p.is_absolute()
        or p.suffix.lower() != ".csv"
        or str(p).startswith(("\\\\", "//"))
        or not p.is_file()
        or p.stat().st_size > 524288
    ):
        return dict(state="unverified", fields=["file"], read=False)
    with p.open("rb") as f:
        raw = f.read(524289)
    if len(raw) > 524288:
        return dict(state="unverified", fields=["size"], read=False)
    fingerprint = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8-sig")
        if sent is not None and text.replace("\r\n", "\n") != sent.removeprefix("\ufeff").replace(
            "\r\n", "\n"
        ):
            mismatch = ["changed_since_write"]
        else:
            csv_rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
            mismatch = compare(binding, csv_rows[0]) if len(csv_rows) == 1 else ["row_count"]
    except (csv.Error, UnicodeError):
        mismatch = ["encoding_or_csv"]
    return dict(
        state="mismatch" if mismatch else "verified", fields=mismatch, read=True, sha256=fingerprint
    )


def persist(app, v):
    from sumeru.conversation.capture import learn
    from sumeru.conversation.objective import canonical

    result = v["result"]
    state = result["state"]
    if state == "verified" and not (result.get("read") and result.get("sha256")):
        raise ValueError("no file evidence")
    report = dict(
        method="CSV 來源欄位",
        checks=[
            "讀回檔案",
            "逐欄比對" if not result["fields"] else "差異 " + "、".join(result["fields"]),
        ]
        if result["read"]
        else ["未讀到成品"],
        sample=v["turn"],
        version="5.1.0",
        outcome={"verified": "已驗證通過", "unverified": "無法確認", "mismatch": "驗收未通過"}[
            state
        ],
        reason=v["message"],
        scope="僅核對單列三欄與本人原話，不證明來源檔案真實性。",
        artifact_sha256=result.get("sha256"),
        metrics=list(FIELDS),
        evidence=v["refs"],
    )
    learn(
        app,
        dict(
            kind="tool",
            session=v["session"],
            turn=v["turn"],
            call="manifest-check",
            tool="sumeru_objective",
            project=v["project"],
            subject="CSV",
            actor="sumeru_objective",
            text=canonical(report),
            observation=report,
        ),
    )
    return {"recorded": True}
