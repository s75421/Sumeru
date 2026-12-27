"""Import the original bytes, deduplicating repeated reads of the same version."""

from pathlib import Path

from .integrity import sha


def import_file(m, **options):
    file = Path(options.pop("path")).resolve(strict=True)
    data = file.read_bytes()
    options["raw"] = data
    options.setdefault("uri", file.as_uri())
    options.setdefault("kind", "document")
    if "text" not in options:
        try:
            options["text"] = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            options["text"] = file.name
            options["meta"] = {"binary": True}
    options["meta"] = {**options.get("meta", {}), "filename": file.name}
    if not options.get("uid"):
        with m.atomic():
            prior = m.row(
                """select id,sha,uid from source where uri=? and project=? and subject=? and kind=? and actor=? order by id desc limit 1""",
                options["uri"],
                options.get("project", "一般"),
                options.get("subject", "預設"),
                options["kind"],
                options.get("actor", ""),
            )
            if prior and prior["sha"] == sha(data):
                options["uid"] = prior["uid"]
            else:
                options["uid"] = "file:" + sha(
                    [
                        options["uri"],
                        sha(data),
                        options.get("project", "一般"),
                        options.get("subject", "預設"),
                        options.get("actor", ""),
                        prior["id"] if prior else None,
                    ]
                )
            return m.add(**options)

    return m.add(**options)
