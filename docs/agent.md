# Handing work to the agent

The agent starts only when the repository owner:

- puts the label `agent` on an issue,
- rejects a pull request of the agent with **Request changes**, or
- runs the **Agent** workflow by hand.

The same action by anyone else is skipped. Comments and approvals start nothing. Nothing runs on a schedule.

## Set up once

1. Install the [Claude GitHub App](https://github.com/apps/claude) for this repository only.
2. Create a credential, one of:
   - Claude subscription: run `claude setup-token` in Claude Code.
   - API key from the Claude Console, with a spending limit there.
3. Store it: `scripts/setup-agent.sh OWNER/REPO` (add `ANTHROPIC_API_KEY` as a second
   argument for an API key).

## Hand over an issue

Write the issue, read it once more, then add the label `agent`. The agent works on its
own branch and opens a draft pull request. To start again from scratch, remove the
label and add it again.

## Review

1. Read the pull request and wait for green CI.
2. If it needs work, comment on lines as you like, then submit the review with
   **Request changes**. The agent continues on the same branch. It gets only that
   review and its line comments, so repeat any earlier point that is still open.
3. When you are happy, mark it ready, approve and merge.

If a rejection starts nothing, the branch may conflict with `main`. Start it by hand.

By hand: `gh workflow run agent.yml -f number=2`, with the number of an issue or of a
rejected pull request.

## What limits it

- One run at a time per issue or pull request, each at most 60 minutes and 150 turns.
  Two labelled issues run at the same time.
- The credential is in the `agent` environment, which only `main` can use. A changed
  workflow on an agent branch cannot read it.
- `main` still needs the owner's approval. The agent opens pull requests as the Claude
  app, so the owner can approve them.
- The agent runs code on the runner while its credential is there. Read an issue
  before handing it over, and revoke the credential if a run looks wrong.
