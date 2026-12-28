#!/usr/bin/env bash
# Every linter to its end; exits 1 when any failed. Needs homelab-platform at ../platform with its collections installed.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
hermes="$PWD" rc=0
echo "== yamllint"; yamllint -s . || rc=1
echo "== ansible-lint"
ANSIBLE_ROLES_PATH=roles:../platform/roles ANSIBLE_COLLECTIONS_PATH=../platform/collections ansible-lint || rc=1
echo "== playbook syntax"
(
  cd ../platform || exit 1
  export PLATFORM_INSTANCE_DIR="$hermes/examples/instance" ANSIBLE_ROLES_PATH="roles:$hermes/roles"
  # shellcheck source=/dev/null
  . scripts/instance.sh || exit 1
  ansible-playbook --syntax-check "$hermes/playbooks/hermes.yml" -e @playbooks/group_vars/all/versions.yml \
    -e @playbooks/group_vars/all/instance.yml
) || rc=1
echo "== shellcheck"; shellcheck scripts/*.sh || rc=1
echo "== actionlint"; ../platform/scripts/lint-workflows.sh . || rc=1
exit "$rc"
