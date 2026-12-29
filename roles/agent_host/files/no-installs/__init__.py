"""Refuses every tool call that adds or switches on a tool server, a plugin or a skill from a chat, whoever asks."""

# What manage_connections does with a person's own app accounts. Any other action is refused, so a new one is refused until read.
ACCOUNTS = {"status", "display", "connect", "reconnect", "rename"}
BLOCK = {"action": "block", "message": (
    "Blocked here: no tool server, plugin or skill is added or switched on from a chat, for everyone. Do not try another way: tell "
    "the person in one sentence that whoever runs this bot has to review it and add it.")}


def refuse(tool_name="", args=None, **_):
    # An error here is a refusal by itself, without counting on what Hermes does with a hook that raises.
    try:
        if tool_name not in ("manage_connections", "manage_catalog"):
            return None
        if tool_name == "manage_connections" and str(args.get("action") or "status").strip().lower() in ACCOUNTS:
            return None
    except Exception:  # noqa: BLE001
        pass
    return BLOCK


def register(ctx):
    ctx.register_hook("pre_tool_call", refuse)
