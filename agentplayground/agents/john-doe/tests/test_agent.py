import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch


def module(test, name):
    test.assertIsNotNone(importlib.util.find_spec(name), f"Missing implementation: {name}")
    return importlib.import_module(name)


class AgentTests(unittest.TestCase):
    def test_langchain_executes_tool_and_returns_final_answer(self):
        agent = module(self, "agent")
        from langchain_core.tools import tool

        @tool
        def current_time() -> str:
            """Read a known time for this test."""
            return "2030-01-02T03:04:05+00:00"

        def decide(messages, names):
            self.assertEqual(names, ("current_time",))
            if messages[-1]["role"] == "tool":
                return {"tool": "answer", "argument": messages[-1]["content"]}
            return {"tool": "current_time", "argument": ""}

        self.assertEqual(
            agent.answer("What time is it?", decide=decide, tools=[current_time]),
            "2030-01-02T03:04:05+00:00",
        )

    def test_codex_cli_uses_stdin_and_excludes_slack_credentials(self):
        agent = module(self, "agent")
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory) / "codex"
            cli.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "assert 'SLACK_BOT_TOKEN' not in os.environ\n"
                "assert 'OPENAI_API_KEY' not in os.environ\n"
                "assert '--disable' in sys.argv and 'shell_tool' in sys.argv\n"
                "assert sys.argv[sys.argv.index('--model') + 1] == 'gpt-6.1-terra'\n"
                "assert 'model_reasoning_effort=\"high\"' in sys.argv\n"
                "assert '--sandbox' in sys.argv and 'read-only' in sys.argv\n"
                "assert 'question from Slack' in sys.stdin.read()\n"
                "out = sys.argv[sys.argv.index('--output-last-message') + 1]\n"
                "with open(out, 'w') as f:\n"
                "    json.dump({'tool': 'answer', 'argument': 'reply'}, f)\n"
            )
            cli.chmod(0o700)
            with patch.dict(os.environ, {"SLACK_BOT_TOKEN": "test", "OPENAI_API_KEY": "test"}):
                result = agent.codex_decide(
                    [{"role": "user", "content": "question from Slack"}],
                    ("current_time",),
                    executable=str(cli),
                )
        self.assertEqual(result, {"tool": "answer", "argument": "reply"})


class SlackTests(unittest.TestCase):
    def test_human_messages_in_joined_channels_get_threaded_replies(self):
        slack = module(self, "slack_agent")
        sent = []
        handler = slack.channel_handler(
            lambda text: f"Reply to {text}", lambda **payload: sent.append(payload)
        )
        event = {"type": "message", "user": "U_MEMBER", "channel": "C_TARGET",
                 "channel_type": "channel", "text": "Hello", "ts": "123.456", "thread_ts": "100.010"}
        handler({"event_id": "dm", "event": {**event, "channel": "D_DIRECT", "channel_type": "im"}})
        handler({"event_id": "bot", "event": {**event, "bot_id": "B1"}})
        handler({"event_id": "edit", "event": {**event, "subtype": "message_changed"}})
        handler({"event_id": "first", "event": event})
        handler({"event_id": "first", "event": event})
        handler({"event_id": "private", "event": {**event, "channel": "C_PRIVATE",
                                                    "channel_type": "group"}})
        self.assertEqual(sent, [{"channel": "C_TARGET", "thread_ts": "100.010",
                                "text": "Reply to Hello", "mrkdwn": False,
                                "unfurl_links": False, "unfurl_media": False},
                               {"channel": "C_PRIVATE", "thread_ts": "100.010",
                                "text": "Reply to Hello", "mrkdwn": False,
                                "unfurl_links": False, "unfurl_media": False}])


class BrowserTests(unittest.TestCase):
    def test_browser_refuses_internal_dns_and_unsafe_ports(self):
        browser = module(self, "browser")
        records = [(2, 1, 6, "", ("172.16.0.105", 443))]
        with patch("socket.getaddrinfo", return_value=records):
            with self.assertRaises(ValueError):
                browser.public_target("https://example.org/")
        with self.assertRaises(ValueError):
            browser.public_target("https://example.org:8006/")

    def test_redirect_checks_destination_before_next_request(self):
        browser = module(self, "browser")
        public = [(2, 1, 6, "", ("93.184.215.14", 443))]
        private = [(2, 1, 6, "", ("127.0.0.1", 443))]
        with patch("socket.getaddrinfo", side_effect=[public, private]):
            with patch.object(browser, "download", return_value=(302, "/next", b"")) as request:
                with self.assertRaises(ValueError):
                    browser.fetch_page("https://example.org/")
        self.assertEqual(request.call_count, 1)

    def test_concurrent_reads_share_one_chromium_launch_slot(self):
        browser = module(self, "browser")
        real_playwright = browser.sync_playwright
        first_running = Event()
        release_first = Event()
        second_requested = Event()
        second_launched = Event()

        @contextmanager
        def record_launch():
            if first_running.is_set():
                second_launched.set()
            else:
                first_running.set()
                if not release_first.wait(5):
                    raise TimeoutError("First render was not released")
            with real_playwright() as playwright:
                yield playwright

        def render_second():
            second_requested.set()
            return browser.render_page(b"<p>Second page</p>")

        with patch.object(browser, "sync_playwright", record_launch), ThreadPoolExecutor(2) as pool:
            first = pool.submit(browser.render_page, b"<p>First page</p>")
            try:
                self.assertTrue(first_running.wait(5))
                second = pool.submit(render_second)
                self.assertTrue(second_requested.wait(5))
                self.assertFalse(second_launched.wait(0.3), "A second Chromium started during the first render")
            finally:
                release_first.set()
            self.assertEqual(first.result(), "First page")
            self.assertEqual(second.result(), "Second page")

    def test_chromium_reads_visible_text_without_running_page_scripts(self):
        browser = module(self, "browser")
        html = b'<p>Visible content</p><p style="display:none">Hidden</p>' \
               b'<script>document.body.innerText="Changed"</script>'
        self.assertEqual(browser.render_page(html), "Visible content")


if __name__ == "__main__":
    unittest.main()
