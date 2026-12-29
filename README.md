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

The instance names one commit of this repository in its `inventory/hosts.yml`, on the Hermes host:

```yaml
agents:
  hosts:
    hermes:
      guest_code:
        repository: <owner>/homelab-guest-hermes
        ref: <full commit SHA>
        playbook: hermes
```

Its workflow that calls `homelab-proxmox`'s `home-guest.yml` (v0.21.0 or later) then runs, for the guest `hermes`, the VM's plays and
after them the one here: `check`, then `converge`. The secrets are in `secrets/nodes/<site>/guests/hermes.sops.yaml`.

A change is a pull request here, then one that moves `ref` in the instance. Nothing here can deploy:
`scripts/repository-test.py` fails on a workflow with a secret or an environment, and on a settings or secrets file.
