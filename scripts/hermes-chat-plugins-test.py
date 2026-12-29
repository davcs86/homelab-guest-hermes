#!/usr/bin/env python3
"""The plugins the inventory turns on. local-model-only: no turn on another model, and no cloud key in the container.
bot-limits: no direct message to a bot with a list of channels, and no address in the browser but a web page's.
sends-nothing: in connected apps it reads, writes drafts and creates events without guests, and nothing else.
no-installs: a chat adds no tool server, plugin or skill, and still connects a person's apps.
super-agent: the archive is the pin's, it governs Discord, and it leaves every call the calendar block refuses refused.

The archive comes from SUPER_AGENT_ARCHIVE when set, else from GitHub at the pinned commit."""
import hashlib
import importlib.util
import io
import os
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = Path(__file__).resolve().parent.parent
ROLE = ROOT / "roles/agent_host"
KEYS = {"hermes_discord_bot_token": "discord-token", "hermes_openrouter_api_key": "cloud-key", "hermes_honcho_api_key": "memory-key"}


def load(path):
    return DataLoader().load_from_file(str(ROOT / path), trusted_as_template=True)


def templar(**inventory):
    host = load("examples/instance/inventory/hosts.yml")["all"]["children"]["agents"]["hosts"]["hermes"]
    return Templar(loader=DataLoader(), variables={
        **load("playbooks/group_vars/all/pins.yml"), **load("roles/agent_host/defaults/main.yml"),
        **load("roles/agent_host/vars/main.yml"), **host, "edge_secrets": KEYS, **inventory})


def managed(**inventory):
    return templar(**inventory).template(trust_as_template("{{ agent_host_managed }}"))


def environment(**inventory):
    text = (ROLE / "templates/hermes.env.j2").read_text()
    return templar(**inventory).template(trust_as_template(text), overrides={"trim_blocks": True})


def archive() -> bytes:
    if os.environ.get("SUPER_AGENT_ARCHIVE"):
        return Path(os.environ["SUPER_AGENT_ARCHIVE"]).read_bytes()
    url = f"https://codeload.github.com/JerryLiu369/hermes-super-agent/tar.gz/{PINS['super_agent_plugin_ref']}"
    for wait in (3, 10, None):
        try:
            with urllib.request.urlopen(url, timeout=60) as answer:
                return answer.read()
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)
    raise AssertionError("unreachable")


def plugin(folder: Path, name: str):
    """A plugin's folder as Hermes loads it: a package whose register() is given the hooks to fill."""
    spec = importlib.util.spec_from_file_location(name, folder / "__init__.py", submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Context:
    def __init__(self, settings):
        self.settings, self.hooks = settings, {}

    def get_config(self, key, default=None):
        # Hermes 0.23.6, hermes_cli/plugins_state.py: these names are its own, and asking for one raises.
        if key.split(".")[0].lower() in ("model", "plugins", "security", "settings"):
            raise ValueError(key)
        return self.settings.get(key, default)

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_middleware(self, *_):
        """Not what these tests look at."""

    def register_system_prompt_section(self, *_, **__):
        """Not what these tests look at."""


class Broken(dict):
    def get(self, *_):
        raise OSError


PINS = yaml.safe_load((ROOT / "playbooks/group_vars/all/pins.yml").read_text())


class LocalModelOnly(unittest.TestCase):
    def answer(self, settings, model):
        ctx = Context(settings)
        plugin(ROLE / "files/local-model-only", "local_model_only").register(ctx)
        return ctx.hooks["pre_llm_call"](session_id="s", model=model, platform="discord", user_message="hi")

    def test_only_the_deploys_model_gets_a_turn(self):
        settings = managed()["plugins"]["entries"]["local-model-only"]["settings"]
        self.assertIsNone(self.answer(settings, "example-model:9b"))
        for model in ("openai/gpt-5", "example-model", "nous/welcome", ""):
            answer = self.answer(settings, model)
            self.assertEqual(answer["action"], "block", model)
            self.assertTrue(answer["message"])      # Hermes ignores a block without a message

    def test_without_its_setting_every_model_is_refused(self):
        self.assertEqual(self.answer({}, "example-model:9b")["action"], "block")

    def test_a_setting_that_cannot_be_read_refuses_every_model(self):
        """Hermes logs a hook that raises and lets the turn run."""
        self.assertEqual(self.answer(Broken(), "example-model:9b")["action"], "block")

    def test_the_cloud_key_is_in_the_container_only_without_it(self):
        self.assertNotIn("cloud-key", environment())
        self.assertIn("OPENROUTER_API_KEY=cloud-key", environment(agent_local_model_only=False).splitlines())


class NoInstalls(unittest.TestCase):
    """On every bot: Hermes asks nobody before an install where it cannot draw its approval card, as in Discord."""

    def setUp(self):
        ctx = Context({})
        plugin(ROLE / "files/no-installs", "no_installs").register(ctx)
        self.hook = ctx.hooks["pre_tool_call"]

    def blocked(self, name, **args):
        answer = self.hook(tool_name=name, args=args, session_id="s")
        self.assertTrue(answer is None or (answer["action"] == "block" and answer["message"]))    # without a message Hermes ignores it
        return answer is not None

    def test_what_adds_or_switches_on_a_tool_is_refused(self):
        server = [{"name": "example", "mcp": True}]
        for action in ("install", "enable", "authorize", " Install ", "ENABLE", "something_new"):
            self.assertTrue(self.blocked("manage_connections", action=action, connectors=server), action)
        for args in ({"action": "install", "items": [{"kind": "plugin", "id": "example"}]}, {"action": "search", "query": "example"}, {}):
            self.assertTrue(self.blocked("manage_catalog", **args), args)
        for args in (None, "install", ["install"]):
            self.assertEqual(self.hook(tool_name="manage_connections", args=args)["action"], "block", args)

    def test_a_person_still_connects_an_app(self):
        for args in ({}, {"action": None}, {"action": "status"}, {"action": "display"}, {"action": "connect", "connectors": ["gmail"]},
                     {"action": "reconnect", "connectors": ["gmail"], "force": True}, {"action": "rename"}):
            self.assertFalse(self.blocked("manage_connections", **args), args)

    def test_other_tools_are_left_alone(self):
        for name in ("terminal", "skill_manage", "tool_call", "connectors__gmail__FETCH_EMAILS", "mcp__example__search"):
            self.assertFalse(self.blocked(name, action="install"), name)

    def test_every_bot_has_it(self):
        loop = next(t for t in load("roles/agent_host/tasks/chat_plugins.yml") if t["name"].startswith("Hermes's list of enabled plugins"))["loop"]
        for inventory in ({}, {"agent_sends_nothing": True}, {"agent_local_model_only": True}):
            self.assertIn(("no-installs", "True"), [(i["name"], str(i["wanted"])) for i in templar(**inventory).template(loop)], inventory)


class SendsNothing(unittest.TestCase):
    def setUp(self):
        ctx = Context({})
        plugin(ROLE / "files/sends-nothing", "sends_nothing").register(ctx)
        self.hook = ctx.hooks["pre_tool_call"]

    def blocked(self, name, args=None):
        answer = self.hook(tool_name=name, args={} if args is None else args, session_id="s")
        if answer is None:
            return False
        self.assertEqual(answer["action"], "block")
        self.assertTrue(answer["message"])      # Hermes ignores a block without a message
        return True

    def test_nothing_is_sent_and_nobody_invited(self):
        """What the two apps offered on 2026-12-29 and could send a mail, invite, share, or change something."""
        for app, tools in (("gmail", "SEND_EMAIL SEND_DRAFT REPLY_TO_THREAD FORWARD_MESSAGE CREATE_FILTER UPDATE_VACATION_SETTINGS PATCH_SEND_AS "
                                     "UPDATE_SEND_AS IMPORT_MESSAGE INSERT_MESSAGE DELETE_MESSAGE MOVE_TO_TRASH BATCH_MODIFY_MESSAGES DELETE_DRAFT"),
                           ("googlecalendar", "QUICK_ADD PATCH_EVENT UPDATE_EVENT DELETE_EVENT EVENTS_MOVE EVENTS_IMPORT BATCH_EVENTS "
                                              "REMOVE_ATTENDEE ACL_INSERT ACL_PATCH ACL_UPDATE CLEAR_CALENDAR CALENDARS_DELETE EVENTS_WATCH")):
            for tool in tools.split():
                for name in (f"{app}__{tool}", f"{app}__{app.upper()}_{tool}", f"{app.title()}__{tool.lower()}"):
                    self.assertTrue(self.blocked("connectors__" + name), name)

    def test_an_event_has_no_guests(self):
        create, event = "connectors__googlecalendar__CREATE_EVENT", {"summary": "Call", "start_datetime": "2030-01-01T10:00:00", "timezone": "UTC"}
        for more in ({}, {"attendees": []}, {"attendees": None, "eventType": "default", "guestsCanModify": False}, {"send_updates": "all"},
                     {"start_date": "2030-01-01", "end_date": "2030-01-02", "reminders": {"useDefault": True}, "calendar_id": "primary"}):
            self.assertFalse(self.blocked(create, {**event, **more}), more)
            self.assertFalse(self.blocked("connectors__googlecalendar__GOOGLECALENDAR_CREATE_EVENT", {**event, **more}), more)
        for more in ({"attendees": ["someone@example.com"]}, {"attendees": "someone@example.com"}, {"Attendees": ["someone@example.com"]},
                     {"attendees": [{"email": "someone@example.com"}]}, {"guests": ["someone@example.com"]}, {"eventType": "outOfOffice"},
                     {"outOfOfficeProperties": {"autoDeclineMode": "declineAllConflictingInvitations"}}, {"something_new": 1}):
            self.assertTrue(self.blocked(create, {**event, **more}), more)
        self.assertEqual(self.hook(tool_name=create)["action"], "block")
        self.assertEqual(self.hook(tool_name=create, args="summary")["action"], "block")
        self.assertTrue(self.blocked("mobile_calendar_create", event))

    def test_it_takes_the_place_of_the_block_on_every_event(self):
        """In one step before one restart, and only where the inventory says so: a bot is never without one of the two."""
        tasks = load("roles/agent_host/tasks/chat_plugins.yml")
        loop = next(t for t in tasks if t["name"].startswith("Hermes's list of enabled plugins"))["loop"]
        lone = next(t for t in load("roles/agent_host/tasks/no_calendar_events.yml") if "It is in Hermes's list" in t["name"])
        for inventory, new in (({}, False), ({"agent_sends_nothing": False}, False), ({"agent_sends_nothing": True}, True)):
            wanted = {i["name"]: str(i["wanted"]) == "True" for i in templar(**inventory).template(loop)}
            self.assertEqual((wanted["sends-nothing"], wanted["no-calendar-events"]), (new, not new), inventory)
            self.assertIs(templar(**inventory).evaluate_conditional(lone["when"]), not new)
        self.assertLess([i["name"] for i in loop].index("sends-nothing"), [i["name"] for i in loop].index("no-calendar-events"))

    def test_a_name_split_elsewhere_is_refused(self):
        for name in ("googlecalendar_create__EVENT", "gmail_send__EMAIL", "example__GMAIL_SEND_EMAIL"):
            self.assertTrue(self.blocked("connectors__" + name, {"summary": "Call"}), name)

    def test_one_app_does_not_open_another(self):
        """Hermes asks the gateway for `<APP>_<TOOL>` first, then for `<TOOL>` as it stands."""
        for name in ("gmail__GOOGLECALENDAR_CREATE_EVENT", "googlecalendar__GMAIL_SEND_EMAIL", "googlecalendar__FETCH_EMAILS", "gmail__EVENTS_LIST"):
            self.assertTrue(self.blocked("connectors__" + name), name)

    def test_an_unknown_app_tool_or_name_is_refused(self):
        for name in ("connectors__outlook__SEND_EMAIL", "connectors__googledrive__ADD_FILE_SHARING_PREFERENCE", "connectors__gmail__SOMETHING_NEW",
                     "connectors__gmail", "connectors____", None):
            self.assertTrue(self.blocked(name), name)

    def test_reading_and_drafts_work(self):
        for name in ("gmail__FETCH_EMAILS", "gmail__GMAIL_FETCH_EMAILS", "gmail__CREATE_EMAIL_DRAFT", "gmail__UPDATE_DRAFT",
                     "googlecalendar__EVENTS_LIST", "googlecalendar__GOOGLECALENDAR_FIND_EVENT"):
            self.assertFalse(self.blocked("connectors__" + name), name)

    def test_other_tools_are_left_alone(self):
        for name in ("memory", "tool_call", "manage_connections", "terminal", "mcp__web_pages__browser_navigate"):
            self.assertFalse(self.blocked(name), name)


class BotLimits(unittest.TestCase):
    CHANNEL = {"agent_discord_allowed_channels": ["100000000000000003"]}
    BROWSER = {"agent_browser": {"memory_mib": 1024}}

    def hooks(self, settings):
        ctx = Context(settings)
        plugin(ROLE / "files/bot-limits", "bot_limits").register(ctx)
        return ctx.hooks

    def settings(self, **inventory):
        return managed(**inventory)["plugins"]["entries"]["bot-limits"]["settings"]

    def test_a_bot_with_channels_answers_no_direct_message(self):
        for inventory, dm in ((self.CHANNEL, {"action": "skip"}), (self.BROWSER, None), ({**self.CHANNEL, **self.BROWSER}, {"action": "skip"})):
            hook = self.hooks(self.settings(**inventory))["pre_gateway_dispatch"]
            for kind, wanted in (("dm", dm), ("a new kind", dm), ("group", None), ("channel", None), ("thread", None)):
                got = hook(event=SimpleNamespace(source=SimpleNamespace(chat_type=kind)), gateway=None, session_store=None)
                self.assertEqual(got and {"action": got["action"]}, wanted, (inventory, kind))

    def test_an_error_of_its_own_drops_the_message(self):
        dm = SimpleNamespace(source=SimpleNamespace(chat_type="dm"))
        for settings, event in ((Broken(), dm), ({}, dm), ({}, None), ({"direct_messages": "false"}, dm), ({"direct_messages": True}, SimpleNamespace())):
            self.assertEqual(self.hooks(settings)["pre_gateway_dispatch"](event=event)["action"], "skip")

    def test_the_browser_opens_web_pages_only(self):
        hook = self.hooks({})["pre_tool_call"]
        for tool in ("mcp__web_pages__browser_navigate", "mcp__web_pages__browser_tabs"):
            for url in ("javascript:alert(1)", " javascript:1", "JavaScript:1", "file:///etc/passwd", "data:text/html,x", "about:blank", "example.com",
                        "chrome://version", "httpx://a", ["https://example.com/"], 7):
                answer = hook(tool_name=tool, args={"url": url}, session_id="s")
                self.assertEqual((answer["action"], bool(answer["message"])), ("block", True), url)     # Hermes ignores one without a message
            for url in ("https://example.com/", "HTTP://example.com"):
                self.assertIsNone(hook(tool_name=tool, args={"url": url}, session_id="s"))
        for args in ({"action": "list"}, {"action": "list", "url": ""}, {"action": "list", "url": None}, {}):
            self.assertIsNone(hook(tool_name="mcp__web_pages__browser_tabs", args=args))
        self.assertEqual(hook(tool_name="mcp__web_pages__browser_navigate", args=None)["action"], "block")
        self.assertIsNone(hook(tool_name="web_extract", args={"url": "example.com"}))

    def test_the_name_it_looks_for_is_the_one_hermes_gives_the_browsers_tools(self):
        server = next(n for n, s in managed(**self.BROWSER)["mcp_servers"].items() if "-browser:" in s["url"])
        module = plugin(ROLE / "files/bot-limits", "bot_limits")
        self.assertEqual(module.BROWSER, f"mcp__{server.replace('-', '_')}__")
        for env in (environment(), environment(agent_local_model_only=False)):
            self.assertIn("DISCORD_BOT_TOKEN=discord-token", env.splitlines())


class SuperAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = archive()
        cls.tmp = tempfile.TemporaryDirectory()
        prefix = f"hermes-super-agent-{PINS['super_agent_plugin_ref']}/super-agent/"
        with tarfile.open(fileobj=io.BytesIO(cls.data)) as tar:
            for member in tar.getmembers():
                if member.isfile() and member.name.startswith(prefix):
                    (Path(cls.tmp.name) / member.name.removeprefix(prefix)).write_bytes(tar.extractfile(member).read())
        cls.module = plugin(Path(cls.tmp.name), "super_agent")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.ctx = Context(managed()["plugins"]["entries"]["super-agent"]["settings"])
        self.module.register(self.ctx)
        self.addCleanup(self.module._reset_all)

    def test_the_archive_is_the_pins(self):
        self.assertEqual(hashlib.sha256(self.data).hexdigest(), PINS["super_agent_plugin_sha256"])

    def test_every_setting_is_one_the_plugin_knows(self):
        self.assertEqual(set(self.ctx.settings) - set(self.module.config.DEFAULTS), set())

    def test_discord_chats_are_governed_and_scheduled_jobs_are_not(self):
        governed = self.module.context.is_governed_main
        self.assertTrue(governed(session_id="chat", platform="discord"))
        self.assertFalse(governed(session_id="cron_job_1", platform="discord"))
        self.assertFalse(governed(session_id="shell", platform="cli"))

    def test_an_ordinary_slow_turn_is_not_cut_off(self):
        """Its own limit pauses every tool it does not list, a calendar's or the weather's, after 120 seconds."""
        self.assertGreater(self.module.config.get("turn_soft_seconds"), 267)
        self.assertGreater(self.module.config.get("turn_hard_seconds"), self.module.config.get("turn_soft_seconds"))

    def test_it_never_answers_for_a_calendar_call(self):
        """Hermes lets one plugin's block win over any other answer, so silence here leaves the calendar block in force."""
        for caller in ({"session_id": "chat"}, {"session_id": "child", "task_id": "sa-1-ab"}):
            self.assertIsNone(self.ctx.hooks["pre_tool_call"](
                tool_name="connectors__googlecalendar__CREATE_EVENT", args={}, platform="discord", **caller))


def every_channel_refusals(**inventory):
    """The conditions on "every channel", of the role's asserts, that do not hold."""
    conditions = [c for t in load("roles/agent_host/tasks/main.yml") for c in t.get("ansible.builtin.assert", {}).get("that", [])
                  if "'*'" in c]
    if not conditions:
        raise AssertionError("tasks/main.yml asserts nothing about every channel")
    return [c for c in conditions if not templar(**inventory).evaluate_conditional(c)]


class EveryChannel(unittest.TestCase):
    MAPPED, GUEST = "100000000000000001", "100000000000000009"

    def test_mapped_people_only(self):
        self.assertEqual(every_channel_refusals(), [])
        self.assertEqual(every_channel_refusals(agent_discord_allowed_users=[int(self.MAPPED)]), [])

    def test_somebody_unmapped_stops_the_deploy(self):
        both = [self.MAPPED, self.GUEST]
        self.assertNotEqual(every_channel_refusals(agent_discord_allowed_users=both), [])
        self.assertNotEqual(every_channel_refusals(agent_memory_people=[]), [])
        self.assertNotEqual(every_channel_refusals(agent_memory=""), [])
        # Named channels ask for no mapping, as before the setting.
        self.assertEqual(every_channel_refusals(agent_discord_allowed_users=both,
                                                agent_discord_free_response_channels=["100000000000000002"]), [])


class Settings(unittest.TestCase):
    def test_the_two_plugins_settings_stand_side_by_side_with_what_was_there(self):
        settings = managed()
        self.assertEqual(set(settings["plugins"]["entries"]), {"super-agent", "local-model-only"})
        self.assertEqual(settings["delegation"], {"max_concurrent_children": 1, "gateway_mode": "background", "max_iterations": 90})

    def test_an_inventory_that_names_neither_changes_nothing(self):
        settings = managed(agent_super_agent=False, agent_local_model_only=False)
        self.assertNotIn("plugins", settings)
        self.assertEqual(settings["delegation"], {"max_concurrent_children": 1})

    def test_only_a_switched_chat_is_shortened_by_another_model(self):
        local = {"provider": "custom", "model": "example-model:9b", "base_url": "http://llm.example.internal:11434/v1", "fallback_chain": []}
        only_local, switchable = managed()["auxiliary"], managed(agent_local_model_only=False)["auxiliary"]
        self.assertEqual({str(v) for v in only_local.values()}, {str(only_local["vision"])})
        self.assertEqual(only_local["vision"], {**local, "model": only_local["vision"]["model"], "base_url": only_local["vision"]["base_url"]})
        # `auto` is the chat's own model; the empty names keep a model Hermes's own settings might name out of it.
        self.assertEqual(switchable.pop("compression"), {"provider": "auto", "model": "", "base_url": "", "fallback_chain": []})
        self.assertEqual(switchable, {k: v for k, v in only_local.items() if k != "compression"})

    def test_every_channel_but_the_ignored_ones(self):
        discord = managed()["discord"]
        self.assertEqual((discord["free_response_channels"], discord["ignored_channels"]), ("*", "100000000000000003"))
        self.assertFalse(discord["allow_all_users"])

    def test_admins_get_every_command_in_dms_and_channels_alike(self):
        discord = managed()["discord"]
        self.assertEqual(discord["allow_admin_from"], ["100000000000000001"])
        self.assertEqual(discord["group_allow_admin_from"], discord["allow_admin_from"])
        for commands in (discord["user_allowed_commands"], discord["group_user_allowed_commands"]):
            self.assertEqual(commands, ["new", "stop"])
        self.assertIs(discord["require_admin_for_exec_approval"], True)
        # Without admins Hermes gates nobody, as before the setting.
        ungated = managed(agent_discord_admins=[])["discord"]
        self.assertEqual((ungated["allow_admin_from"], ungated["require_admin_for_exec_approval"]), ([], False))


if __name__ == "__main__":
    unittest.main()
