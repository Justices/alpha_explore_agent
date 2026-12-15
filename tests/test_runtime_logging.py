"""Offline logging transport and protocol regression tests."""

from contextlib import redirect_stdout
import io
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
import unittest
from unittest.mock import patch

from alpha_research.observability import (
    configure_logging, forward_child_record, get_logger, log_context, WIRE_PREFIX, bind_log_context,
)
from alpha_research.integrations.process.log_stream import child_log_stream
from alpha_research.progress import write_progress


class RuntimeLoggingTests(unittest.TestCase):
    def setUp(self):
        self.root_logger = logging.getLogger("alpha_runtime")
        self.old_handlers = self.root_logger.handlers[:]
        self.old_level = self.root_logger.level
        self.root_logger.handlers = []
        self.console = io.StringIO()
        configure_logging(stream=self.console, level="INFO")

    def tearDown(self):
        for handler in self.root_logger.handlers[:]:
            self.root_logger.removeHandler(handler)
            handler.close()
        self.root_logger.handlers = self.old_handlers
        self.root_logger.setLevel(self.old_level)

    def test_context_progress_file_and_stdout_protocol(self):
        with TemporaryDirectory() as directory:
            progress = Path(directory).resolve() / "progress.jsonl"
            logfile = Path(directory).resolve() / "runtime" / "workbench.log"
            configure_logging(stream=self.console, log_path=logfile, level="INFO")
            output = io.StringIO()
            with redirect_stdout(output), log_context(task_id="a"*32, launch_id="b"*32, workflow="regular"):
                write_progress("正在执行字段诊断", path=progress)
                print(json.dumps({"status": "ok"}))
            self.assertEqual(json.loads(output.getvalue()), {"status": "ok"})
            self.assertIn("正在执行字段诊断", self.console.getvalue())
            self.assertIn("task=" + "a"*32, logfile.read_text(encoding="utf-8"))
            self.assertIn("workflow=regular", self.console.getvalue())
            self.assertEqual(set(json.loads(progress.read_text(encoding="utf-8"))), {"time", "message"})
            # Close the rotating file before TemporaryDirectory removes it on Windows.
            configure_logging(stream=self.console, level="INFO")

    def test_worker_inherits_only_logging_context(self):
        from contextvars import ContextVar
        other = ContextVar("unrelated_research_context", default="worker-default")
        token = other.set("caller-value")
        seen = []
        try:
            with log_context(task_id="c"*32, workflow="regular"):
                def worker():
                    seen.append(other.get())
                    get_logger("alpha_research.test").info("worker-log")
                thread = Thread(target=bind_log_context(worker))
                thread.start()
                thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(seen, ["worker-default"])
            self.assertIn("task=" + "c"*32, self.console.getvalue())
            self.assertIn("worker-log", self.console.getvalue())
        finally:
            other.reset(token)

    def test_concurrent_child_streams_never_mix_task_context(self):
        barrier = Barrier(2)
        errors = []
        def run(task_id, launch_id, marker):
            try:
                with child_log_stream(task_id=task_id, launch_id=launch_id, workflow="regular") as writer:
                    barrier.wait(timeout=3)
                    row = {"level": "INFO", "module": "alpha_research.test",
                           "message": marker, "pid": 123, "thread": "worker"}
                    for _ in range(20):
                        writer.write((WIRE_PREFIX + json.dumps(row) + "\n").encode("ascii"))
            except Exception as exc:
                errors.append(exc)
        threads = [Thread(target=run, args=(task * 32, launch * 32, marker))
                   for task, launch, marker in (("a", "b", "task-one"), ("c", "d", "task-two"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        for task, launch, marker in (("a", "b", "task-one"), ("c", "d", "task-two")):
            lines = [line for line in self.console.getvalue().splitlines() if marker in line]
            self.assertEqual(len(lines), 20)
            self.assertTrue(all("task=" + task * 32 in line and
                                "launch=" + launch * 32 in line for line in lines))

    def test_rotation_reconfiguration_and_file_failure(self):
        from logging.handlers import RotatingFileHandler
        with TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "runtime.log"
            try:
                configure_logging(stream=self.console, log_path=path, level="INFO")
                configure_logging(stream=self.console, log_path=path, level="INFO")
                handlers = [h for h in self.root_logger.handlers if isinstance(h, RotatingFileHandler)]
                self.assertEqual(len(handlers), 1)
                handlers[0].maxBytes = 600
                handlers[0].backupCount = 2
                logger = get_logger("alpha_research.test")
                for index in range(12):
                    logger.info("rotation-marker-%s %s", index, "x" * 300)
                self.assertEqual(len(list(path.parent.glob("runtime.log.*"))), 2)
                self.assertIn("rotation-marker-11", path.read_text(encoding="utf-8"))
                self.assertEqual(self.console.getvalue().count("rotation-marker-11"), 1)
                # A directory cannot be opened as a log file.
                configure_logging(stream=self.console, log_path=path.parent, level="INFO")
                logger.info("console-still-works")
                self.assertIn("console-still-works", self.console.getvalue())
            finally:
                configure_logging(stream=self.console, level="INFO")

    def test_malformed_frame_cannot_stop_reader(self):
        with child_log_stream(task_id="a"*32, launch_id="b"*32, workflow="regular") as writer:
            writer.write((WIRE_PREFIX + "[" * 2000 + "]" * 2000 + "\n").encode("ascii"))
            row = {"level": "INFO", "module": "alpha_research.test",
                   "message": "after-invalid-frame", "pid": 123, "thread": "worker"}
            writer.write((WIRE_PREFIX + json.dumps(row) + "\n").encode("ascii"))
        self.assertIn("after-invalid-frame", self.console.getvalue())

    def test_redaction_and_safe_exception(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "offline-secret-fixture"}):
            logger = get_logger("alpha_research.test")
            logger.info("credential=offline-secret-fixture password=veryprivate")
            try:
                raise ValueError("raw-exception-secret")
            except ValueError:
                logger.exception("controlled failure")
        text = self.console.getvalue()
        self.assertNotIn("offline-secret-fixture", text)
        self.assertNotIn("veryprivate", text)
        self.assertNotIn("raw-exception-secret", text)
        self.assertIn("ValueError", text)

    def test_child_stream_is_live_and_does_not_echo_raw_stderr(self):
        received = Event()
        console = self.console

        class ObservedConsole:
            def write(self, value):
                console.write(value)
                if "实时子进程日志" in value:
                    received.set()
            def flush(self):
                console.flush()

        configure_logging(stream=ObservedConsole(), level="INFO")
        row = {"level":"INFO", "module":"alpha_research.test",
               "message":"实时子进程日志", "pid":123, "thread":"worker"}
        with child_log_stream(task_id="a"*32, launch_id="b"*32, workflow="super") as writer:
            writer.write((WIRE_PREFIX + json.dumps(row) + "\n").encode("ascii"))
            self.assertTrue(received.wait(3), "log must arrive before writer closes")
            writer.write(b"password=raw-child-secret\n\xbb\xff\n")
            writer.write(b"x" * 70000 + b"\n")
        text = self.console.getvalue()
        self.assertIn("实时子进程日志", text)
        self.assertIn("pid=123", text)
        self.assertIn("workflow=super", text)
        self.assertNotIn("raw-child-secret", text)
        self.assertIn("lines=3", text)
        self.assertFalse(forward_child_record(b"not a frame", task_id="a", launch_id="b", workflow="regular"))

    def test_real_child_uses_stderr_and_keeps_json_stdout(self):
        script = ("import json,os; from alpha_research.observability import configure_logging,get_logger; "
                  "configure_logging(wire=True,level='INFO'); get_logger('alpha_research.test').info('real-child-log'); "
                  "os.write(2,b'raw-child-secret\\n'); print(json.dumps({'status':'ok'}))")
        with child_log_stream(task_id="a"*32, launch_id="b"*32, workflow="regular") as writer:
            result = subprocess.run([sys.executable, "-X", "utf8", "-c", script],
                                    stdout=subprocess.PIPE, stderr=writer, check=True, timeout=15)
        self.assertEqual(json.loads(result.stdout), {"status":"ok"})
        self.assertIn("real-child-log", self.console.getvalue())
        self.assertNotIn("raw-child-secret", self.console.getvalue())


if __name__ == "__main__":
    unittest.main()
