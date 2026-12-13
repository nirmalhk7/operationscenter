import importlib.util
import os
import shutil
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class WorkerTests(unittest.TestCase):
    def test_agent_loads_on_demand_serves_two_requests_and_exits_after_idle(self):
        source = Path(__file__).resolve().parents[1] / "agent_worker.py"
        self.assertTrue(source.is_file(), "Missing on-demand agent worker")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            implementation = root / source.name
            shutil.copyfile(source, implementation)
            (root / "agent.py").write_text(
                "import os\n"
                "from pathlib import Path\n"
                "from threading import Barrier\n"
                "Path(__file__).with_name('loaded').touch()\n"
                "barrier = Barrier(2)\n"
                "def answer(question):\n"
                "    if question.startswith('parallel'): barrier.wait(5)\n"
                "    return f'{os.getpid()} {question}'\n"
            )
            spec = importlib.util.spec_from_file_location("test_agent_worker", implementation)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with module.AgentWorker(idle_seconds=0.15) as worker, ThreadPoolExecutor(2) as pool:
                self.assertFalse((root / "loaded").exists())
                first = pool.submit(worker, "parallel one")
                second = pool.submit(worker, "parallel two")
                pid, text = first.result(timeout=8).split(" ", 1)
                self.assertEqual(text, "parallel one")
                self.assertEqual(second.result(timeout=8), f"{pid} parallel two")
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try:
                        os.kill(int(pid), 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.05)
                else:
                    self.fail("Agent worker kept its process after the idle period")
                self.assertNotEqual(worker("after idle"), f"{pid} after idle")
