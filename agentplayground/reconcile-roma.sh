#!/usr/bin/env bash
set -euo pipefail
umask 077

root=${AGENTPLAYGROUND_ROOT:-"$HOME/agentplayground"}
repository=${AGENTPLAYGROUND_REPO:-https://github.com/nirmalhk7/operationscenter.git}
gitops="$root/.gitops"
mkdir -p "$gitops/releases"
exec 9>"$gitops/reconcile.lock"
flock -n 9 || exit 0

export AGENTPLAYGROUND_STATE="$root/state"
export AGENTPLAYGROUND_SECCOMP="$root/playwright-seccomp.json"
if [[ ! -s "$AGENTPLAYGROUND_STATE/john-doe/slack.env" || ! -s "$AGENTPLAYGROUND_STATE/john-doe/codex/auth.json" ]]; then
    echo "John Doe needs Slack and Codex credentials in $AGENTPLAYGROUND_STATE/john-doe" >&2
    exit 1
fi

source_git="$gitops/source.git"
if [[ ! -f "$source_git/HEAD" ]]; then
    git init --bare --quiet "$source_git"
fi

git_main=(git --git-dir="$source_git")
"${git_main[@]}" fetch --quiet --depth=1 --no-tags "$repository" refs/heads/main
commit=$("${git_main[@]}" rev-parse FETCH_HEAD)
tree=$("${git_main[@]}" rev-parse "$commit:agentplayground")
release="$gitops/releases/$tree"
export AGENTPLAYGROUND_IMAGE_TAG="$tree"

if [[ ! -d "$release" ]]; then
    stage=$(mktemp -d "$gitops/releases/.stage.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    "${git_main[@]}" archive "$tree" | tar -xf - -C "$stage"
    mv "$stage" "$release"
    trap - EXIT
fi

expected_hash=$(cat "$release/playwright-seccomp.sha256")
verify_profile() {
    local checksum
    checksum=$(sha256sum "$1") || return 1
    [[ "${checksum%% *}" == "$expected_hash" ]]
}
if [[ ! -f "$AGENTPLAYGROUND_SECCOMP" ]] || ! verify_profile "$AGENTPLAYGROUND_SECCOMP"; then
    profile=$(mktemp "$gitops/seccomp.XXXXXXXX")
    trap 'rm -f -- "$profile"' EXIT
    curl -fsSL --max-time 45 \
        https://raw.githubusercontent.com/microsoft/playwright/v1.66.0/utils/docker/seccomp_profile.json \
        -o "$profile"
    verify_profile "$profile"
    mv "$profile" "$AGENTPLAYGROUND_SECCOMP"
    trap - EXIT
fi

applied_tree=""
if [[ -f "$gitops/applied" ]]; then
    read -r applied_tree _ < "$gitops/applied"
fi

compose=(docker compose --project-name agentplayground --project-directory "$release")
images_available() {
    local images
    local -a names
    images=$("${compose[@]}" config --images) || return 1
    [[ -n "$images" ]] || return 1
    mapfile -t names <<< "$images"
    docker image inspect "${names[@]}" >/dev/null 2>&1
}

if [[ "$applied_tree" != "$tree" ]] || ! images_available; then
    "${compose[@]}" config --quiet
    "${compose[@]}" build
fi
"${compose[@]}" up -d --no-build --wait --wait-timeout 45

printf '%s %s\n' "$tree" "$commit" > "$gitops/applied.tmp"
mv "$gitops/applied.tmp" "$gitops/applied"
printf 'Agent Playground reconciled %s\n' "$commit"
