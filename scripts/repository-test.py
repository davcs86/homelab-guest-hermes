#!/usr/bin/env python3
"""What the instance's repository relies on: this one deploys only when called, from a ref the caller admits, and holds no
setting or secret. And what Hermes's memory relies on: a memory guest reached by a name, its key proven first."""
import ipaddress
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


class DeploysOnlyWhenCalled(unittest.TestCase):
    def workflow(self, name):
        doc = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
        return doc.pop(True), doc["jobs"]          # YAML reads the key `on` as true

    def test_only_the_called_workflow_names_an_environment_or_a_secret(self):
        for f in sorted((ROOT / ".github/workflows").iterdir()):
            on, jobs = self.workflow(f.name)
            text = yaml.safe_dump(jobs)
            if "environment" in text or "secrets." in text:
                self.assertEqual((f.name, list(on)), ("deploy.yml", ["workflow_call"]))

    def test_a_ref_the_caller_does_not_admit_ends_before_the_environment(self):
        _, jobs = self.workflow("deploy.yml")
        first = jobs["inputs"]["steps"][0]
        self.assertEqual(jobs["run"]["needs"], "inputs")
        self.assertNotIn("environment", jobs["inputs"])
        self.assertNotIn("secrets.", yaml.safe_dump(jobs["inputs"]))

        def admits(ref):
            env = {"REF": ref, "ALLOWED_REFS": "refs/heads/main", "PATH": "/usr/bin:/bin"}
            return subprocess.run(["bash", "-e", "-c", first["run"]], env=env, capture_output=True).returncode == 0
        self.assertTrue(admits("refs/heads/main"))
        for ref in ("refs/heads/mainx", "refs/heads/feature/main", "refs/tags/main", "refs/pull/1/merge", ""):
            self.assertFalse(admits(ref), ref)

    def test_no_setting_or_secret_is_kept_here(self):
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual([f for f in tracked if re.match(r"(inventory|secrets|nodes|policy)/|\.sops|.*\.sops\.", f)], [])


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
