#!/usr/bin/env python3
"""What an instance adds to a bot: the skills of its sandbox's image, its SOUL.md, its limits on one read, its scheduled jobs."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("second_bot", ROOT / "scripts/hermes-second-bot-test.py")
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)
SKILLS = {"agent_sandbox": {**bot.SANDBOX["agent_sandbox"], "skills": "/opt/tool/skills"}}


def engine(change, **found):
    return bot.templar({**bot.HOST, "agent_second_bot": {**bot.MAP, **bot.SANDBOX, **change}}, True, **found)


class Skills(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="skills-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.image, self.home = self.tmp / "image/opt/tool/skills", self.tmp / "home"
        self.held = self.home / "skills/tool"
        for path in (self.home, self.tmp / "bin", self.image / "one"):
            path.mkdir(parents=True)
        (self.image / "one/SKILL.md").write_text("one")
        docker = self.tmp / "bin/docker"
        docker.write_text(f'''#!/bin/sh
echo "$*" >> {self.tmp}/docker.log
case $1 in create) echo box;; cp) cp -R "{self.tmp}/image${{3#box:}}" "$4";; esac
''')
        docker.chmod(0o755)

    def run_it(self):
        return subprocess.run([ROOT / "roles/agent_host/files/agent-image-skills", "image:1", "/opt/tool/skills", self.held],
                              env={"PATH": f"{self.tmp}/bin:{os.environ['PATH']}"}, capture_output=True, text=True, check=False)

    def files(self):
        return {str(p.relative_to(self.held)): p.read_text() for p in self.held.rglob("*") if p.is_file()}

    def test_the_home_holds_what_the_image_holds(self):
        self.assertEqual((self.run_it().stdout, self.files()), ("changed\n", {"one/SKILL.md": "one"}))
        self.assertEqual(self.run_it().stdout, "")
        (self.image / "two").mkdir()
        (self.image / "two/SKILL.md").write_text("two")
        (self.image / "one/SKILL.md").unlink()
        (self.image / "one").rmdir()
        (self.held / "planted").write_text("x")
        self.assertEqual((self.run_it().stdout, self.files()), ("changed\n", {"two/SKILL.md": "two"}))
        self.assertEqual([p.name for p in self.home.iterdir()], ["skills"])
        self.assertEqual((self.tmp / "docker.log").read_text().count("rm box"), 3)

    def test_an_image_without_skills_or_with_a_link_changes_nothing(self):
        self.run_it()
        (self.image / "one/link").symlink_to("/etc/passwd")
        self.assertIn("holds a link", self.run_it().stderr)
        (self.image / "one/link").unlink()
        (self.image / "one/SKILL.md").unlink()
        self.assertIn("holds no skill", self.run_it().stderr)
        self.assertEqual(self.files(), {"one/SKILL.md": "one"})

    def test_only_the_images_folder_is_let_through(self):
        check = bot.task("Every skill is Hermes's own essential one, one of the sandbox's image or one the inventory lists")
        there = {"files": [{"path": f"/opt/helperbot/skills/{p}/SKILL.md"} for p in ("tool/one", "toolbox/two", "x/hermes-agent", "x/tool")]}
        for change, extra in ((SKILLS, {"two", "tool"}), ({}, {"one", "two", "tool"})):
            self.assertEqual(set(engine(change, _agent_skills=there).template(check["vars"]["_extra"])), extra)

    def test_a_bot_whose_image_brings_none_runs_none_of_it(self):
        take = bot.task("The skills the image brings", "sandbox")
        for change, folder in ((SKILLS, "/opt/helperbot/skills/tool"), ({}, "")):
            e = engine(change, ansible_check_mode=False)
            self.assertEqual(e.template(take["ansible.builtin.command"]["argv"][3]), folder)
            self.assertEqual(bot.held(take["when"], e), [bool(folder)])


class Soul(unittest.TestCase):
    def test_one_of_the_two_tasks_writes_it(self):
        own, theirs = (bot.task(n, "soul") for n in ("Hermes has the instance's SOUL.md, with the same words on its memory if it has one",
                                                     "Hermes is told its memory is automatic, or no longer"))
        for soul, runs in (("", theirs), ("You are Sam's helper.\n", own)):
            e = engine({"agent_soul": soul})
            self.assertEqual([bot.held(t["when"], e) for t in (own, theirs)], [[runs is own], [runs is theirs]])
        text = e.template(own["ansible.builtin.copy"]["content"])
        self.assertTrue(text.startswith("You are Sam's helper.\n\n<!-- BEGIN homelab: memory -->\n## Memory\n"), text[:200])
        self.assertTrue(text.endswith("facts about a person.\n<!-- END homelab: memory -->\n"), text[-200:])
        e = engine({"agent_soul": soul, "agent_memory": "none"})
        self.assertEqual(e.template(own["ansible.builtin.copy"]["content"]), "You are Sam's helper.\n")

    def test_the_words_on_a_memory_go_with_it(self):
        words = bot.task("Hermes is told its memory is automatic, or no longer", "soul")
        for memory, state in (("honcho", "present"), ("none", "absent")):
            e = engine({"agent_memory": memory})
            self.assertEqual((bot.held(words["when"], e), e.template(words["ansible.builtin.blockinfile"]["state"])), ([True], state))


CRON = '''
import json, pathlib
STORE = pathlib.Path(__file__).with_name("jobs.json")
def list_jobs(include_disabled=False): return json.loads(STORE.read_text()) if STORE.exists() else []
def save(jobs): STORE.write_text(json.dumps(jobs))
def parse_schedule(text):
    if len(text.split()) != 5: raise ValueError("Invalid schedule")
    return {"kind": "cron", "expr": text}
def create_job(schedule, **job):
    jobs = list_jobs()
    save([*jobs, {"id": f"id{len(jobs)}-{job['name']}", "schedule": parse_schedule(schedule), **{k: v for k, v in job.items() if v is not None}}])
def update_job(ref, new):
    new = {**new, **({"schedule": parse_schedule(new["schedule"])} if "schedule" in new else {})}
    save([{**j, **new} if j["id"] == ref else j for j in list_jobs()])
def remove_job(ref):
    save([j for j in list_jobs() if j["id"] != ref])
    return True
'''
SCAN = {"name": "scan", "schedule": "0 5 * * *", "prompt": "Scan.", "skills": ["scan"], "timezone": "Etc/UTC"}
DIGEST = {"name": "digest", "schedule": "0 7 * * *", "prompt": "Sum up.", "deliver": "discord"}


class Jobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="jobs-")
        self.addCleanup(tmp.cleanup)
        self.cron = Path(tmp.name) / "cron"
        self.cron.mkdir()
        (self.cron / "jobs.py").write_text(CRON)

    def run_it(self, *jobs):
        return subprocess.run([sys.executable, "-", json.dumps(jobs)], cwd=self.cron.parent, capture_output=True, text=True, check=False,
                              input=(ROOT / "roles/agent_host/files/agent-jobs.py").read_text())

    def held(self):
        return {j["name"]: (j["id"], j["schedule"]["expr"], j["prompt"]) for j in json.loads((self.cron / "jobs.json").read_text())}

    def test_the_bot_has_the_inventorys_jobs(self):
        self.assertEqual(self.run_it(SCAN, DIGEST).stdout, "changed\n")
        first = self.held()
        self.assertEqual(first, {"scan": ("id0-scan", "0 5 * * *", "Scan."), "digest": ("id1-digest", "0 7 * * *", "Sum up.")})
        self.assertEqual((self.run_it(SCAN, DIGEST).stdout, self.held()), ("", first))
        self.assertEqual(self.run_it({**SCAN, "schedule": "0 6 * * *", "prompt": "Scan now."}, DIGEST).stdout, "changed\n")
        self.assertEqual(self.held(), {**first, "scan": ("id0-scan", "0 6 * * *", "Scan now.")})
        self.assertEqual((self.run_it(DIGEST).stdout, self.held()), ("changed\n", {"digest": first["digest"]}))
        self.assertEqual((self.run_it().stdout, self.held()), ("changed\n", {}))

    def test_a_list_with_a_mistake_changes_nothing(self):
        self.run_it(SCAN)
        for wrong in ([DIGEST, DIGEST], [{**DIGEST, "model": "example/cloud-model"}], [{**DIGEST, "prompt": ""}], [{**DIGEST, "schedule": "0 7 * *"}]):
            self.assertNotEqual(self.run_it(*wrong).returncode, 0)
            self.assertEqual(list(self.held()), ["scan"])

    def test_without_the_key_a_deploy_leaves_the_jobs(self):
        run = bot.task("The bot's scheduled jobs", "main")
        for change, runs in (({}, False), ({"agent_jobs": []}, True), ({"agent_jobs": [SCAN]}, True)):
            self.assertIs(engine(change).evaluate_conditional(run["when"]), runs)


class ReadLimits(unittest.TestCase):
    def test_one_read_is_cut_where_the_inventory_says(self):
        for change, limits in (({}, (100000, 50000)), ({"agent_read_max_chars": {"file": 40000}}, (40000, 50000)),
                               ({"agent_read_max_chars": {"file": 40000, "command": 30000}}, (40000, 30000))):
            host = {**bot.HOST, "agent_second_bot": {**bot.MAP, **change}}
            settings = bot.yaml.safe_load(bot.files(host, True)["/etc/helperbot-managed/config.yaml"])
            self.assertEqual((settings["file_read_max_chars"], settings["tool_output"]["max_bytes"]), limits)


if __name__ == "__main__":
    unittest.main()
