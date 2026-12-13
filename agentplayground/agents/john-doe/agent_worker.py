import json
import os
import socket
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock, Timer, current_thread


class AgentWorker:
    """Keep one LangChain process for active requests and reclaim it during idle periods."""

    def __init__(self, idle_seconds=30):
        self._idle_seconds = idle_seconds
        self._directory = tempfile.TemporaryDirectory(prefix="john-worker-", dir="/tmp")
        self._socket_path = Path(self._directory.name) / "agent.sock"
        self._lock = Lock()
        self._process = None
        self._idle_timer = None
        self._active = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with self._lock:
            self._cancel_timer()
            self._stop()
        self._directory.cleanup()

    def _start(self):
        self._socket_path.unlink(missing_ok=True)
        env = {key: value for key, value in os.environ.items()
               if key not in {"SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"}}
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(self._socket_path))
            listener.listen()
            fd = listener.fileno()
            self._process = subprocess.Popen(
                [sys.executable, __file__, str(fd)], pass_fds=(fd,), env=env,
            )

    def _stop(self):
        process = self._process
        self._process = None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def _cancel_timer(self):
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _expire(self):
        with self._lock:
            if current_thread() is self._idle_timer:
                self._idle_timer = None
                self._stop()

    def __call__(self, question):
        with self._lock:
            self._cancel_timer()
            if self._process is None or self._process.poll() is not None:
                self._start()
            self._active += 1
        try:
            with socket.socket(socket.AF_UNIX) as connection:
                connection.connect(str(self._socket_path))
                connection.sendall(json.dumps(question).encode("utf-8"))
                connection.shutdown(socket.SHUT_WR)
                with connection.makefile("rb") as response_file:
                    response = json.load(response_file)
            if "error" in response:
                raise RuntimeError(f"Agent worker request failed ({response['error']})")
            return response["reply"]
        finally:
            with self._lock:
                self._active -= 1
                if self._active == 0:
                    self._idle_timer = Timer(self._idle_seconds, self._expire)
                    self._idle_timer.daemon = True
                    self._idle_timer.start()


def _serve(listener_fd):
    from agent import answer

    def respond(connection):
        with connection:
            try:
                with connection.makefile("rb") as request:
                    reply = answer(json.load(request))
                response = {"reply": reply}
            except Exception as error:
                response = {"error": type(error).__name__}
            connection.sendall(json.dumps(response).encode("utf-8"))

    with socket.socket(fileno=listener_fd) as listener, ThreadPoolExecutor(max_workers=2) as pool:
        while True:
            connection, _ = listener.accept()
            pool.submit(respond, connection)


if __name__ == "__main__":
    _serve(int(sys.argv[1]))
