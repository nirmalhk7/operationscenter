import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "git-source"
        self.source.mkdir()
        self.git("init", "-b", "main")
        self.app = self.source / "agentplayground"
        self.app.mkdir()
        (self.app / "compose.yaml").write_text("first deployment\n")
        profile = b'{"fixture":true}\n'
        (self.app / "playwright-seccomp.sha256").write_text(hashlib.sha256(profile).hexdigest())
        self.commit("seed")
        self.live = self.root / "live"
        state = self.live / "state/john-doe"
        (state / "codex").mkdir(parents=True)
        (self.live / "playwright-seccomp.json").write_bytes(profile)
        (state / "slack.env").write_text("local-only fixture\n")
        (state / "codex/auth.json").write_text("{}")
        self.calls = self.root / "calls"
        self.images = self.root / "images"
        self.images.mkdir()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.command(bin_dir / "docker", """#!/bin/sh
set -eu
log=$COMMAND_LOG
if [ "$1 $2" = "image inspect" ]; then
    shift 2
    for image in "$@"; do
        test -f "$IMAGE_DIR/${image##*:}" || exit 1
    done
    exit 0
fi
while [ "$1" != "--project-directory" ]; do shift; done
shift
release=$1
shift
test "$AGENTPLAYGROUND_STATE" = "$EXPECTED_STATE"
test "$AGENTPLAYGROUND_IMAGE_TAG" = "$(basename "$release")"
if [ "$1 ${2:-}" = "config --images" ]; then
    printf 'agentplayground/john-doe:%s\n' "$AGENTPLAYGROUND_IMAGE_TAG"
    exit 0
fi
printf '%s %s\n' "$1" "$(cat "$release/compose.yaml")" >> "$log"
case "$1" in
    build)
        if [ "${FAIL_BUILD:-}" = yes ]; then exit 1; fi
        touch "$IMAGE_DIR/$AGENTPLAYGROUND_IMAGE_TAG"
        ;;
    up) test -f "$IMAGE_DIR/$AGENTPLAYGROUND_IMAGE_TAG" ;;
esac
""")
        if shutil.which("flock") is None:
            self.command(bin_dir / "flock", """#!/usr/bin/env python3
import fcntl, sys
fcntl.flock(int(sys.argv[-1]), fcntl.LOCK_EX | fcntl.LOCK_NB)
""")
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}",
                        AGENTPLAYGROUND_ROOT=str(self.live), AGENTPLAYGROUND_REPO=self.source.as_uri(),
                        COMMAND_LOG=str(self.calls), EXPECTED_STATE=str(self.live / "state"),
                        IMAGE_DIR=str(self.images))

    def command(self, path, content):
        path.write_text(content)
        path.chmod(0o755)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.source), "-c", "user.name=Test",
             "-c", "user.email=test@example.invalid", *args],
            text=True, stderr=subprocess.PIPE,
        ).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def run_reconcile(self, **env):
        return subprocess.run(["bash", str(Path(__file__).with_name("reconcile-roma.sh"))],
                              env={**self.env, **env}, capture_output=True, text=True)

    def test_main_changes_build_only_when_agent_playground_changes(self):
        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.source / "unrelated.txt").write_text("unrelated commit")
        self.commit("unrelated")
        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.app / "compose.yaml").write_text("second deployment\n")
        self.commit("agent update")
        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text().splitlines(), [
            "config first deployment", "build first deployment", "up first deployment",
            "up first deployment",
            "config second deployment", "build second deployment", "up second deployment",
        ])
        self.assertEqual((self.live / "state/john-doe/slack.env").read_text(), "local-only fixture\n")

    def test_failed_build_is_retried_without_starting_failed_candidate(self):
        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.app / "compose.yaml").write_text("candidate\n")
        self.commit("candidate")
        result = self.run_reconcile(FAIL_BUILD="yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("up candidate", self.calls.read_text())
        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text().count("build candidate"), 2)
        self.assertEqual(self.calls.read_text().count("up candidate"), 1)

    def test_missing_applied_image_is_rebuilt(self):
        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        applied = self.live / ".gitops/applied"
        image_tag, _ = applied.read_text().split()
        image = self.images / image_tag
        image.unlink()

        result = self.run_reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(image.is_file())
        self.assertEqual(self.calls.read_text().splitlines(), [
            "config first deployment", "build first deployment", "up first deployment",
            "config first deployment", "build first deployment", "up first deployment",
        ])
