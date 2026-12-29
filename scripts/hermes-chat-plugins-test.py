#!/usr/bin/env python3
"""The plugins the inventory turns on. local-model-only: no turn on another model, and no cloud key in the container.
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
        class Broken(dict):
            def get(self, *_):
                raise OSError
        self.assertEqual(self.answer(Broken(), "example-model:9b")["action"], "block")

    def test_the_cloud_key_is_in_the_container_only_without_it(self):
        self.assertNotIn("cloud-key", environment())
        self.assertIn("OPENROUTER_API_KEY=cloud-key", environment(agent_local_model_only=False).splitlines())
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
