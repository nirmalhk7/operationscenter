import os
from pathlib import Path
import subprocess
import tempfile
import unittest


MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"


class EncryptTests(unittest.TestCase):
    def test_replaces_output_only_after_kubeseal_succeeds(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "example.px.yaml"
            source.write_text("synthetic input\n")
            output = root / "example.yaml"
            output.write_text("previous sealed output\n")
            stub = root / "kubeseal"
            stub.write_text(
                '#!/bin/sh\n'
                'cat >/dev/null\n'
                'if [ "$FAIL_SEAL" = yes ]; then printf "partial output\\n"; exit 9; fi\n'
                'printf "metadata:\\n  creationTimestamp: null\\nkind: SealedSecret\\n"\n'
            )
            stub.chmod(0o755)

            def encrypt(fail):
                return subprocess.run(
                    ["make", "-f", str(MAKEFILE), "encrypt", f"FILE={source}"],
                    cwd=root,
                    env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "FAIL_SEAL": fail},
                    capture_output=True, text=True,
                )

            failed = encrypt("yes")
            self.assertNotEqual(failed.returncode, 0, failed.stdout)
            self.assertEqual(output.read_text(), "previous sealed output\n")
            self.assertEqual(set(root.iterdir()), {source, output, stub})

            succeeded = encrypt("no")
            self.assertEqual(succeeded.returncode, 0, succeeded.stderr)
            self.assertEqual(output.read_text(), "metadata:\nkind: SealedSecret\n")
            self.assertEqual(set(root.iterdir()), {source, output, stub})


    def test_bulk_sealing_preserves_certificate_and_reports_file_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Makefile").write_bytes(MAKEFILE.read_bytes())
            cluster = root / "clusters"
            cluster.mkdir()
            source = cluster / "first.px.yaml"
            source.write_text("unsealable fixture\n")
            (cluster / "second.px.yaml").write_text("sealable fixture\n")
            certificate = root / "pub-sealed-secrets.pem"
            certificate.write_text("previous certificate\n")
            stub = root / "kubeseal"
            stub.write_text(
                '#!/bin/sh\n'
                'if [ "$1" = --fetch-cert ]; then\n'
                '  if [ "$FAIL_FETCH" = yes ]; then echo partial; exit 9; fi\n'
                '  echo "new certificate"; exit 0\n'
                'fi\n'
                'if grep -q "^unsealable"; then echo partial; exit 9; fi\n'
                'echo "kind: SealedSecret"\n'
            )
            stub.chmod(0o755)

            def run(target, fail):
                return subprocess.run(
                    ["make", target],
                    cwd=root,
                    env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "FAIL_FETCH": fail},
                    capture_output=True, text=True,
                )

            for target in ("encrypt_all", "encrypt_newkey"):
                with self.subTest(target=target):
                    self.assertNotEqual(run(target, "yes").returncode, 0)
                    self.assertEqual(certificate.read_text(), "previous certificate\n")

            self.assertNotEqual(run("encrypt_all", "no").returncode, 0)
            self.assertEqual(certificate.read_text(), "new certificate\n")
            self.assertFalse((cluster / "first.yaml").exists())
            self.assertEqual((cluster / "second.yaml").read_text(), "kind: SealedSecret\n")


if __name__ == "__main__":
    unittest.main()
