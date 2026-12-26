#!/usr/bin/env bash
# Checks the deploy files (CI runs this too): shell scripts, the CloudFormation
# template, the systemd units and the workflows. Run from the repo root.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== shellcheck"
# Pinned: a new release brings new warnings, which would fail every open PR at once.
uvx --quiet --from shellcheck-py==0.11.0.1 shellcheck deploy/*.sh

if [ -f deploy/aws.yml ]; then
  echo "== cfn-lint"
  uvx --quiet cfn-lint deploy/aws.yml
fi

echo "== systemd units"
units=(deploy/systemd/*.service deploy/systemd/*.timer)
[ -e "${units[0]}" ] || { echo "no units in deploy/systemd" >&2; exit 1; }
if command -v systemd-analyze > /dev/null; then
  # Only problems in our own units count: verify also reports the host's units (a CI
  # runner's xfs_scrub, walinuxagent…), and our ExecStart binaries exist only on the server.
  out=$(systemd-analyze verify --man=no "${units[@]}" 2>&1 || true)
  bad=$(printf '%s\n' "$out" | grep "punto-" \
    | grep -v -e "is not executable" -e "No such file or directory" || true)
  if [ -n "$bad" ]; then printf '%s\n' "$bad" >&2; exit 1; fi
else
  echo "(systemd-analyze not available: skipped)"
fi

if [ -f deploy/check-workflows.py ]; then
  echo "== workflows"
  uv run --project services/transit --quiet python deploy/check-workflows.py
fi
echo "all deploy checks passed"
