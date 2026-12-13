# Agent Playground on Roma

John Doe is a LangChain Slack agent running on Roma. He replies in threads to channel members where the bot has been invited. His tools read public pages with sandboxed Chromium and return the current UTC time. Codex runs GPT-6.1 Terra at high reasoning using the operator's ChatGPT subscription. The LangChain worker starts on demand and exits after 30 idle seconds. It handles two requests concurrently and runs one Chromium render at a time.

Each agent has a directory under `agents/`, a Compose service, and host-local credentials under `state/<agent>/`. John Doe publishes no ports and uses a read-only container filesystem.

## Reconciliation

Roma's `arduino` user runs `reconcile-roma.sh` every five minutes. It pulls GitHub's `main`, builds when the `agentplayground/` tree changes, and reconciles the Compose services. A failed build leaves the running service in place and is retried on the next run. The script records the successfully reconciled commit in `~/agentplayground/.gitops/applied`.

To install or refresh the reconciler, copy `reconcile-roma.sh` to `~/agentplayground/reconcile-roma.sh` on Roma. After provisioning credentials, run it once as `arduino`, then add this entry to that user's crontab.

```cron
*/5 * * * * "$HOME/agentplayground/reconcile-roma.sh" >"$HOME/agentplayground/.gitops/last-run.log" 2>&1 # agentplayground-gitops
```

The script verifies the SHA-256 of the [Playwright v1.66.0 seccomp profile](https://github.com/microsoft/playwright/blob/v1.66.0/utils/docker/seccomp_profile.json) and downloads it when needed.

## Credentials for a fresh Roma host

1. Create the app in [Slack app settings](https://api.slack.com/apps) from [John Doe's manifest](agents/john-doe/slack-manifest.json), install it in the intended workspace, and generate an app-level token with `connections:write`.
2. On Roma, create `~/agentplayground/state/john-doe/codex` with owner-only access. Save `SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN` in `~/agentplayground/state/john-doe/slack.env` with mode `0600`.
3. From this directory on Roma, download and verify the pinned profile and build the bootstrap image. The Compose command uses the same persistent Codex directory as reconciliation.

   ```sh
   export AGENTPLAYGROUND_STATE="$HOME/agentplayground/state"
   export AGENTPLAYGROUND_SECCOMP="$HOME/agentplayground/playwright-seccomp.json"
   curl -fsSL https://raw.githubusercontent.com/microsoft/playwright/v1.66.0/utils/docker/seccomp_profile.json -o "$AGENTPLAYGROUND_SECCOMP"
   printf '%s  %s\n' "$(cat playwright-seccomp.sha256)" "$AGENTPLAYGROUND_SECCOMP" | sha256sum --check
   docker compose build john-doe
   docker compose run --rm john-doe codex login --device-auth
   docker compose run --rm john-doe codex login status
   ```

4. Run the reconciler. Invite John Doe to a channel and ask him to summarize `https://example.com/`.

## Tests

Run from this directory.

```sh
python3 -m unittest discover -s . -p test_reconcile_roma.py
cd agents/john-doe
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install --only-shell chromium
.venv/bin/python -m unittest discover -s tests -v
```
