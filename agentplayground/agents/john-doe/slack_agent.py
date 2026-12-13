import logging
import os
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from agent_worker import AgentWorker

LOGGER = logging.getLogger(__name__)


def channel_handler(respond, post):
    recent = OrderedDict()
    lock = Lock()

    def handle(body):
        event = body.get("event", {})
        text = event.get("text", "").strip()
        if (event.get("type") != "message" or event.get("channel_type") not in {"channel", "group"}
                or event.get("subtype") not in {None, "thread_broadcast", "file_share"}
                or event.get("bot_id") or not event.get("user") or not text):
            return
        event_id = body["event_id"]
        with lock:
            if event_id in recent:
                return
            recent[event_id] = None
            if len(recent) > 4096:
                recent.popitem(last=False)
        try:
            reply = respond(text[:12000]).strip() or "I couldn't generate a reply."
        except Exception as error:
            LOGGER.warning("Agent response failed (%s)", type(error).__name__)
            reply = "I couldn't generate a reply. Check the agent service and Codex sign-in."
        post(channel=event["channel"], thread_ts=event.get("thread_ts") or event["ts"],
             text=reply[:3900], mrkdwn=False, unfurl_links=False, unfurl_media=False)

    return handle


def main():
    logging.basicConfig(level=logging.INFO)
    with AgentWorker() as agent, ThreadPoolExecutor(max_workers=2) as workers:
        app = App(token=os.environ["SLACK_BOT_TOKEN"], listener_executor=workers)
        respond = channel_handler(agent, app.client.chat_postMessage)

        @app.event("message")
        def on_message(body):
            respond(body)

        SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start()


if __name__ == "__main__":
    main()
