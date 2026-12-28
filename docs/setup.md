# Putting this on GitHub

1. Install and sign in to the GitHub command line tool: `gh auth login`.
2. Read `scripts/setup-github.sh`, then run it with your GitHub user name:

   ```
   scripts/setup-github.sh YOUR-NAME
   ```

   It creates the **public** repository `YOUR-NAME/anyqube`, pushes `main`, protects
   the branch and opens the first issues. It asks before it starts.
3. Open the Actions tab. If the `vm` job is green, free runners are good enough for
   the VM tests. If it is red, read its log before building anything else.
4. In Settings > Actions > General, require approval for workflow runs from all
   outside contributors.

## Agent

See [agent.md](agent.md). Only you can start it, with a label or by requesting changes.

`main` needs one approval from the code owner. As the administrator you can bypass
that on your own pull requests, because you cannot approve them yourself.
