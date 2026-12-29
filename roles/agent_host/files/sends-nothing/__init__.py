"""Connected apps for a bot that writes to nobody: a call that could send, invite or change something is refused."""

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
# Creating an event mails its guests unless told not to, and an out-of-office event answers other people's invitations.
EVENT = {
    "calendar_id", "create_meeting_room", "description", "end_date", "end_datetime", "event_duration_hour", "event_duration_minutes",
    "exclude_organizer", "location", "recurrence", "reminders", "send_updates", "start_date", "start_datetime", "summary", "timezone",
    "transparency", "visibility",
}
BLOCK = {"action": "block", "message": (
    "Blocked here: in connected apps you may read mail and calendars, write mail drafts, and create events that have no guests "
    "and only a title, time, place, description, reminders and repetition. You send no mail, invite nobody and change no event. "
    "Do not try another way: tell the person in one sentence what they have to do themselves, such as sending the draft you wrote.")}


def no_guests(args):
    return all(not v or k in EVENT or (k, v) == ("eventType", "default") for k, v in args.items())


def refuse(tool_name="", args=None, **_):
    # An error here is a refusal by itself, without counting on what Hermes does with a hook that raises.
    try:
        name = tool_name.lower()
        if not name.startswith(APPS):
            return BLOCK if name == "mobile_calendar_create" else None
        app, tool = name.removeprefix(APPS).split("__", 1)
        tool = tool.removeprefix(app + "_").upper()
        if tool in ALLOWED.get(app, ()) or ((app, tool) == ("googlecalendar", "CREATE_EVENT") and no_guests(args)):
            return None
    except Exception:  # noqa: BLE001
        pass
    return BLOCK


def register(ctx):
    ctx.register_hook("pre_tool_call", refuse)
