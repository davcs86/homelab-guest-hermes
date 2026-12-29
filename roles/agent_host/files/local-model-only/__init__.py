"""Ends every turn on a model other than the deploy's, before a request is sent: /model cannot take a chat to a cloud model."""

MESSAGE = "This bot answers with the local model only ({local}). Send /new to go back to it."


def register(ctx):
    def refuse(model="", **_):
        # Read at each turn, from Hermes's managed scope. Without the setting no model is the local one: all are refused.
        # Hermes lets a turn run when this hook raises.
        try:
            local = ctx.get_config("local_model")
        except Exception:  # noqa: BLE001
            local = None
        if local and model == local:
            return None
        return {"action": "block", "message": MESSAGE.format(local=local or "not set")}

    ctx.register_hook("pre_llm_call", refuse)
