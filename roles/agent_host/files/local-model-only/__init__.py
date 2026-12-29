"""Ends every turn on a model other than the deploy's, before a request is sent: /model cannot take a chat to a cloud model."""

MESSAGE = "This bot answers with the local model only ({local}). Send /new to go back to it."


def register(ctx):
    def refuse(model="", **_):
        # Read at each turn, from Hermes's managed scope. Without the setting no model is the local one: all are refused.
        local = ctx.get_config("model")
        if local and model == local:
            return None
        return {"action": "block", "message": MESSAGE.format(local=local or "not set")}

    ctx.register_hook("pre_llm_call", refuse)
