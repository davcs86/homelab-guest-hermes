# Hermes: how it is set up and run

Paths under `/etc` and `/opt` are on the VM. Guests: `llm` serves the model, `honcho` holds the memory.

## The agent VM

Hermes's settings are written to its *managed scope* (`/etc/hermes/config.yaml` in the container, read-only, from
`/etc/hermes-managed/` on the VM): each key there wins over Hermes's own `config.yaml`, its environment and `hermes config set`, so the
agent cannot change them. What the role fixes:

| Setting | Value | Why |
|---|---|---|
| model, every auxiliary task, cron | the local model on the LLM guest, no fallback provider | nothing leaves for a cloud model unless a person switches a chat session with `/model`; with `agent_local_model_only`, not even then |
| terminal | Docker backend, the pinned sandbox image, no network, nothing mounted or persisted | commands the agent runs see no secret, no LAN and no internet |
| approvals | manual; denied when nobody is there (cron, unattended) | a person approves each command in Discord; with `agent_discord_admins`, only one of them |
| skills | `write_approval: true`, no bundled skills | every skill the agent writes waits for `/skills approve`; the role fails on a skill the inventory does not list |
| toolsets off | `browser`, `cronjob`, `vision` | the agent does not schedule itself or drive a browser |
| Discord | `allow_from` the listed user IDs, mention required, strangers ignored | only the accounts the inventory lists are answered |
| API server, web app | off; no published port | nothing listens |
| MCP servers | each with OAuth and a fixed tool list (`tools.include`) | a server that grows a tool does not hand it to the agent |

Settings are in the instance's `inventory/hosts.yml` (group `agents`), secrets in its
`secrets/nodes/<site>/guests/<host>.sops.yaml` (the owner edits it with `sops`):
`hermes_discord_bot_token`, `hermes_openrouter_api_key` (used only by a session a person switches with `/model`; not needed
with `agent_local_model_only`) and `hermes_honcho_api_key`.

Who may use it, where, and with what (all optional):

| Inventory setting | Effect |
|---|---|
| `agent_discord_free_response_channels: ["*"]` | It answers every message of the mapped people in every channel it can see, without a mention: the deploy fails unless everybody in `agent_discord_allowed_users` is in `agent_memory_people`. A thread counts as its channel; `agent_discord_thread_require_mention: true` still asks for a mention there |
| `agent_discord_ignored_channels` | Channels it never answers in, mentioned or not: another bot's |
| `agent_discord_admins` | User IDs, among the allowed ones, that may run every slash command and approve commands. The others get `/new`, `/stop`, `/help` and `/whoami`. Unset, everybody it answers may do everything |
| `agent_local_model_only: true` | The plugin `files/local-model-only` ends a turn on any other model before a request is sent, and the container gets no OpenRouter key. Hermes's free Nous identity stays on: connected apps (a calendar) use it, and its models are refused like any other |
| `agent_super_agent: true` | The plugin `hermes-super-agent`, at `pins.yml`'s commit, governs the Discord chats |

**Super-agent** hands long work to background subagents and keeps a ledger of it in
`/opt/data/plugin-data/super-agent/ledger.db`: goals, summaries and file names, for 7 days, so the VM's backups hold them too. It
gives each subagent the family memory and the person's last messages. It has no network access of its own and no tool. With one
model slot a subagent and a chat still wait for each other. Its status:
`docker exec -u <uid> hermes hermes super-agent status`. Read a new version's code and its licence before moving the pin: versions
after `v0.2.6` are not under the MIT licence.

`agent_container_memory_mib` (optional) sets the memory limit of a tool server's container, `tool-<name>` for each of
`agent_tool_servers`, in whole MiB. A container it does not name keeps the role's limit (256). Another name (`hermes` too) or a
value that is no whole number fails the deploy before it changes the role's files. A changed limit restarts the project.

```yaml
      agent_container_memory_mib: {tool-weather: 128}
```

### A second bot on the same VM

`agent_second_bot` in the inventory gives the VM a second Hermes, with its own container, home, settings, Discord application and Honcho
workspace. The play runs the role a second time for it. The map holds a `name` (lower-case letters and digits, 20 at most, ending in
`bot`) and settings under the names above. One it leaves out has the role's default, never the first bot's value.

```yaml
      contained_guest_probe_fragments: [hermes, helperbot]
      agent_second_bot:
        name: helperbot
        agent_model: "example-model:9b"
        agent_discord_allowed_users: ["100000000000000001"]
        agent_discord_home_channel: "100000000000000004"
        agent_memory_people:
          - {name: alex, discord: "100000000000000001"}
```

- Both use `agent_llm_host` and `agent_memory_host`. Memory is always Honcho, in the workspace `helperbot`; tool servers are the first bot's only.
- **Before the first deploy:** the probe of a `homelab-proxmox` release that checks each bot by itself; the workspace on the memory guest and
  its key (`homelab-proxmox` `docs/runbooks/memory-host.md`); in the guest's secrets `helperbot_discord_bot_token`,
  `helperbot_honcho_api_key` and, without `agent_local_model_only`, `helperbot_openrouter_api_key`. The Discord token must not be the first bot's.
- **On the VM** its name stands where this page says `hermes`: `helperbot.service`, `/etc/helperbot-managed`, `/opt/helperbot-compose`,
  `/var/lib/homelab/helperbot-config`. Its home is `/opt/helperbot` (here `/opt/data`), and `/opt/helperbot-user` is only the image's `HOME`.
- **A check before it exists** compares its files and unit and ends there.
- **The first deploy stops at "Whether Hermes's own settings file lists enabled plugins":** Honcho's install broke the bot's settings file, and
  the next deploy skips that install. Delete `/opt/helperbot/plugins/honcho` and deploy again.
- **Its own settings must not set `skills.external_dirs` or `skills.trusted_project_dirs`:** the VM's Docker daemon would look for a folder
  under `/opt/data` in the first bot's home. The deploy fails when one is set.
- **Removing it,** in this order: `systemctl disable --now helperbot`; take the map and its name in `contained_guest_probe_fragments` out of the
  inventory and deploy; then delete its unit, `/etc/homelab/probe.d/helperbot.json`, the folders above and its secrets.

### Signing an MCP server in (once per server, by a person)

The first run leaves the probe at `mcp-auth-<name>` until someone signs in as the account the agent should act as. The redirect goes
to the VM's loopback, so forward it over SSH from your own machine:

```sh
ssh -L 8765:127.0.0.1:8765 ops_admin@hermes.ts.example.com
sudo docker exec -it hermes hermes mcp login staging     # open the URL it prints in your browser, sign in
sudo docker exec hermes hermes mcp test staging; echo $?  # 0
```

The identity provider's client for it is a public `mcp` client whose `redirect_uris` is exactly `http://127.0.0.1:<redirect_port>/callback`.
The token is kept in Hermes's home on the VM (`/opt/data/mcp-tokens/`, in the daily backup) and refreshed by Hermes.

## Memory (Honcho)

`agent_memory: honcho` in the inventory gives Hermes a memory in Honcho, which runs on a memory guest
(`homelab-proxmox` `docs/runbooks/memory-host.md`): `agent_memory_host` names that guest and `agent_memory_workspace` (`household` without it) one of
its `memory_workspaces`. Hermes calls its API over the tailnet with that workspace's key.

- **People.** `agent_memory_people` is a list of `{name, discord}`: a message from that Discord ID lands in that
  name's memory. An ID not listed gets a peer named `unmapped-<id>`. A name is never renamed: delete and re-add.
- **The key** is `hermes_honcho_api_key` in the VM's secrets file: printed on the memory guest by `memory-key`, good
  for one workspace.
- **Settings.** `/etc/hermes-managed/honcho.json` is mounted read-only into Hermes's home. Memory is injected at the
  start of a session; Hermes's own `MEMORY.md` and `USER.md` are off, since every person would share them.
- **Private and public memory.** The role patches the plugin (`files/hermes-memory-split`) so a person has two Honcho
  peers: `<name>` for DMs and `<name>-public` for every other chat. Every chat is given the public one of every person in
  `agent_memory_people`; only a person's own DMs are given their private one. The patch fails the converge, changing nothing, when the plugin's code is not the pinned ref's: read
  the script against the new code before moving `honcho_plugin_ref`. A private Discord channel counts as a channel.
- **Channel history.** A mention in a channel gives the model the people's messages since Hermes's last reply there (up to
  50). The same patch keeps them out of memory: only the mentioning person's own message is saved, with the message it
  replies to when Discord quotes one.
- **Tool servers.** `agent_tool_servers` (name, repo, commit, port, tools_include; path and env if needed) runs each as a container of
  the Compose project `tools`, built on the guest from that commit by the repository's own Dockerfile: read-only, no capability, no
  published port, reached by Hermes alone over the network `hermes-tools`. Read the code at the commit before naming it, and hand
  Hermes only the tools it needs: every tool costs prompt on every turn. To move a server, change `commit`.
- **Checks.** Two kinds. Exact ones run in CI (`scripts/hermes-memory-split-test.py`): which memory a chat uses and
  is given. Behaviour ones replay prompts against the live model beside the gateway, as a fake Discord DM or channel
  from made-up people, and judge what is left behind (the family file, scheduled jobs, Honcho's peers, the reply):
  `systemctl start --no-block hermes-evals` on the guest, about 35 minutes of the one model slot, result and log in
  `/var/lib/homelab/hermes-evals/<time>.json|.log`. Each case is pass, fail or inconclusive; the model decides, so
  compare runs rather than trusting one. A run puts the family file and the jobs back as they were; Honcho cannot
  delete a peer, so empty `unmapped-9…` and `eval…` peers stay. Calls to Discord and to connected apps (a calendar)
  are refused, so a run neither reads nor writes them. Cases: `files/hermes-evals-cases.json`. The runner
  builds the agent with Hermes's internal gateway functions: reread it when `hermes_version` moves.
- **Family memory.** `agent_memory_family: true` turns Hermes's own notes file (`/opt/data/memories/MEMORY.md`) on as
  a memory every person shares, and tells Hermes when to write there: on an explicit request, or for a plan stated in
  a shared channel, never from a DM unasked. The model keeps that rule, nothing enforces it; the file is readable.
- **No calendar events.** The plugin `files/no-calendar-events` refuses every tool call that would create a calendar
  event, in Google Calendar or on a paired phone, whoever asks; each converge checks it. Reading, changing and deleting
  still work. A Google Calendar tool it does not know is refused: read what it does, then add it to `ALLOWED`. Another
  calendar app's connector is not covered.
- **Dumps, restore and deleting a person's memory** are the memory guest's (`homelab-proxmox` `docs/runbooks/memory-host.md`).

## Hermes's own settings file

Hermes and its agent write `/opt/data/config.yaml` (the keys the role pins are in `/etc/hermes-managed/config.yaml`, which they cannot write).
A write that leaves it unparseable stops every turn, so `hermes-config-guard` runs with the probe every two minutes and before Hermes starts:
a file that parses is copied to `/var/lib/homelab/hermes-config` (root only, the last five), and a broken one is put aside there and
replaced by the newest copy that parses. Each replacement is one line in `journalctl -t hermes-config-guard`.

## What a red `guest-hermes` monitor means

The VM's probe runs these checks every two minutes from `/etc/homelab/probe.d/hermes.json`, which each deploy writes. The causes
about the VM itself are in `homelab-proxmox` `docs/runbooks/llm-and-agent.md`. A second bot's causes start with its name:
`helperbot-hermes`.

| Cause | Meaning | First look |
|---|---|---|
| `ollama` | Ollama does not answer on the tailnet address | `journalctl -u ollama` |
| `ollama-cpu-spill` | a loaded model is partly on the CPU | the model or context is too large for `gpu_shared_mib` |
| `hermes` | the container is not healthy: gateway not running, Discord not connected, or its state file is stale | `docker logs hermes` |
| `hermes-config` | Hermes's own settings file (`/opt/data/config.yaml`) does not parse and no copy that parses is held | `journalctl -t hermes-config-guard`; the copies in `/var/lib/homelab/hermes-config` |
| `mcp-auth-<name>` | Hermes cannot use that MCP server's token; causes listed below this one are not shown while it stands | sign in again (above) |
| `memory-unreachable` | the memory guest's API does not answer from the agent VM | the memory guest's own monitor; the policy's grant on 8000 |
| `job-cloud-pin` | a scheduled job names a provider, model or endpoint other than the local one | `/opt/data/cron/jobs.json` |
| `mcp-tools-drift` | the managed settings on the VM are not what the last run rendered | deploy again (`README.md`) |

## Updating Hermes

Move `hermes_version` and both image digests in `pins.yml` together, then the instance's pin of this repository. The memory patch and the evals use Hermes's and the plugin's
internal code: `scripts/hermes-memory-split-test.py` fails when the pinned code no longer matches; reread `files/hermes-evals` too.
