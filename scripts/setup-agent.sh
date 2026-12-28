#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Creates the "agent" label and the "agent" environment, usable from main only, and
# stores the credential in it.
set -euo pipefail

repo=${1:?usage: scripts/setup-agent.sh OWNER/REPO [CLAUDE_CODE_OAUTH_TOKEN|ANTHROPIC_API_KEY]}
name=${2:-CLAUDE_CODE_OAUTH_TOKEN}
case $name in
    CLAUDE_CODE_OAUTH_TOKEN | ANTHROPIC_API_KEY) ;;
    *) echo "unknown credential: $name" >&2; exit 1 ;;
esac

gh label create agent --repo "$repo" --force --color 5319E7 \
    --description "Owner only: the agent starts on this issue"

gh api --method PUT "repos/$repo/environments/agent" --input - > /dev/null <<'JSON'
{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
JSON
policies=repos/$repo/environments/agent/deployment-branch-policies
if [ "$(gh api "$policies" --jq '[.branch_policies[] | select(.name == "main")] | length')" = 0 ]; then
    gh api --method POST "$policies" -f name=main > /dev/null
fi

echo "Paste the value for $name when asked. It is not shown."
gh secret set "$name" --env agent --repo "$repo"
echo "Done."
