#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Creates the public repository, protects main and opens the first issues.
set -euo pipefail
cd "$(dirname "$0")/.."

owner=${1:?usage: scripts/setup-github.sh YOUR-GITHUB-NAME}
[[ $owner =~ ^[A-Za-z0-9-]+$ ]] || { echo "not a GitHub name: $owner" >&2; exit 1; }
repo=$owner/anyqube

gh auth status
read -r -p "Create the PUBLIC repository $repo and push this code? [y/N] " yes
[ "$yes" = y ] || exit 1

sed -i "s/@OWNER/@$owner/" .github/CODEOWNERS
[ -d .git ] || git init -b main
git add -A
git diff --cached --quiet || git commit -m "Start Anyqube"
gh repo create "$repo" --public --source . --push \
    --description "Let your qubes run anywhere. Not affiliated with Qubes OS."

# main: pull request, code owner approval and green CI. Admins may bypass the
# approval on a pull request, because nobody can approve their own.
gh api --method POST "repos/$repo/rulesets" --input - > /dev/null <<'JSON'
{
  "name": "main", "target": "branch", "enforcement": "active",
  "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
  "bypass_actors": [
    {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}],
  "rules": [
    {"type": "deletion"},
    {"type": "non_fast_forward"},
    {"type": "pull_request", "parameters": {
      "required_approving_review_count": 1,
      "dismiss_stale_reviews_on_push": true,
      "require_code_owner_review": true,
      "require_last_push_approval": true,
      "required_review_thread_resolution": true}},
    {"type": "required_status_checks", "parameters": {
      "strict_required_status_checks_policy": true,
      "required_status_checks": [{"context": "fast"}, {"context": "vm"}]}}
  ]
}
JSON

for file in issues/*.md; do
    tail -n +2 "$file" | gh issue create --repo "$repo" --title "$(head -n 1 "$file")" --body-file -
done
echo "Done. Watch the first CI run: https://github.com/$repo/actions"
