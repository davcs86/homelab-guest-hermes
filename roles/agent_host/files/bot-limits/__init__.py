"""What Hermes has no setting for: a bot that answers in its channels only, and a browser that opens web pages only."""

BROWSER = "mcp__web_pages__"
SKIP = {"action": "skip", "reason": "this bot answers in its channels only"}
BLOCK = {"action": "block", "message": "The browser opens http:// and https:// addresses only."}


def register(ctx):
    # Hermes lets a message or a call through when a hook raises, so an error here is a refusal.
    def channels_only(event=None, **_):
        try:
            if event.source.chat_type in ("group", "channel", "thread") or ctx.get_config("direct_messages") is True:
                return None
        except Exception:  # noqa: BLE001
            pass
        return SKIP

    # The server also takes javascript:, which could fill in and send a form.
    def web_pages_only(tool_name="", args=None, **_):
        try:
            if not tool_name.startswith(BROWSER) or "url" not in args:
                return None
            if not args["url"] or args["url"].lower().startswith(("http://", "https://")):
                return None
        except Exception:  # noqa: BLE001
            pass
        return BLOCK

    ctx.register_hook("pre_gateway_dispatch", channels_only)
    ctx.register_hook("pre_tool_call", web_pages_only)
