#!/usr/bin/env python3
"""The play's second run of agent_host, for agent_second_bot: it takes nothing of the first bot's, the first bot's files stay as
they are but for one line, and what would leave a bot unwatched or mixed up with the other is refused."""
import base64
import difflib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = Path(__file__).resolve().parent.parent
ROLE = ROOT / "roles/agent_host"
KEYS = {f"{bot}_{key}": f"{bot}-{key}" for bot in ("hermes", "helperbot")
        for key in ("discord_bot_token", "openrouter_api_key", "honcho_api_key")}
MAP = {"name": "helperbot", "agent_model": "other-model:4b", "agent_discord_allowed_users": ["100000000000000009"],
       "agent_discord_home_channel": "100000000000000008", "agent_memory_people": [{"name": "sam", "discord": "100000000000000009"}]}
# The label Hermes 0.23.6 gives the sandboxes of a bot with this docker_shared_container_key.
LABEL = "hermes-profile=helperbot-843bd265aef3"
SANDBOX = {"agent_lan_resolver": "192.0.2.1", "agent_sandbox": {
    "repo": "example/tool", "commit": "0" * 40, "dockerfile": "homelab/Dockerfile", "mount": "/work", "data_repo": "example/tool-data", "memory_mib": 2048}}


def load(path):
    return DataLoader().load_from_file(str(ROOT / path), trusted_as_template=True)


FIRST_PLAY, SECOND_PLAY = load("playbooks/hermes.yml")[1:]
# The example's host, with every other setting away from the role's default too.
HOST = {**load("examples/instance/inventory/hosts.yml")["all"]["children"]["agents"]["hosts"]["hermes"],
        "agent_disabled_toolsets": [], "agent_extra_toolsets": ["kanban"], "agent_discord_auto_thread": False,
        "agent_discord_thread_require_mention": True, "agent_memory_workspace": "home", "agent_skills": ["one"],
        "agent_mcp_servers": [{"name": "staging", "url": "https://mcp.example.com", "client_id": "c", "redirect_port": 8765,
                               "scope": "s", "tools_include": ["t"]}],
        "contained_guest_probe_fragments": ["hermes", "helperbot"]}
WITH_SECOND = {**HOST, "agent_second_bot": MAP}
# What the play finds on the VM.
FOUND = {"_agent_memory_ip": "100.64.0.12", "_agent_llm": {"stdout": "100.64.0.9"},
         "_agent_managed": {"stat": {"checksum": "abc"}}, "inventory_hostname": "hermes", "edge_secrets": KEYS}


def templar(host, second=False, **more):
    """In the order Ansible gives them: the role's defaults, the inventory, the play's vars, the role's vars."""
    return Templar(loader=DataLoader(), variables={
        **load("playbooks/group_vars/all/pins.yml"), **load("roles/agent_host/defaults/main.yml"), **host,
        **(SECOND_PLAY["vars"] if second else {}), **load("roles/agent_host/vars/main.yml"), **FOUND, **more})


def tasks(name):
    return load(f"roles/agent_host/tasks/{name}.yml")


def task(name, file="verify"):
    return next(t for t in tasks(file) if t["name"] == name)


def files(host, second=False):
    """Every file the role renders for a bot, by its path on the VM."""
    out = {}
    asked = (host.get("agent_second_bot", {}) if second else host).get("agent_sandbox")
    for t in [*tasks("main"), *tasks("memory"), *(tasks("sandbox") if asked else [])]:
        spec = t.get("ansible.builtin.template") or t.get("ansible.builtin.copy") or {}
        for item in t.get("loop", [None]) if isinstance(t.get("loop", []), list) else []:
            engine = templar(host, second, **t.get("vars", {}), item=item)
            if "dest" not in spec or not ("content" in spec or str(engine.template(spec["src"])).endswith(".j2")):
                continue
            source = spec["content"] if "content" in spec else trust_as_template((ROLE / "templates" / engine.template(spec["src"])).read_text())
            out[engine.template(spec["dest"])] = engine.template(source, overrides={"trim_blocks": True})
    return out


def changes(old, new):
    return [line for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
            if not line.startswith(("---", "+++", "@@"))]


def held(conditions, engine):
    return [bool(engine.evaluate_conditional(c)) for c in ([conditions] if isinstance(conditions, str) else conditions)]


class Settings(unittest.TestCase):
    def test_the_second_play_sets_every_name_the_role_reads(self):
        read = set()
        for f in (*ROLE.rglob("*.yml"), *ROLE.rglob("*.j2")):
            code = re.sub(r"(^|\s)#.*", "", f.read_text())
            read |= set(re.findall(r"(?<![\w.$])agent_(?!host_)\w+", code))
        # The two guests both bots use; the map itself; and the workspace, whose agent_host_ name the play sets.
        others = {"agent_llm_host", "agent_memory_host", "agent_second_bot", "agent_memory_workspace"}
        self.assertEqual(read - set(SECOND_PLAY["vars"]), others)

    def test_what_the_map_may_hold_is_what_the_play_takes_from_it(self):
        taken = {k for k, v in SECOND_PLAY["vars"].items() if str(v).startswith("{{ agent_second_bot.%s " % k)}
        everything = {"agent_second_bot": {**MAP, **{k: 1 for k in taken}}}
        self.assertEqual(self.refused({**HOST, **everything}), [])
        self.assertTrue(taken >= set(MAP) - {"name"})
        fixed = {"agent_tool_servers", "agent_container_memory_mib"}
        self.assertEqual({k for k in SECOND_PLAY["vars"] if not k.startswith("agent_host_")}, taken | fixed)

    def refused(self, host, **secrets):
        """The names of the play's own asserts that do not hold."""
        engine = {"edge_secrets": {**KEYS, **secrets}}
        return [t["name"] for t in SECOND_PLAY["pre_tasks"] if "ansible.builtin.assert" in t
                and not all(held(t["ansible.builtin.assert"]["that"], templar(host, True, **{**engine, **t.get("vars", {})})))]

    def test_what_is_refused(self):
        settings, token = (t["name"] for t in SECOND_PLAY["pre_tasks"] if "ansible.builtin.assert" in t)
        self.assertEqual(self.refused(WITH_SECOND), [])
        for change in ({"name": "hermes"}, {"name": "tools"}, {"name": "Helperbot"}, {"name": "a-bot"}, {"name": "a" * 18 + "bot"},
                       {"agent_modell": "x"}, {"agent_tool_servers": []}, {"agent_memory_workspace": "home"}):
            with self.subTest(change):
                self.assertIn(settings, self.refused({**HOST, "agent_second_bot": {**MAP, **change}}))
        self.assertEqual(self.refused({**WITH_SECOND, "contained_guest_probe_fragments": ["hermes"]}), [settings])
        self.assertEqual(self.refused(WITH_SECOND, helperbot_discord_bot_token=KEYS["hermes_discord_bot_token"]), [token])

    def test_a_probe_that_merges_the_files_is_refused(self):
        look = next(t for t in SECOND_PLAY["pre_tasks"] if "ansible.builtin.command" in t)
        argv = look["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[-1], "/usr/local/sbin/homelab-probe")
        with tempfile.NamedTemporaryFile("w") as f:
            for text, code in (("def with_fragments(config):\n", 1), ("def by_file(config):\n", 0)):
                f.seek(0)
                f.truncate()
                f.write(text)
                f.flush()
                self.assertEqual(subprocess.run([*argv[:-1], f.name], check=False).returncode, code)


class Names(unittest.TestCase):
    def test_what_a_task_reads_is_its_own_or_kept_by_an_earlier_step(self):
        """A task's vars are gone after it: a later one that reads them fails only on the VM."""
        def flat(tasks):
            for t in tasks:
                blocks = [t[k] for k in ("block", "rescue", "always") if k in t]
                yield from [{k: v for k, v in t.items() if k not in ("block", "rescue", "always")}] if blocks else [t]
                for b in blocks:
                    yield from ({**i, "vars": {**t.get("vars", {}), **i.get("vars", {})}} for i in flat(b))
        everything = [(f.name, t) for d in ("tasks", "handlers") for f in sorted((ROLE / d).glob("*.yml"))
                      for t in flat(load(f"roles/agent_host/{d}/{f.name}") or [])]
        kept = {t["register"] for _, t in everything if "register" in t}
        kept |= {k for _, t in everything for k in t.get("ansible.builtin.set_fact", {})}
        for file, t in everything:
            read = set(re.findall(r"\b_agent_\w+", str({k: v for k, v in t.items() if k not in ("name", "register")})))
            self.assertEqual(read - kept - set(t.get("vars", {})), set(), f"{file}: {t.get('name')}")


class Files(unittest.TestCase):
    maxDiff = None

    def test_a_second_bot_changes_one_line_of_the_first_ones_files(self):
        alone, beside = files(HOST), files(WITH_SECOND)
        self.assertEqual(set(alone), set(beside))
        self.assertEqual({p: changes(alone[p], beside[p]) for p in alone if alone[p] != beside[p]}, {
            "/etc/systemd/system/hermes.service": [
                "-ExecStartPre=/bin/sh -c 'docker ps -aq --filter label=hermes-agent=1 | xargs -r docker rm -f'",
                "+ExecStartPre=/bin/sh -c 'docker ps -aq --filter label=hermes-agent=1 --filter label=hermes-profile=default"
                " | xargs -r docker rm -f'"]})

    def test_the_second_bot_is_a_new_host_with_the_maps_settings_and_names_of_its_own(self):
        """Compared with a host that has only the map's settings, so nothing of the first bot's can be in it."""
        new_host = {**{k: v for k, v in MAP.items() if k != "name"}, "agent_memory": "honcho",
                    **{k: HOST[k] for k in ("agent_llm_host", "agent_memory_host")}}
        new, second = files(new_host), files(WITH_SECOND, second=True)
        paths = {"/etc/hermes-managed/": "/etc/helperbot-managed/", "/opt/hermes-compose/": "/opt/helperbot-compose/",
                 "/etc/systemd/system/hermes.": "/etc/systemd/system/helperbot.", "/etc/homelab/probe.d/hermes.": "/etc/homelab/probe.d/helperbot.",
                 "/opt/data/": "/opt/helperbot/"}
        renamed = {}
        for path, text in new.items():
            for old, name in paths.items():
                path = path.replace(old, name)
            for old, name in {**paths, "/opt/data": "/opt/helperbot", "/var/lib/homelab/hermes-config": "/var/lib/homelab/helperbot-config"}.items():
                text = text.replace(old, name)
            renamed[path] = text
        self.assertEqual(set(renamed), set(second))
        self.assertEqual({p: changes(renamed[p], second[p]) for p in second if renamed[p] != second[p]}, {
            "/etc/helperbot-managed/config.yaml": ["+  docker_shared_container_key: helperbot"],
            "/etc/helperbot-managed/hermes.env": [
                "+HERMES_HOME=/opt/helperbot", "+HERMES_WRITE_SAFE_ROOT=/opt/helperbot",
                "-DISCORD_BOT_TOKEN=hermes-discord_bot_token", "+DISCORD_BOT_TOKEN=helperbot-discord_bot_token",
                "-OPENROUTER_API_KEY=hermes-openrouter_api_key", "-HONCHO_API_KEY=hermes-honcho_api_key",
                "+OPENROUTER_API_KEY=helperbot-openrouter_api_key", "+HONCHO_API_KEY=helperbot-honcho_api_key"],
            "/etc/helperbot-managed/honcho.json": [
                '-  "aiPeer": "hermes",', '+  "aiPeer": "helperbot",', '-  "workspace": "household"', '+  "workspace": "helperbot"'],
            "/etc/homelab/probe.d/helperbot.json": [
                '-        "container": "hermes",', '+        "container": "helperbot",', '+    "name": "helperbot",'],
            "/opt/helperbot-compose/compose.yaml": [
                "-name: hermes", "+name: helperbot", "-  hermes:", "+  helperbot:",
                "-    container_name: hermes", "+    container_name: helperbot", "+      - /opt/helperbot-user:/opt/data"],
            "/etc/systemd/system/helperbot.service": [
                "-Description=Hermes Agent (Compose project hermes)", "+Description=Hermes Agent (Compose project helperbot)",
                "-ExecStartPre=/bin/sh -c 'docker ps -aq --filter label=hermes-agent=1 | xargs -r docker rm -f'",
                f"+ExecStartPre=/bin/sh -c 'docker ps -aq --filter label=hermes-agent=1 --filter label={LABEL} | xargs -r docker rm -f'"]})

    def test_the_home_has_one_path_in_the_container(self):
        """Hermes keeps its credential files out of a chat by their path under its home: a second path would get around that."""
        compose = yaml.safe_load(files(WITH_SECOND, second=True)["/opt/helperbot-compose/compose.yaml"])["services"]["helperbot"]
        sources = [v.split(":")[0] for v in compose["volumes"]]
        self.assertEqual(sources.count("/opt/helperbot"), 1)
        self.assertNotIn("/opt/data", sources)

    def test_no_name_in_the_tasks_is_fixed_to_the_first_bot(self):
        # The evals and the tools project are the first bot's only; hermes-config-guard is one script for both.
        fixed = re.compile(r"hermes\.service(?!\.j2)|/hermes\.service|probe\.d/hermes|hermes-managed|hermes-compose|homelab/hermes-config"
                           r"|edge_secrets\.hermes_|name: hermes\b|/opt/data")
        found = []
        for f in (*(ROLE / "tasks").iterdir(), *(ROLE / "handlers").iterdir(), *(ROLE / "templates").iterdir()):
            if f.name in ("evals.yml", "tools.yml", "hermes-evals.service.j2", "tools.service.j2", "tools-compose.yaml.j2"):
                continue
            found += [f"{f.name}: {line.strip()}" for line in f.read_text().splitlines()
                      if fixed.search(line) and not line.lstrip().startswith(("#", "- name:"))]
        self.assertEqual(found, ["compose.yaml.j2: - {{ agent_host_user_dir }}:/opt/data"])


BROWSER = {"agent_browser": {"memory_mib": 1024}, "agent_discord_allowed_channels": [MAP["agent_discord_home_channel"], "100000000000000005"]}


class Browser(unittest.TestCase):
    maxDiff = None
    host = {**HOST, "agent_second_bot": {**MAP, **SANDBOX, **BROWSER}}

    def test_what_it_adds_to_the_bots_files(self):
        plain, own = files({**HOST, "agent_second_bot": {**MAP, **SANDBOX}}, True), files(self.host, True)
        self.assertEqual(files(self.host), files(WITH_SECOND))
        self.assertEqual(set(own), set(plain))
        changed = {p: changes(plain[p], own[p]) for p in plain if plain[p] != own[p]}
        compose, settings = yaml.safe_load(own["/opt/helperbot-compose/compose.yaml"]), yaml.safe_load(own["/etc/helperbot-managed/config.yaml"])
        for p in ("/opt/helperbot-compose/compose.yaml", "/etc/helperbot-managed/config.yaml", "/etc/homelab/probe.d/helperbot.json"):
            changed.pop(p, None)
        self.assertEqual(changed, {
            "/etc/homelab/helperbot-net.nft": ['-    elements = { "br-843bd265s" }', '+    elements = { "br-843bd265s", "br-843bd265w" }'],
            "/etc/systemd/system/helperbot.service": [
                "+ExecStartPre=/usr/local/sbin/agent-network helperbot-web br-843bd265w",
                "+ExecStartPre=/usr/local/sbin/agent-network helperbot-browser br-843bd265b --internal "
                "--opt com.docker.network.bridge.gateway_mode_ipv4=isolated"]})
        self.assertEqual((settings["discord"]["allowed_channels"], settings["plugins"]["entries"]["bot-limits"]),
                         (",".join(BROWSER["agent_discord_allowed_channels"]), {"settings": {"direct_messages": False}}))
        self.assertEqual(settings["mcp_servers"], {"web-pages": {"url": "http://helperbot-browser:8931/mcp", "tools": {"include": [
            "browser_navigate", "browser_navigate_back", "browser_snapshot", "browser_find", "browser_click", "browser_wait_for", "browser_tabs"]}}})
        bot, browser = compose["services"]["helperbot"], compose["services"]["helperbot-browser"]
        self.assertEqual((bot["networks"], sorted(compose["networks"])), (["default", "browser"], ["browser", "web"]))
        self.assertEqual({k: v for k, v in browser.items() if k not in ("command", "image")}, {
            "container_name": "helperbot-browser", "restart": "no", "init": True, "read_only": True, "tmpfs": ["/tmp:mode=1777"],
            "environment": {"HOME": "/tmp"}, "cap_drop": ["ALL"], "cap_add": ["SYS_CHROOT"], "pids_limit": 512, "mem_limit": "1024m", "memswap_limit": "1024m",
            "security_opt": ["no-new-privileges:true", "seccomp=/etc/homelab/helperbot-browser/seccomp.json"], "dns": ["192.0.2.1"],
            "networks": ["browser", "web"]})
        self.assertIn("--sandbox", browser["command"])

    def test_what_is_refused(self):
        home, browser = "The home channel is one the bot answers in", "A browser is for a bot with a sandbox of its own, whose network rule covers both"

        def refused(name, *drop, **change):
            there = {k: v for k, v in {**MAP, **SANDBOX, **BROWSER, **change}.items() if k not in drop}
            engine, check = templar({**HOST, "agent_second_bot": there}, True), task(name, "main")
            self.assertEqual(held(check["when"], engine), [True])
            that = check["ansible.builtin.assert"]["that"]
            return not all(held(that if isinstance(that, list) else [that], engine))
        self.assertFalse(refused(home) or refused(browser))
        self.assertTrue(refused(home, agent_discord_allowed_channels=["100000000000000005"]))
        self.assertTrue(refused(browser, "agent_sandbox"))
        for value in ({"memory_mib": 0}, {"memory_mib": "1g"}, {"memory_mib": 1024, "tools": ["browser_type"]}, {"tools": []}):
            self.assertTrue(refused(browser, agent_browser=value), value)


class DirectMessagesAndHint(unittest.TestCase):
    HINT = "A tool is in /opt/tool.\nRead: /opt/tool/README.md first.\n"

    def settings(self, **change):
        return yaml.safe_load(files({**HOST, "agent_second_bot": {**MAP, **SANDBOX, **change}}, True)["/etc/helperbot-managed/config.yaml"])

    def test_every_channel_ignored_leaves_direct_messages(self):
        settings = self.settings(agent_discord_ignored_channels=["*"], agent_browser={"memory_mib": 1024})
        self.assertEqual(settings["discord"]["ignored_channels"], "*")
        self.assertNotIn("allowed_channels", settings["discord"])
        self.assertEqual(settings["discord"]["allow_from"], MAP["agent_discord_allowed_users"])
        self.assertIs(settings["plugins"]["entries"]["bot-limits"]["settings"]["direct_messages"], True)

    def test_an_ignored_channel_is_an_id_or_every_one(self):
        check = task("The inventory and the guest's secrets hold what Hermes needs", "main")["ansible.builtin.assert"]["that"]
        for channels, good in ((["*"], True), (["100000000000000005"], True), (["**"], False), (["general"], False), (["*", "x"], False)):
            engine = templar({**HOST, "agent_second_bot": {**MAP, "agent_discord_ignored_channels": channels}}, True)
            self.assertEqual(all(held(check, engine)), good, channels)

    def test_the_hint_is_added_as_written_and_changes_nothing_else(self):
        with_hint, without = self.settings(agent_environment_hint=self.HINT), self.settings()
        self.assertEqual(with_hint["agent"].pop("environment_hint"), self.HINT)
        self.assertEqual(with_hint, without)
        self.assertNotIn("environment_hint", without["agent"])

    def test_a_short_model_name_is_added_as_written_and_changes_nothing_else(self):
        names = {"big": {"provider": "openrouter", "model": "example/model-1"}}
        with_names, without = self.settings(agent_model_aliases=names), self.settings()
        self.assertEqual(with_names.pop("model_aliases"), names)
        self.assertEqual(with_names, without)

    def test_its_file_tools_write_where_its_commands_keep_their_files(self):
        for extra, roots in (({}, "/opt/helperbot"), (SANDBOX, "/opt/helperbot:/work")):
            env = files({**HOST, "agent_second_bot": {**MAP, **extra}}, True)["/etc/helperbot-managed/hermes.env"]
            self.assertIn(f"HERMES_WRITE_SAFE_ROOT={roots}", env.splitlines())


class WithoutMemory(unittest.TestCase):
    """agent_memory none: no Honcho, and not the two files Hermes remembers in when nothing is said."""
    def bot(self, **change):
        return {**HOST, "agent_second_bot": {**MAP, **SANDBOX, **change}}

    def test_nothing_of_honcho_is_left_in_its_files(self):
        # files() renders the task that writes honcho.json whether or not it runs.
        own = {p: t for p, t in files(self.bot(agent_memory="none"), True).items() if not p.endswith("/honcho.json")}
        self.assertEqual([p for p, t in own.items() if "honcho" in t.lower() or "memory_api" in t or FOUND["_agent_memory_ip"] in t], [])
        self.assertEqual(yaml.safe_load(own["/etc/helperbot-managed/config.yaml"])["memory"],
                         {"provider": "", "memory_enabled": False, "user_profile_enabled": False})
        self.assertEqual(files(self.bot(agent_memory="none")), files(WITH_SECOND))

    def test_each_kind_of_memory_runs_its_own_tasks(self):
        steps = [task(n, "main")["when"] for n in ("Hermes's memory", "Hermes's memory plugin", "A bot without a memory")]
        for change, runs in (({}, [True, True, False]), ({"agent_memory": "honcho"}, [True, True, False]), ({"agent_memory": "none"}, [False, False, True])):
            self.assertEqual([held(w, templar(self.bot(**change), True))[0] for w in steps], runs, change)

    def test_the_network_check_asks_for_a_memory_it_has(self):
        argv = task("The network of the bot's commands reaches the internet and neither the model nor the memory")["ansible.builtin.command"]["argv"]
        for memory, asked in (("honcho", ["100.64.0.9:11434", "100.64.0.12:8000"]), ("none", ["100.64.0.9:11434"])):
            words = templar(self.bot(agent_memory=memory), True).template(argv)
            self.assertEqual(words[words.index("-") + 1:], asked)

    def test_what_is_refused(self):
        check = task("The inventory and the guest's secrets hold what Hermes needs", "main")["ansible.builtin.assert"]["that"]
        for change, good in (({"agent_memory": "none"}, True), ({"agent_memory": "off"}, False), ({"agent_visible_tools": ["session_search"]}, True),
                             ({"agent_visible_tools": ["sesion_search"]}, False)):
            self.assertEqual(all(held(check, templar(self.bot(**change), True))), good, change)

    def test_a_visible_tool_leaves_the_others_hidden(self):
        plain, own = (yaml.safe_load(files(self.bot(**c), True)["/etc/helperbot-managed/config.yaml"]) for c in ({}, {"agent_visible_tools": ["session_search"]}))
        hidden = own.pop("tools")["tool_search"]["defer"]
        self.assertEqual(own, plain)
        self.assertEqual(hidden, [t for t in load("roles/agent_host/vars/main.yml")["agent_host_hidden_tools"] if t != "session_search"])


class Sandbox(unittest.TestCase):
    maxDiff = None
    host = {**HOST, "agent_second_bot": {**MAP, **SANDBOX}}

    def test_without_it_nothing_of_it_is_there(self):
        for host, second in ((HOST, False), (WITH_SECOND, False), (WITH_SECOND, True), (self.host, False)):
            text = "\n".join(f"{p}\n{t}" for p, t in files(host, second).items())
            for word in ("-net", "-data", "-browser", "bot-limits", "allowed_channels", "sandboxes.slice", "docker_network: true", 'restart: "no"', "nft_tables"):
                self.assertNotIn(word, text)
            self.assertIn("docker_volumes: []", text)
        self.assertEqual(files(self.host), files(WITH_SECOND))

    def test_what_it_adds_to_the_bots_files(self):
        plain, own = files(WITH_SECOND, True), files(self.host, True)
        self.assertEqual({p: changes(plain[p], own[p]) for p in plain if plain[p] != own[p]}, {
            "/etc/helperbot-managed/config.yaml": [
                "+  container_memory: 2048", "+  credential_files: []", "-  docker_extra_args: []", "+  docker_extra_args:",
                "+  - --network=helperbot-sandbox", "+  - --dns=192.0.2.1", "+  - --cgroup-parent=helperbot-sandboxes.slice",
                "-  docker_image: nousresearch/hermes-sandbox:v0.23.6-desktop@sha256:9bcea80aae9d70848750032b6be2da19d17e18a740542e1919e8e07d41608fa2",
                "+  docker_image: homelab-sandbox/helperbot:" + "0" * 40, "-  docker_network: false", "+  docker_network: true",
                "-  docker_volumes: []", "+  docker_volumes:", "+  - /opt/helperbot-data/files:/work"],
            "/etc/helperbot-managed/hermes.env": ["-HERMES_WRITE_SAFE_ROOT=/opt/helperbot", "+HERMES_WRITE_SAFE_ROOT=/opt/helperbot:/work"],
            "/etc/homelab/probe.d/helperbot.json": [
                '+    "data_sync": {', '+        "minutes": 60,', '+        "stamp": "/opt/helperbot-data/git/synced"', "+    },",
                '+    "nft_tables": [', '+        "agent-helperbot"', "+    ],"],
            "/etc/systemd/system/helperbot.service": [
                "+Requires=helperbot-net.service", "+Wants=helperbot-data.service", "+After=helperbot-net.service helperbot-data.service",
                "+# What it writes into an empty folder would keep the repository's files out for good.",
                "+AssertPathExists=/opt/helperbot-data/git/synced",
                "+ExecStartPre=/usr/local/sbin/agent-network helperbot-sandbox br-843bd265s"],
            "/opt/helperbot-compose/compose.yaml": [
                "-    restart: unless-stopped",
                "+    # With any other policy Docker starts it after a crash of the VM without asking the unit, which waits for the network rule.",
                '+    restart: "no"', "+      # The same path as on the VM: Hermes looks there for a file a command made, to send it to the chat.",
                "+      - /opt/helperbot-data/files:/opt/helperbot-data/files:ro"]})
        self.assertEqual(set(own) - set(plain), {
            "/etc/homelab/helperbot-net.nft",
            *(f"/etc/systemd/system/helperbot-{u}" for u in ("net.service", "data.service", "data.timer", "sandboxes.slice"))})

    def refused(self, second=True, resolver="192.0.2.1", drop=(), **change):
        sandbox = {k: v for k, v in {**SANDBOX["agent_sandbox"], **change}.items() if k not in drop}
        there = {"agent_lan_resolver": resolver, "agent_sandbox": sandbox}
        engine = templar({**HOST, "agent_second_bot": {**MAP, **there}} if second else {**HOST, **there}, second)
        check = task("A sandbox of the instance's own is a second bot's and is described in full", "main")
        self.assertEqual(held(check["when"], engine), [True])
        return not all(held(check["ansible.builtin.assert"]["that"], engine))

    def test_a_sandbox_that_is_not_described_in_full_is_refused(self):
        self.assertFalse(self.refused())
        self.assertTrue(self.refused(second=False))
        self.assertTrue(self.refused(resolver=""))
        for key in SANDBOX["agent_sandbox"]:
            with self.subTest(key):
                self.assertTrue(self.refused(drop=(key,)))
        for key, value in (("repo", "https://github.com/example/tool"), ("commit", "main"), ("commit", "0" * 39), ("dockerfile", "../Dockerfile"),
                           ("dockerfile", "/etc/passwd"), ("mount", "work"), ("mount", "/root"), ("mount", "/opt"), ("mount", "/work:rw"),
                           ("data_repo", "example/tool data"), ("memory_mib", 0), ("memory_mib", "2g"), ("network", "host"),
                           ("skills", "homelab/skills"), ("skills", "/opt/../etc"), ("skills", "")):
            with self.subTest((key, value)):
                self.assertTrue(self.refused(**{key: value}))
        check = task("A sandbox of the instance's own is a second bot's and is described in full", "main")
        self.assertEqual(held(check["when"], templar(WITH_SECOND, True)), [False])

        self.assertFalse(self.refused(skills="/opt/tool/skills"))

    def test_an_old_probe_is_refused(self):
        look = next(t for t in SECOND_PLAY["pre_tasks"] if "watches the sandbox" in t["name"])
        self.assertEqual(look["ansible.builtin.command"]["argv"], ["grep", "-qF", "def data_sync(", "/usr/local/sbin/homelab-probe"])
        self.assertEqual([all(held(look["when"], templar(h, True, ansible_check_mode=False))) for h in (self.host, WITH_SECOND)], [True, False])

    def test_the_image_built_here_is_not_pulled(self):
        look = task("Images the VM holds", "main")
        for host, wanted in ((WITH_SECOND, 2), (self.host, 1)):
            images = templar(host, True).template(look["loop"])
            self.assertEqual((len(images), images[0].split(":")[0]), (wanted, "nousresearch/hermes-agent"))

    def test_a_changed_rule_is_loaded_before_anything_after_it_can_fail(self):
        names = [t["name"] for t in tasks("sandbox")]
        load_it = tasks("sandbox")[names.index("The rule holds from now on and from every boot")]["ansible.builtin.systemd_service"]
        for changed, state in ((True, "reloaded"), (False, "started")):
            self.assertEqual(templar(self.host, True, _agent_net_rule={"changed": changed}).template(load_it["state"]), state)
        self.assertLess(names.index("The rule holds from now on and from every boot"), names.index("The image and the data, from GitHub"))
        main = [t["name"] for t in tasks("main")]
        # GitHub may refuse a key: the probe's file must be there by then, or the VM's whole verdict is probe-config.
        self.assertLess(main.index("What the VM's probe checks of Hermes"), main.index("The bot's own sandbox"))
        self.assertLess(main.index("The bot's own sandbox"), main.index("The unit that starts it"))

    def test_a_host_key_with_another_fingerprint_is_not_taken(self):
        spec = next(t for t in tasks("sandbox") if "GitHub's host key" in t["name"])["ansible.builtin.shell"]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for name in ("theirs", "another"):
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", d / name], check=True)
            pin = subprocess.run(["ssh-keygen", "-lf", d / "theirs.pub"], capture_output=True, text=True, check=True).stdout.split()[1][7:]
            scan, known = d / "ssh-keyscan", d / "known_hosts"

            def run(shown):
                scan.write_text(f"#!/bin/sh\necho scanned >> {d}/log\n" + (f"echo \"[ssh.github.com]:443 $(cat {d / shown})\"\n" if shown else "exit 1\n"))
                scan.chmod(0o755)
                ran = subprocess.run([spec["executable"], "-c", spec["cmd"]], capture_output=True, text=True, check=False,
                                     env={"PATH": f"{d}:/usr/bin:/bin", "FILE": str(known), "PIN": pin})
                return ran.returncode, ran.stdout.strip()
            for shown in ("another.pub", None):
                self.assertEqual((run(shown), known.exists()), ((1, ""), False))
            self.assertEqual(run("theirs.pub"), (0, "changed"))
            self.assertIn((d / "theirs.pub").read_text().split()[1], known.read_text())
            self.assertEqual((run("theirs.pub"), len((d / "log").read_text().split())), ((0, ""), 3))
            known.write_text(f"[ssh.github.com]:443 {(d / 'another.pub').read_text()}")
            self.assertEqual(run("theirs.pub"), (0, "changed"))
            self.assertEqual([f.name for f in d.glob("known_hosts*")], ["known_hosts"])

    def test_the_network_script(self):
        with tempfile.TemporaryDirectory() as d:
            docker, log = Path(d) / "docker", Path(d) / "log"
            for held_bridge, code, made in ((None, 0, True), ("br-1s", 0, False), ("br-2s", 1, False), ("", 1, False)):
                there = "exit 1" if held_bridge is None else f"echo '{held_bridge}'; exit 0"
                docker.write_text(f'#!/bin/sh\n[ "$2" = inspect ] && {{ {there}; }}\necho "$@" > {log}\n')
                docker.chmod(0o755)
                log.unlink(missing_ok=True)
                ran = subprocess.run([ROLE / "files/agent-network", "a-net", "br-1s", "--internal"], env={"PATH": f"{d}:/usr/bin:/bin"},
                                     capture_output=True, check=False)
                self.assertEqual((ran.returncode, log.exists()), (code, made), held_bridge)
                if made:
                    self.assertEqual(log.read_text(), "network create --opt com.docker.network.bridge.name=br-1s --internal a-net\n")


class Deploy(unittest.TestCase):
    def test_a_unit_that_would_remove_other_sandboxes_than_its_bots_fails(self):
        check = task("The unit's filter is the label this bot's sandboxes get")
        for second, label in ((False, "hermes-profile=default"), (True, LABEL)):
            self.assertIn(f"--filter label={label} ", files(WITH_SECOND, second)[f"/etc/systemd/system/{'helperbot' if second else 'hermes'}.service"])
            for said, failed in ((label, False), ("hermes-profile=other", True), ("", True)):
                with self.subTest(second=second, said=said):
                    result = {"rc": 0, "stdout_lines": ["a warning", said] if said else []}
                    self.assertEqual(held(check["failed_when"], templar(WITH_SECOND, second, _agent_sandbox_label=result)), [failed])
        self.assertEqual(held(check["when"], templar(HOST, ansible_check_mode=False)), [False])

    def test_a_skill_folder_outside_the_second_bots_home_fails(self):
        check = task("The second bot's own settings name no skill folder outside its home")
        self.assertEqual((held(check["when"], templar(WITH_SECOND)), held(check["when"], templar(WITH_SECOND, True))), ([False], [True]))
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "config.yaml"
            for text, code in (("a: 1\n", 0), ("skills:\n", 0), ("skills: {external_dirs: [], trusted_project_dirs: []}\n", 0),
                               ("skills: {external_dirs: [~/skills]}\n", 1), ("skills: {trusted_project_dirs: [/opt/data/p]}\n", 1)):
                config.write_text(text)
                ran = subprocess.run([sys.executable, "-", str(config)], input=check["ansible.builtin.command"]["stdin"],
                                     capture_output=True, text=True, check=False)
                self.assertEqual(ran.returncode, code, text + ran.stderr)

    def test_the_last_run_reads_the_verdict_of_both(self):
        read = task("Read it")
        for host, second, reads in ((HOST, False, True), (WITH_SECOND, False, False), (WITH_SECOND, True, True)):
            self.assertEqual(held(read["when"], templar(host, second, ansible_check_mode=False)), [reads])
        for cause, failed in (("ok", False), ("mcp-auth-staging", False), ("helperbot-mcp-auth-staging", False),
                              ("helperbot-data-sync-stale", False), ("helperbot-network-rule", True), ("helperbot-hermes", True),
                              ("hermes", True), ("probe-config", True)):
            verdict = {"content": base64.b64encode(f"1700000000 {cause}\n".encode()).decode()}
            self.assertEqual(held(read["failed_when"], templar(WITH_SECOND, True, _agent_verdict=verdict)), [failed], cause)

    def test_nothing_restarts_before_the_unit_is_there(self):
        """The second run's handler guard is open from the start: the first run registered the unit."""
        main = tasks("main")
        names = [t["name"] for t in main]
        unit, end = names.index("The unit that starts it"), names.index("A check of a bot the VM does not have yet ends here")
        early = [t["ansible.builtin.include_tasks"] for t in main[:end] if "ansible.builtin.include_tasks" in t]
        self.assertEqual(early, ["memory.yml", "tools.yml", "sandbox.yml", "browser.yml"])
        flushes = [f for f in early if any(t.get("ansible.builtin.meta") == "flush_handlers" for t in tasks(f[:-4]))]
        self.assertEqual(flushes, ["tools.yml"])
        self.assertEqual(held(main[names.index("Hermes's tool servers")]["when"], templar(WITH_SECOND, True)), [False])
        self.assertLess(unit, end)
        self.assertEqual(main[end + 1]["ansible.builtin.meta"], "flush_handlers")
        for check, there, ends in ((True, False, True), (True, True, False), (False, False, False)):
            engine = templar(WITH_SECOND, True, ansible_check_mode=check, _agent_unit={"stat": {"exists": there}})
            self.assertEqual(held(main[end]["when"], engine), [ends])


if __name__ == "__main__":
    unittest.main()
