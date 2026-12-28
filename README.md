# homelab-guest-hermes

[Hermes Agent](https://github.com/NousResearch/hermes-agent) on its own VM: the Ansible role, its tests and its evals. Code only: the
settings, the secrets and every deploy belong to the instance's repository (its config repository).

| Here | Elsewhere |
|---|---|
| `roles/agent_host`, `playbooks/hermes.yml`: Hermes, its memory patch, calendar block, tool servers and evals | the VM's users, SSH, Tailscale, Docker, Beszel agent, egress rules, swap, probe and package updates: `homelab-proxmox` `playbooks/service-vm.yml` |
| `playbooks/group_vars/all/pins.yml`: Hermes's version and image digests | Hermes's settings (`inventory/hosts.yml`, group `agents`) and secrets: the instance |
| `examples/instance`: an inventory with invented values, for CI | the memory guest and the models: `homelab-proxmox` |

How Hermes is set up, its memory, tool servers, evals and what a red probe means: `docs/runbook.md`.

## Deploying

The instance's repository calls `homelab-proxmox`'s `home-play.yml` and names one commit of this one:

```yaml
jobs:
  hermes:
    permissions:
      contents: read
    uses: <owner>/homelab-proxmox/.github/workflows/home-play.yml@<full commit SHA>
    with:
      platform_repository: <owner>/homelab-platform
      platform_ref: <full commit SHA>
      environment: proxmox-<site>
      site: <site>
      mode: ${{ inputs.mode }}     # check, then converge
      host: hermes                 # its secrets: secrets/nodes/<site>/guests/hermes.sops.yaml
      playbook: hermes
      code_repository: <owner>/homelab-guest-hermes
      code_ref: <full commit SHA>
    secrets: inherit
```

A change is a pull request here, then one that moves `code_ref` in the instance. Nothing here can deploy:
`scripts/repository-test.py` fails on a workflow with a secret or an environment, and on a settings or secrets file.
