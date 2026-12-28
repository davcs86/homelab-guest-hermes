# homelab-guest-hermes

Hermes Agent on its VM. What is here and what is not: `README.md`. How it works: `docs/runbook.md`.

1. **Write the minimum that solves the stated problem, touch only what it needs, and claim done only with a check's output.**
2. **This repository is public and deploys nothing.** No real domain, user, device, address, key or ID, in the tree, a commit message
   or a pull request; examples use invented values. Settings, secrets and deploys stay in the instance's repository.
3. **No secret in a log or a command's arguments.** Tasks that handle one set `no_log: true`.
4. **Pin everything** in `playbooks/group_vars/all/pins.yml`, with its reason; actions and the platform by commit SHA.
5. **Read third-party code (plugins, tool servers) at its commit and report on it before it is installed.**
6. **Never loosen the calendar block, the sandbox, or who may talk to Hermes without the owner's yes.**
7. **Ask before an eval run:** it takes the one model slot for about 35 minutes.
8. **Comments state constraints only, two lines at most.**

Checks, from a folder holding this repository as `hermes/` and `homelab-platform` (the commit in `.github/workflows/ci.yml`) as
`platform/`: `for t in hermes/scripts/*-test.py; do python3 "$t"; done` and `hermes/scripts/lint.sh`.
