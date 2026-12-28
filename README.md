# homelab-guest-hermes

[Hermes Agent](https://github.com/NousResearch/hermes-agent) on its own VM: the Ansible role, its tests and evals, and the workflow that
deploys it. Code only: the settings, the secrets and every deploy belong to the instance's repository (its config repository).

| Here | Elsewhere |
|---|---|
| `roles/agent_host`, `playbooks/hermes.yml`: Hermes, its memory patch, calendar block, tool servers and evals | the VM's users, SSH, Tailscale, Docker, Beszel agent, egress rules, swap, probe and package updates: `homelab-proxmox` `playbooks/service-vm.yml` |
| `playbooks/group_vars/all/pins.yml`: Hermes's version and image digests | Hermes's settings (`inventory/hosts.yml`, group `agents`) and secrets: the instance |
| `examples/instance`: an inventory with invented values, for CI | the memory guest and the models: `homelab-proxmox` |

How Hermes is set up, its memory, tool servers, evals and what a red probe means: `docs/runbook.md`.

## Deploying

The instance's repository calls `.github/workflows/deploy.yml` at one commit of this one:

```yaml
jobs:
  hermes:
    permissions:
      contents: read
    uses: <owner>/homelab-guest-hermes/.github/workflows/deploy.yml@<full commit SHA>
    with:
      mode: ${{ inputs.mode }}     # check, then converge
      site: pve                    # the environment proxmox-pve: NODE_SSH_KEY, SOPS_AGE_SSH_PRIVATE_KEY
      host: hermes                 # secrets/nodes/<site>/guests/<host>.sops.yaml
      platform_repository: <owner>/homelab-platform
      platform_ref: <full commit SHA>
    secrets: inherit
```

A change is a pull request here, then one that moves that commit in the instance. Nothing here can deploy by itself: `scripts/repository-test.py`
fails on a second workflow with a secret or an environment, and on a settings or secrets file.
