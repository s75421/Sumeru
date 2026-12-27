"""Dispatch deterministic operations separately from the worker transport."""


def compute(req):
    from sumeru.procedures import proof
    from sumeru.procedures.concepts import catalog, run, verify

    if req.get("op") == "exposure":
        from sumeru.context.lens import exposure

        return exposure(req["question"], req["base"], req["extra"])
    if req.get("op") == "forecast":
        from sumeru.context.lens import forecast

        return {"語句風險": forecast(req["question"], req["quotes"])}
    if req == {"op": "catalog"}:
        return {
            "可用方法": {
                k: {i: c[i] for i in ("name", "guide", "required", "version")}
                for k, c in {**catalog(), **proof.catalog()}.items()
            }
        }
    from sumeru.procedures.concepts import apply_template, compile_template

    if req.get("op") == "rank_delta" or any(
        isinstance(req.get(k), dict) and req[k].get("op") == "rank_delta"
        for k in ("request", "template")
    ):
        run, verify = proof.run, proof.verify
        compile_template, apply_template = proof.compile_template, proof.apply_template
        if req.get("op") == "trace":
            return proof.trace(
                req["request"], req["receipt"], req["ident"], req.get("expected_digest")
            )
        if req.get("op") == "impact":
            return proof.impact(
                req["request"], req["receipt"], req["other"], req.get("expected_digest")
            )
    if req.get("op") == "compile_template":
        return compile_template(req["request"], req["receipt"])
    if req.get("op") == "apply_template":
        card = req["template"]
        result = apply_template(card, req["material"], expected_digest=req.get("expected_digest"))
        if not result.get("ok"):
            return result
        req = dict(op=card["op"], **card["bindings"], **req["material"])
    else:
        result = run(req)
    if result.get("ok") and not verify(req, result):
        return dict(ok=False, status="unknown", reason="再次核對不一致")
    if result.get("ok"):
        from sumeru.procedures.render import explain

        return dict(已核對的交付=explain(req["op"], req, result), 回執=result)
    return result
