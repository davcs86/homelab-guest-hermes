#!/usr/bin/env python3
"""What the instance relies on: this repository deploys nothing and holds no setting or secret; homelab-proxmox's home-play
runs its play. And what Hermes's memory relies on: a memory guest reached by a name, its key proven first."""
import hashlib
import ipaddress
import json
import re
import subprocess
import unittest
from pathlib import Path

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = Path(__file__).resolve().parent.parent
ROLE = ROOT / "roles/agent_host"


def load(path):
    return DataLoader().load_from_file(str(ROOT / path), trusted_as_template=True)


class CodeOnly(unittest.TestCase):
    def test_no_workflow_names_an_environment_or_a_secret_or_can_be_called(self):
        for f in sorted((ROOT / ".github/workflows").iterdir()):
            doc = yaml.safe_load(f.read_text())
            with self.subTest(f.name):
                self.assertNotIn("workflow_call", doc[True])        # YAML reads the key `on` as true
                self.assertEqual(re.findall(r"environment:|secrets\b", yaml.safe_dump(doc["jobs"])), [])

    def test_no_setting_or_secret_is_kept_here(self):
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual([f for f in tracked if re.match(r"(inventory|secrets|nodes|policy)/|\.sops|.*\.sops\.", f)], [])

    def test_the_play_runs_from_home_plays_layout(self):
        """home-play checks this repository out at code/, beside platform/, and runs playbooks/<playbook>.yml."""
        first = yaml.safe_load((ROOT / "playbooks/hermes.yml").read_text())[0]
        self.assertEqual(first["ansible.builtin.import_playbook"], "../../platform/playbooks/instance-check.yml")


class Browser(unittest.TestCase):
    FILES = ROLE / "files/browser"

    def test_the_pin_is_the_files_hash(self):
        """The image's tag comes from it: with an old one a changed file would never be built."""
        whole = hashlib.sha256(b"".join(hashlib.sha256(f.read_bytes()).digest() for f in sorted(self.FILES.iterdir()))).hexdigest()
        self.assertEqual(load("playbooks/group_vars/all/pins.yml")["browser_files_sha256"], whole)

    def test_a_step_with_a_network_runs_no_code_of_a_package(self):
        """A build step has Docker's default network, which no bot's rule covers."""
        steps = [x for x in (self.FILES / "Dockerfile").read_text().splitlines() if x.startswith("RUN ")]
        self.assertEqual([s for s in steps if "--network=none" not in s], ["RUN npm ci --ignore-scripts --omit=dev --no-audit --no-fund"])

    def test_every_package_has_a_hash(self):
        lock = json.loads((self.FILES / "package-lock.json").read_text())["packages"]
        self.assertEqual(lock[""]["dependencies"], json.loads((self.FILES / "package.json").read_text())["dependencies"])
        self.assertEqual([n for n, p in lock.items() if n and not p["integrity"].startswith("sha512-")], [])


class Memory(unittest.TestCase):
    def templar(self):
        host = load("examples/instance/inventory/hosts.yml")["all"]["children"]["agents"]["hosts"]["hermes"]
        return Templar(loader=DataLoader(), variables={
            **load("playbooks/group_vars/all/pins.yml"), **load("roles/agent_host/defaults/main.yml"),
            **load("roles/agent_host/vars/main.yml"), **host, "_agent_llm_ip": "100.64.0.9", "_agent_memory_ip": "100.64.0.12"})

    def test_the_plugin_calls_the_memory_guest_by_a_name_the_container_resolves(self):
        plugin = self.templar().template(trust_as_template("{{ agent_host_memory_plugin }}"))
        name = plugin["baseUrl"].split("//")[1].split(":")[0]
        # The plugin drops the key for an address in private or tailnet space (its client.py).
        with self.assertRaises(ValueError):
            ipaddress.ip_address(name)
        text = self.templar().template(trust_as_template((ROLE / "templates/compose.yaml.j2").read_text()), overrides={"trim_blocks": True})
        self.assertIn(f"{name}:100.64.0.12", yaml.safe_load(text)["services"]["hermes"]["extra_hosts"])

    def test_the_key_is_proven_before_an_old_memory_project_is_stopped(self):
        names = [t["name"] for t in load("roles/agent_host/tasks/memory.yml")]
        self.assertLess(names.index("The memory guest answers Hermes's key for its workspace"),
                        names.index("The VM's own memory project is stopped and starts no more"))


if __name__ == "__main__":
    unittest.main()
