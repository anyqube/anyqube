#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Writes .agent/task.md for one issue, or for the owner's rejection of one pull request.
# Text by anyone else is left out, because it could contain instructions.
set -euo pipefail

: "${OWNER:?}" "${GITHUB_REPOSITORY:?}" "${GITHUB_OUTPUT:?}"
api=repos/$GITHUB_REPOSITORY
fail() { echo "$1" >&2; exit 1; }
agent_branch='^agent/issue-[0-9]+-[0-9]+$'
same() { [ "${1,,}" = "${2,,}" ]; }

# A rejection names the branch instead of the number.
if [ -z "${NUMBER:-}" ]; then
    [[ ${HEAD_BRANCH:-} =~ $agent_branch ]] || fail "not an agent branch: ${HEAD_BRANCH:-}"
    NUMBER=$(gh api "$api/pulls?state=open&head=${GITHUB_REPOSITORY%%/*}:$HEAD_BRANCH" |
        jq -r '.[0].number // ""')
    [ -n "$NUMBER" ] || fail "no open pull request for $HEAD_BRANCH"
fi
[[ $NUMBER =~ ^[1-9][0-9]{0,6}$ ]] || fail "not a number: $NUMBER"

item=$(gh api "$api/issues/$NUMBER")
[ "$(jq -r .state <<< "$item")" = open ] || fail "#$NUMBER is not open"

mkdir -p .agent
echo .agent/ >> .git/info/exclude

if [ "$(jq 'has("pull_request")' <<< "$item")" = false ]; then
    same "$(jq -r .user.login <<< "$item")" "$OWNER" ||
        fail "#$NUMBER was not written by $OWNER. Copy it into an issue of your own first."
    kind=issue
    branch=agent/issue-$NUMBER-${GITHUB_RUN_ID:?}
    jq -r '"# Issue #\(.number): \(.title)\n\n\(.body // "")"' <<< "$item" > .agent/task.md
else
    pull=$(gh api "$api/pulls/$NUMBER")
    kind=pull
    branch=$(jq -r .head.ref <<< "$pull")
    same "$(jq -r '.head.repo.full_name // ""' <<< "$pull")" "$GITHUB_REPOSITORY" ||
        fail "#$NUMBER comes from a fork"
    [[ $branch =~ $agent_branch ]] || fail "#$NUMBER is not an agent branch"
    # The owner's latest verdict must be a rejection. A plain comment is no verdict.
    review=$(gh api --paginate "$api/pulls/$NUMBER/reviews" | jq -s --arg o "$OWNER" '
        [add // [] | .[] | select((.user.login // "" | ascii_downcase) == ($o | ascii_downcase))
         | select(.state != "COMMENTED" and .state != "PENDING")]
        | sort_by(.submitted_at) | last // {}')
    [ "$(jq -r '.state // ""' <<< "$review")" = CHANGES_REQUESTED ] ||
        fail "$OWNER has not requested changes on #$NUMBER"
    {
        jq -r --arg n "$NUMBER" '"# Pull request #\($n) was rejected\n\nAddress every point.\n\n\(.body // "")"' \
            <<< "$review"
        gh api --paginate "$api/pulls/$NUMBER/reviews/$(jq -r .id <<< "$review")/comments" |
            jq -r --arg o "$OWNER" '
            .[] | select((.user.login // "" | ascii_downcase) == ($o | ascii_downcase))
            | "\n## \(.path), line \(.line // .original_line // "?")\n\n\(.diff_hunk // "")\n\n\(.body)"'
    } > .agent/task.md
fi

printf 'kind=%s\nbranch=%s\nnumber=%s\n' "$kind" "$branch" "$NUMBER" >> "$GITHUB_OUTPUT"
echo "Task: $kind #$NUMBER on $branch"
