#!/usr/bin/env python3
"""A second bot's sandbox and browser on a real Docker, nftables and systemd: what its commands and pages reach, what starts without
its network rule, what its sync sees. It changes the machine it runs on (packages, units, networks): for CI's throwaway runner, as root, with SANDBOX_LIVE=1."""
import base64
import importlib.util
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = ROOT.parent / "platform"
spec = importlib.util.spec_from_file_location("second_bot", ROOT / "scripts/hermes-second-bot-test.py")
second_bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(second_bot)

BOT, TABLE = "helperbot", "agent-helperbot"
LLM, RESOLVER, LINK, SERVICE = "100.64.0.9", "100.64.0.53", "100.64.0.1", 8099
REPOS, PORT = Path("/srv/sandbox-live"), 2222
COMPOSE = Path(f"/opt/{BOT}-compose/compose.yaml")
FILES, GIT = Path(f"/opt/{BOT}-data/files"), Path(f"/opt/{BOT}-data/git")
CLEAN = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", **{f"GIT_{w}_{k}": "owner@example.com" for w in ("AUTHOR", "COMMITTER") for k in ("NAME", "EMAIL")}}

# The VM's own table as far as it lets a container out: everything that leaves by the tailnet's link or to a bridge.
HOMELAB = f"""
table inet homelab {{
  chain forward {{
    type filter hook forward priority filter; policy drop;
    ct state established,related accept
    oifname {{ "lo", "tailscale0", "docker0" }} accept
    oifname "br-*" accept
    ip daddr {{ 10.0.0.0/8, 100.64.0.0/10, 172.16.0.0/12, 192.168.0.0/16 }} drop
    tcp dport {{ 80, 443 }} accept
    drop
  }}
  chain input {{
    type filter hook input priority filter; policy accept;
    iifname "br-*" accept
  }}
}}
"""
# Runs in a namespace behind the link: the model's API, a DNS server, and another port on the DNS server's address.
BEHIND = f"""
import http.server, socket, threading
for address in (("{LLM}", 11434), ("{RESOLVER}", 8080)):
    threading.Thread(target=http.server.HTTPServer(address, http.server.SimpleHTTPRequestHandler).serve_forever, daemon=True).start()
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("{RESOLVER}", 53))
while True:
    q, who = s.recvfrom(512)
    end = q.index(b"\\0", 12) + 5
    a = q[end - 4:end - 2] == b"\\0\\1"
    s.sendto(q[:2] + b"\\x81\\x80\\0\\1" + (b"\\0\\1" if a else b"\\0\\0") + b"\\0\\0\\0\\0" + q[12:end]
             + (b"\\xc0\\x0c\\0\\1\\0\\1\\0\\0\\0\\x3c\\0\\4" + socket.inet_aton("PUBLIC" if b"\\6github" in q else "203.0.113.7") if a else b""), who)
"""
REACH = """
import json, socket, sys
def answers(host, port):
    try:
        socket.create_connection((host, port), 4).close()
        return True
    except OSError:
        return False
def resolves():
    try:
        return socket.gethostbyname("anything.example") == "203.0.113.7"
    except OSError:
        return False
print("REACH" + json.dumps({"dns": resolves(), **{name: answers(*to) for name, to in json.loads(sys.argv[1]).items()}}))
"""


def sh(*argv, ok=True, **kw):
    began = time.time()
    try:
        r = subprocess.run([str(a) for a in argv], capture_output=True, text=True, check=False, timeout=240, **kw)
    except subprocess.TimeoutExpired as e:
        raise AssertionError(f"{shlex.join(map(str, argv))[:300]}: no end in 240 s\n{e.stdout}\n{e.stderr}") from None
    finally:
        if time.time() - began > 2:
            print(f"  {time.time() - began:.0f} s: {shlex.join(map(str, argv))[:120]}", file=sys.stderr)
    if ok and r.returncode:
        raise AssertionError(f"{shlex.join(map(str, argv))[:300]}: exit {r.returncode}\n{r.stdout[-1500:]}\n{r.stderr[-3000:]}")
    return r


def wait(what, until, seconds=60):
    for _ in range(seconds * 2):
        if until():
            return
        time.sleep(0.5)
    raise AssertionError(f"not in {seconds} s: {what}")


def running():
    """`docker ps` also lists one that Docker keeps restarting."""
    return sh("docker", "inspect", "-f", "{{.State.Status}}", BOT, ok=False).stdout.strip() == "running"


def install_docker():
    """The platform's own role: the VM's Docker release and daemon.json. Its pins are for another Ubuntu."""
    pins = yaml.safe_load((PLATFORM / "playbooks/group_vars/all/versions.yml").read_text())["docker_packages"]
    pins = {k: v.replace("ubuntu.26.04~resolute", "ubuntu.24.04~noble") for k, v in pins.items()}
    play = REPOS / "docker.yml"
    play.write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local", "vars": {"docker_packages": pins}, "roles": ["docker"]}]))
    sh("apt-get", "install", "-y", "nftables")
    sh("ansible-playbook", "-i", "localhost,", play, env={**os.environ, "ANSIBLE_ROLES_PATH": str(PLATFORM / "roles")})


def repository(name, files):
    """A bare repository of the owner's, and its commit."""
    bare, work = REPOS / f"{name}.git", REPOS / "work" / name
    bare.parent.mkdir(parents=True, exist_ok=True)
    sh("git", "init", "-q", "--bare", "-b", "main", bare)
    sh("git", "clone", "-q", bare, work, env=CLEAN)
    for path, text in files.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(text)
    sh("git", "add", "-A", cwd=work, env=CLEAN)
    sh("git", "commit", "-qm", "one", cwd=work, env=CLEAN)
    sh("git", "push", "-q", "origin", "HEAD:main", cwd=work, env=CLEAN)
    return sh("git", "rev-parse", "HEAD", cwd=work).stdout.strip()


@unittest.skipUnless(os.environ.get("SANDBOX_LIVE") == "1" and os.geteuid() == 0, "changes the machine: SANDBOX_LIVE=1, as root")
class Live(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        REPOS.mkdir(parents=True, exist_ok=True)
        install_docker()
        cls.agent_image = cls.image()
        sh("docker", "pull", "-q", cls.agent_image)
        commit = repository("example/tool", {"homelab/Dockerfile": f"FROM {cls.agent_image}\nENTRYPOINT []\nRUN --network=none touch /built\n"})
        repository("example/tool-data", {"tracker.md": "row 1\n"})
        sandbox = {**second_bot.SANDBOX["agent_sandbox"], "commit": commit}
        cls.host = {**second_bot.HOST, "agent_second_bot": {
            **second_bot.MAP, **second_bot.BROWSER, "agent_sandbox": sandbox, "agent_lan_resolver": RESOLVER}}
        cls.engine = second_bot.templar(cls.host, True, _agent_llm={"stdout": LLM}, _agent_memory_ip=RESOLVER, agent_host_memory_port=8080)
        cls.write_files()
        cls.browser()
        cls.start_ssh()
        cls.behind()
        # As the role does it, before anything uses the network.
        sh("systemctl", "daemon-reload")
        sh("systemctl", "enable", "--now", f"{BOT}-net.service")

    @staticmethod
    def image():
        from ansible.template import trust_as_template
        return second_bot.templar(second_bot.HOST).template(trust_as_template("{{ agent_host_image }}"))

    @classmethod
    def write_files(cls):
        for path, text in second_bot.files(cls.host, True).items():
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text.replace("ssh://git@ssh.github.com:443", f"ssh://root@127.0.0.1:{PORT}{REPOS}"))
        for name in ("agent-network", "agent-data-sync"):
            shutil.copy(ROOT / "roles/agent_host/files" / name, "/usr/local/sbin/")
        keys = Path(f"/etc/homelab/{BOT}-keys")
        for folder, mode in ((FILES.parent, 0o700), (GIT, 0o700), (FILES, 0o755), (keys, 0o700)):
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(mode)
        for home in (f"/opt/{BOT}", f"/opt/{BOT}-user"):
            Path(home).mkdir(exist_ok=True)
            os.chown(home, 10000, 10000)
        for name in ("code", "data", "host"):
            sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", keys / name)
        (keys / "known_hosts").write_text(f"[127.0.0.1]:{PORT} {(keys / 'host.pub').read_text()}")
        cls.keys = keys
        # Its own command would look for Discord; what starts it, and with which policy, stays the role's.
        compose = yaml.safe_load(COMPOSE.read_text())
        cls.wanted = json.loads(json.dumps(compose))
        compose["services"][BOT] |= {"entrypoint": ["sleep", "infinity"], "command": []}
        COMPOSE.write_text(yaml.safe_dump(compose))

    @classmethod
    def browser(cls):
        """Its image, and the plugin where Hermes looks for it."""
        # Ubuntu's own rule against user namespaces, which Debian does not have.
        sh("sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0")
        folder = Path(f"/etc/homelab/{BOT}-browser")
        shutil.copytree(ROOT / "roles/agent_host/files/browser", folder)
        sh("docker", "build", "--quiet", "--tag", cls.value("agent_host_browser_image"), folder)
        home = Path(f"/opt/{BOT}")
        shutil.copytree(ROOT / "roles/agent_host/files/bot-limits", home / "plugins/bot-limits")
        (home / "config.yaml").write_text("plugins:\n  enabled:\n    - bot-limits\n")
        sh("chown", "-R", "10000:10000", home)

    @classmethod
    def value(cls, name):
        from ansible.template import trust_as_template
        return cls.engine.template(trust_as_template("{{ %s }}" % name))

    def verify(self, name):
        """A step of the role's own verify.yml, as the deploy runs it."""
        spec = second_bot.task(name, "verify")["ansible.builtin.command"]
        return sh(*self.engine.template(spec["argv"]), input=spec["stdin"])

    @classmethod
    def start_ssh(cls):
        cls.allow("git-shell -c \"$SSH_ORIGINAL_COMMAND\"")
        Path("/run/sshd").mkdir(exist_ok=True)
        config = REPOS / "sshd"
        config.write_text(f"Port {PORT}\nListenAddress 127.0.0.1\nHostKey {cls.keys}/host\nAuthorizedKeysFile {REPOS}/authorized\n"
                          "StrictModes no\nPermitRootLogin prohibit-password\nUsePAM yes\nPidFile none\n")
        cls.ssh = subprocess.Popen(["/usr/sbin/sshd", "-D", "-f", str(config)])
        cls.addClassCleanup(cls.ssh.kill)

    @classmethod
    def allow(cls, data):
        """GitHub's two deploy keys: the code's may read one repository, the data's does what `data` says."""
        lines = [("code", f"git-upload-pack {REPOS}/example/tool.git"), ("data", data)]
        escaped = [(k, c.replace('"', '\\"')) for k, c in lines]
        (REPOS / "authorized").write_text("".join(f'restrict,command="{c}" {(cls.keys / (k + ".pub")).read_text()}' for k, c in escaped))

    @classmethod
    def behind(cls):
        """A link with the tailnet's name, the model's guest and the resolver behind it, the VM's table, and a service of the VM's own."""
        for command in ("ip netns add behind", "ip link add tailscale0 type veth peer name peer0 netns behind", f"ip addr add {LINK}/24 dev tailscale0",
                        "ip link set tailscale0 up", f"ip -n behind addr add {LLM}/24 dev peer0", f"ip -n behind addr add {RESOLVER}/24 dev peer0",
                        "ip -n behind link set peer0 up", "ip -n behind link set lo up", f"ip -n behind route add default via {LINK}"):
            sh(*command.split())
        for argv in (["ip", "netns", "exec", "behind", "python3", "-c", BEHIND.replace("PUBLIC", socket.gethostbyname("github.com"))], ["python3", "-m", "http.server", str(SERVICE)]):
            cls.addClassCleanup(subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/var/empty" if Path("/var/empty").is_dir() else "/").kill)
        sh("nft", "-f", "-", input=HOMELAB)
        wait("the model's guest answers the VM", lambda: sh("curl", "-sfm2", f"http://{LLM}:11434/", ok=False).returncode == 0)

    @staticmethod
    def networks():
        """As the bot's unit makes them, before the bot's first start."""
        lines = Path(f"/etc/systemd/system/{BOT}.service").read_text().splitlines()
        made = [line.removeprefix("ExecStartPre=") for line in lines if "/agent-network " in line]
        assert len(made) == 3, made
        for command in made:
            sh(*shlex.split(command))

    def hermes(self, code, *argv, user="0"):
        """Python in the bot's own container: its settings, networks and mounts, as the role wrote them."""
        r = sh("docker", "compose", "-f", COMPOSE, "run", "--rm", "-T", "-u", user, "-e", f"HOME=/opt/{BOT}", "-w", "/opt/hermes",
               "--entrypoint", "/opt/hermes/.venv/bin/python", BOT, "-", *argv, input=code)
        return r.stdout

    def in_sandbox(self, command, then="pass"):
        """What the command prints, in a sandbox Hermes itself starts from the settings."""
        out = self.hermes(f"""
import json, subprocess, sys
from tools.terminal_tool import terminal_tool
answer = json.loads(terminal_tool({command!r}, force=True, timeout=120))
docker = lambda *a: subprocess.run(["docker", *a], capture_output=True, text=True, check=True).stdout.strip()
sandbox = docker("ps", "-q", "--filter", "label={second_bot.LABEL}")
assert len(sandbox.split()) == 1, "one sandbox with the label the unit removes: " + sandbox
{then}
print("ANSWER" + json.dumps(answer))
""")
        return json.loads(out.split("ANSWER")[-1]), out

    def test_1_the_image_is_built_from_the_commit_with_the_key(self):
        block = next(t for t in second_bot.tasks("sandbox") if "block" in t)
        build = block["block"][0]
        engine = second_bot.templar(self.host, True)
        env = {k: engine.template(v) for k, v in build["environment"].items()}
        env["REMOTE"] = env["REMOTE"].replace("ssh://git@ssh.github.com:443", f"ssh://root@127.0.0.1:{PORT}{REPOS}")
        spec = build["ansible.builtin.shell"]
        sh(spec["executable"], "-c", spec["cmd"], env={**os.environ, **env})
        self.assertEqual(sh("docker", "run", "--rm", env["IMAGE"], "ls", "/built").stdout.strip(), "/built")
        self.assertEqual(list(Path("/var/tmp").glob("sandbox-image.*")), [])

    def test_2_the_sync_unit_brings_the_data_and_sees_nothing_else(self):
        self.allow("false")
        self.assertNotEqual(sh("systemctl", "start", f"{BOT}.service", ok=False).returncode, 0, "a bot without its data")
        self.assertFalse(running())
        self.allow('git-shell -c "$SSH_ORIGINAL_COMMAND"')
        sh("systemctl", "start", f"{BOT}-data.service")
        self.assertEqual((FILES / "tracker.md").read_text(), "row 1\n")
        self.assertTrue((GIT / "synced").exists())
        drop = Path(f"/etc/systemd/system/{BOT}-data.service.d/look.conf")
        drop.parent.mkdir()
        look = ("import os, sys; seen = sorted(os.listdir('/')) + sorted(os.listdir('/etc/homelab/%s-keys')) + sorted(os.listdir('/opt'));"
                "caps = [l.split()[1] for l in open('/proc/self/status') if l.startswith('CapEff')] if os.path.exists('/proc/self/status') else [];"
                "print('SEEN', ' '.join(seen), 'shadow' if os.path.exists('/etc/shadow') else '', *caps)" % BOT)
        drop.write_text(f"[Service]\nExecStart=\nExecStart=/usr/bin/python3 -c \"{look}\"\n")
        try:
            sh("systemctl", "daemon-reload")
            sh("systemctl", "start", f"{BOT}-data.service")
            seen = sh("journalctl", "-u", f"{BOT}-data.service", "-o", "cat", "--no-pager").stdout.split("SEEN ")[-1].splitlines()[0].split()
            print("the sync's unit sees:", *seen, file=sys.stderr)
            for hidden in ("root", "home", "srv", "boot", "shadow", "code", "host", BOT, f"{BOT}-compose"):
                self.assertNotIn(hidden, seen)
            self.assertIn("data", seen)
        finally:
            shutil.rmtree(drop.parent)
            sh("systemctl", "daemon-reload")

    def test_3_what_a_command_reaches(self):
        self.networks()
        gateway = json.loads(sh("docker", "network", "inspect", f"{BOT}-sandbox").stdout)[0]["IPAM"]["Config"][0]["Gateway"]
        sh("docker", "run", "-d", "--rm", "--name", "neighbour", "--network", f"{BOT}-sandbox", "--entrypoint", "python3", self.agent_image,
           "-m", "http.server", "8000")
        self.addCleanup(sh, "docker", "rm", "-f", "neighbour", ok=False)
        neighbour = json.loads(sh("docker", "inspect", "neighbour").stdout)[0]["NetworkSettings"]["Networks"][f"{BOT}-sandbox"]["IPAddress"]
        wait("the neighbour answers", lambda: sh("curl", "-sfm2", f"http://{neighbour}:8000/", ok=False).returncode == 0)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 53))
            own = s.getsockname()[0]
        targets = {"public": (socket.gethostbyname("github.com"), 443), "llm": (LLM, 11434), "resolver's other port": (RESOLVER, 8080),
                   "neighbour": (neighbour, 8000), **{f"vm at {a}": (a, SERVICE) for a in (gateway, "172.17.0.1", own, LINK)}}
        script = base64.b64encode(REACH.encode()).decode()
        command = f"echo {script} | base64 -d > /tmp/reach.py; python3 /tmp/reach.py {shlex.quote(json.dumps(targets))}"

        def reach():
            answer, out = self.in_sandbox(command)
            self.assertIn("REACH", answer["output"], out)
            seen = json.loads(answer["output"].split("REACH")[1].splitlines()[0])
            print("a command reaches:", seen, file=sys.stderr)
            return seen
        everything = {"dns": True, **dict.fromkeys(targets, True)}
        sh("nft", "delete", "table", "inet", TABLE)
        self.assertEqual(reach(), everything, "without the rule: otherwise the next look proves nothing")
        sh("systemctl", "reload", f"{BOT}-net.service")
        self.assertEqual(reach(), {k: k in ("dns", "public") for k in everything})

    def test_4_limits_mounts_and_a_file_for_the_chat(self):
        self.networks()
        answer, out = self.in_sandbox("umask; echo cv > /work/cv.pdf; cat /sys/fs/cgroup/memory.max; ls /work", then="""
info = json.loads(docker("inspect", sandbox))[0]
answer["host"] = {k: info["HostConfig"][k] for k in ("Memory", "CgroupParent", "NetworkMode", "Dns", "Privileged", "CapDrop")}
answer["mounts"] = sorted(m["Source"] + ":" + m["Destination"] + ("" if m["RW"] else ":ro") for m in info["Mounts"])
answer["env"] = [e.split("=")[0] for e in info["Config"]["Env"]]
""")
        print("the sandbox's mounts:", answer["mounts"], file=sys.stderr)
        self.assertEqual(answer["host"], {"Memory": 2048 * 2**20, "CgroupParent": f"{BOT}-sandboxes.slice", "NetworkMode": f"{BOT}-sandbox",
                                          "Dns": [RESOLVER], "Privileged": False, "CapDrop": ["ALL"]})
        self.assertIn(str(2048 * 2**20), answer["output"], out)
        self.assertIn(f"{FILES}:/work", answer["mounts"])
        self.assertEqual([m for m in answer["mounts"] if "docker.sock" in m or "/etc/" in m or str(GIT) in m], [])
        self.assertEqual([e for e in answer["env"] if "TOKEN" in e or "KEY" in e], [])
        self.assertEqual(sh("systemctl", "show", "-P", "MemoryMax", f"{BOT}-sandboxes.slice").stdout.strip(), str(2048 * 2**20))
        # Hermes's own user, in its own container, finds the file under the path the command gave it.
        sent = self.hermes("from gateway.platforms.base import validate_media_delivery_path as v\np = v('/work/cv.pdf')\nprint('SENT', p, open(p).read())\n",
                           user="10000")
        self.assertIn(f"SENT {FILES}/cv.pdf cv", sent)
        # What a command wrote reaches the repository, as the unit runs it: also what only another user may read.
        theirs = FILES / "theirs"
        theirs.mkdir()
        (theirs / "a.md").write_text("a\n")
        (theirs / "a.md").chmod(0)
        os.chown(theirs, 1000, 1000)
        theirs.chmod(0o700)
        sh("systemctl", "start", f"{BOT}-data.service")
        self.assertEqual(sh("git", "-C", REPOS / "example/tool-data.git", "show", "main:cv.pdf").stdout, "cv\n")
        self.assertEqual(sh("git", "-C", REPOS / "example/tool-data.git", "show", "main:theirs/a.md").stdout, "a\n")

    def test_5_a_key_that_may_only_read_fails_the_sync(self):
        self.allow('case $SSH_ORIGINAL_COMMAND in git-upload-pack*) git-shell -c "$SSH_ORIGINAL_COMMAND" ;; *) echo read only >&2; exit 1 ;; esac')
        self.addCleanup(self.allow, "git-shell -c \"$SSH_ORIGINAL_COMMAND\"")
        self.assertNotEqual(sh("systemctl", "start", f"{BOT}-data.service", ok=False).returncode, 0)

    def test_5_connection_that_dies_ends_the_sync(self):
        """The other end stops answering, as when the VM's networks change under a connection."""
        self.allow("kill -STOP $PPID; sleep 90; kill -KILL $PPID")
        self.addCleanup(self.allow, "git-shell -c \"$SSH_ORIGINAL_COMMAND\"")
        begun = time.monotonic()
        self.assertNotEqual(sh("systemctl", "start", f"{BOT}-data.service", ok=False).returncode, 0)
        self.assertLess(time.monotonic() - begun, 60)
        self.assertEqual(sh("systemctl", "show", "-p", "Result", "--value", f"{BOT}-data.service").stdout.strip(), "exit-code", "SSH ended it, not systemd")

    def test_6_no_rule_no_bot(self):
        rule = Path(f"/etc/homelab/{BOT}-net.nft")
        good = rule.read_text()
        self.addCleanup(rule.write_text, good)
        sh("systemctl", "start", f"{BOT}.service")
        self.assertTrue(running())
        sh("systemctl", "stop", f"{BOT}.service")
        sh("systemctl", "stop", f"{BOT}-net.service")
        rule.write_text("no such command\n")
        self.assertNotEqual(sh("systemctl", "start", f"{BOT}.service", ok=False).returncode, 0)
        self.assertFalse(running())
        rule.write_text(good)
        sh("systemctl", "reset-failed")
        sh("systemctl", "start", f"{BOT}.service")
        self.assertTrue(running())

    def test_7_what_the_browser_reaches(self):
        self.assertTrue(running())
        browser = f"{BOT}-browser"
        self.assertEqual(sh("ip", "-4", "-o", "addr", "show", "dev", "br-843bd265b").stdout, "", "the VM has an address on the closed network")
        web = json.loads(sh("docker", "network", "inspect", f"{BOT}-web").stdout)[0]["IPAM"]["Config"][0]["Gateway"]
        targets = {"public": ("github.com", 443), "llm": (LLM, 11434), "resolver's other port": (RESOLVER, 8080),
                   **{f"vm at {a}": (a, SERVICE) for a in (web, "172.17.0.1", LINK)}}
        script = """
const net = require("net"), dns = require("dns").promises, to = JSON.parse(process.argv[1]), out = {};
const answers = (host, port) => new Promise(done => { const s = net.connect({host, port, timeout: 4000});
  const end = ok => { s.destroy(); done(ok); };
  s.on("connect", () => end(true)).on("timeout", () => end(false)).on("error", () => end(false)); });
(async () => {
  out.dns = await dns.lookup("anything.example").then(a => a.address === "203.0.113.7", () => false);
  for (const [name, [host, port]] of Object.entries(to)) out[name] = await answers(host, port);
  console.log("REACH" + JSON.stringify(out));
})();"""
        # The test's resolver knows one address only: the public page goes by its own.
        targets["public"] = (socket.gethostbyname("github.com"), 443)

        def reach():
            return json.loads(sh("docker", "exec", browser, "node", "-e", script, json.dumps(targets)).stdout.split("REACH")[1])
        everything = {"dns": True, **dict.fromkeys(targets, True)}
        sh("nft", "delete", "table", "inet", TABLE)
        self.assertEqual(reach(), everything, "without the rule: otherwise the next look proves nothing")
        sh("systemctl", "reload", f"{BOT}-net.service")
        self.assertEqual(reach(), {k: k in ("dns", "public") for k in everything})

    def test_8_the_browser_opens_a_page_for_hermes_and_keeps_its_own_sandbox(self):
        self.verify("Hermes reaches the browser, and has the tools the role lists and no other")
        # A page inside the browser's reach: a neighbour of the test's own on its open network, with the rule out of the way.
        sh("docker", "run", "-d", "--rm", "--name", "page", "--network", f"{BOT}-web", "--entrypoint", "sh", self.agent_image, "-c",
           "mkdir /p && cd /p && echo '<title>T</title><h1>A real page</h1><p id=x></p><script>x.textContent=6*7</script>' > index.html"
           " && exec python3 -m http.server 80")
        self.addCleanup(sh, "docker", "rm", "-f", "page", ok=False)
        page = json.loads(sh("docker", "inspect", "page").stdout)[0]["NetworkSettings"]["Networks"][f"{BOT}-web"]["IPAddress"]
        sh("nft", "delete", "table", "inet", TABLE)
        self.addCleanup(sh, "systemctl", "reload", f"{BOT}-net.service")
        out = sh("docker", "exec", "-i", "-u", "10000", "-e", f"HOME=/opt/{BOT}", "-w", "/opt/hermes", BOT, "/opt/hermes/.venv/bin/python", "-", page,
                 input="""
import sys
from tools.mcp.discovery import discover_mcp_tools
from tools.registry import registry
discover_mcp_tools()
print("OPENED", registry.dispatch("mcp__web_pages__browser_navigate", {"url": f"http://{sys.argv[1]}/"}))
print("SEEN", registry.dispatch("mcp__web_pages__browser_snapshot", {}))
""").stdout
        self.assertIn("A real page", out)
        self.assertIn("42", out.split("SEEN")[1])
        # What each process may do, and in how many user namespaces they are: a page's process has none of the container's rights.
        look = """
const fs = require("fs");
for (const p of fs.readdirSync("/proc").filter(n => +n)) try {
  const kind = (fs.readFileSync(`/proc/${p}/cmdline`, "latin1").match(/--type=[a-z-]+/) || ["server or browser"])[0];
  const status = fs.readFileSync(`/proc/${p}/status`, "latin1").match(/^(CapEff|NoNewPrivs|Seccomp):.*/gm).join(" ").replace(/\\s+/g, " ");
  let user = "?"; try { user = fs.readlinkSync(`/proc/${p}/ns/user`); } catch {}
  console.log(kind, status, user);
} catch {}"""
        looks = [line.rsplit(" ", 1) for line in sh("docker", "exec", f"{BOT}-browser", "node", "-e", look).stdout.splitlines()]
        container = next(user for what, user in looks if what.startswith("server"))
        for what, user in looks:
            self.assertIn("NoNewPrivs: 1", what)
            if user == container:
                self.assertIn("CapEff: 0000000000000000", what)
            self.assertFalse(what.startswith("--type=renderer") and user == container, "a page's process in the container's namespace")
        processes = sh("docker", "top", f"{BOT}-browser", "-eo", "pid,args").stdout
        self.assertIn("--type=renderer", processes)
        self.assertNotIn("no-sandbox", processes)

    def test_9_the_deploys_own_checks(self):
        self.verify("The bot answers no direct message, and its browser opens web pages only")
        self.verify("The network of the bot's commands reaches the internet and neither the model nor the memory")

    def crash(self):
        """As if the VM lost its power: no process of Docker's or the bot's is left, /run is empty, and the disk still says `running`."""
        pid = int(sh("docker", "inspect", "-f", "{{.State.Pid}}", BOT).stdout)
        self.assertGreater(pid, 1, "0 would be this test's own group, and with it CI's runner")
        for unit in ("docker", "containerd"):
            drop = Path(f"/run/systemd/system/{unit}.service.d/crash.conf")
            drop.parent.mkdir(parents=True, exist_ok=True)
            drop.write_text("[Service]\nRestart=no\n")
        sh("systemctl", "daemon-reload")
        sh("systemctl", "kill", "-s", "KILL", "docker.service", "containerd.service")
        os.kill(pid, signal.SIGKILL)
        time.sleep(2)
        for point in reversed([line.split()[1] for line in Path("/proc/mounts").read_text().splitlines()]):
            if point.startswith(("/run/docker/", "/run/containerd/", "/var/lib/docker/", "/var/lib/containerd/")):
                sh("umount", "-l", point)
        for state in ("/run/docker", "/run/containerd"):
            shutil.rmtree(state, ignore_errors=True)
        sh("systemctl", "reset-failed")
        sh("systemctl", "start", "docker.service")
        wait("Docker answers", lambda: sh("docker", "info", ok=False).returncode == 0)
        time.sleep(10)
        print("after the crash:", sh("docker", "inspect", "-f", "{{json .State}}", BOT).stdout, file=sys.stderr)

    def test_a_crash_and_docker_does_not_start_it_by_itself(self):
        role = COMPOSE.read_text()
        self.assertEqual(self.wanted["services"][BOT]["restart"], "no")
        for policy, comes_back in (("on-failure", True), ("no", False)):
            with self.subTest(policy):
                COMPOSE.write_text(role.replace("restart: 'no'", f"restart: '{policy}'"))
                sh("docker", "compose", "-f", COMPOSE, "up", "-d", "--force-recreate")
                self.assertTrue(running())
                self.crash()
                self.assertEqual(running(), comes_back)
        COMPOSE.write_text(role)


if __name__ == "__main__":
    unittest.main(verbosity=2)
