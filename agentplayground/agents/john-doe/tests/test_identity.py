import json
import unittest
from pathlib import Path

from agent import answer


class IdentityTests(unittest.TestCase):
    def test_slack_displays_john_doe(self):
        directory = Path(__file__).resolve().parents[1]
        manifest = json.loads((directory / "slack-manifest.json").read_text())
        self.assertEqual(manifest["display_information"]["name"], "John Doe")
        self.assertEqual(manifest["features"]["bot_user"]["display_name"], "John Doe")

    def test_codex_receives_john_does_identity(self):
        def decide(messages, _tools):
            instructions = next(message["content"] for message in messages if message["role"] == "system")
            self.assertIn("You are John Doe", instructions)
            return {"tool": "answer", "argument": "I'm John Doe."}

        self.assertEqual(answer("Who are you?", decide=decide), "I'm John Doe.")
