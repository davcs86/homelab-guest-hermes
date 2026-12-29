"""Connected apps for a bot that may read them and write mail drafts: a call that could send, invite or change is refused."""

APPS = "connectors__"
# By app, the tools that can neither send nor invite. One not listed is refused, so a new one is refused until read.
ALLOWED = {
    "gmail": {
        "CREATE_EMAIL_DRAFT", "FETCH_EMAILS", "FETCH_MESSAGE_BY_MESSAGE_ID", "FETCH_MESSAGE_BY_THREAD_ID", "GET_ATTACHMENT",
        "GET_DRAFT", "GET_PROFILE", "LIST_DRAFTS", "LIST_LABELS", "LIST_THREADS", "UPDATE_DRAFT",
    },
    "googlecalendar": {
        "CALENDAR_LIST_GET", "COLORS_GET", "EVENTS_GET", "EVENTS_INSTANCES", "EVENTS_LIST", "EVENTS_LIST_ALL_CALENDARS",
        "FIND_EVENT", "FIND_FREE_SLOTS", "FREE_BUSY_QUERY", "GET_CALENDAR", "GET_CURRENT_DATE_TIME", "LIST_CALENDARS",
    },
}
BLOCK = {"action": "block", "message": (
    "Blocked here: in connected apps you may read mail and calendars and write mail drafts, nothing else. You send no mail, "
    "invite nobody and change no event. Do not try another way: tell the person in one sentence what they have to do "
    "themselves, such as sending the draft you wrote.")}


def refuse(tool_name="", **_):
    # Hermes lets a call through when a hook raises, so an error here is a refusal.
    try:
        name = tool_name.lower()
        if not name.startswith(APPS):
            return None
        app, tool = name.removeprefix(APPS).split("__", 1)
        if tool.removeprefix(app + "_").upper() in ALLOWED.get(app, ()):
            return None
    except Exception:  # noqa: BLE001
        pass
    return BLOCK


def register(ctx):
    ctx.register_hook("pre_tool_call", refuse)
