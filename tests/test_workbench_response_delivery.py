"""DP-08/12. Fail sendall deterministically while exercising the real HTTP handler."""
from io import BytesIO
import logging
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from workbench.application.database_directory import DatabaseDirectory
from workbench.application.commands import WorkbenchCommands
from workbench.application.intelligence import WorkbenchIntelligence
from workbench.http.handler import handler_for, logger


class ResponseDeliveryTests(TestCase):
    url = "/api/data-profiles/structure?kind=categories&region=USA&delay=1&universe=TOP3000&q=private-query"

    def setUp(self):
        self.handler = handler_for([], 8765, credentials_from_config=True)
        workspace = self.handler.workspace_resources
        self.addCleanup(workspace.close)
        self.enterContext(patch.object(DatabaseDirectory, "intelligence",
                                       return_value=WorkbenchIntelligence(Mock(), Mock())))
        self.enterContext(patch.object(workspace, "configured_credentials_available", return_value=True))
        self.read = self.enterContext(patch.object(WorkbenchIntelligence, "category_structure",
                                                   return_value={"items": []}))

    def request(self, *, method="GET", url=None, fail_at=None, error=ConnectionAbortedError):
        raw = (f"{method} {url or self.url} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n"
               f"X-Expected-Workspace: {self.handler.bound_revision(None)}\r\n"
               "Origin: http://127.0.0.1:8765\r\nCookie: test=private-cookie\r\n"
               "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
        writes = []

        def sendall(data):
            writes.append(bytes(data))
            if len(writes) == fail_at:
                raise error("private-socket-detail")

        connection = SimpleNamespace(makefile=lambda *_: BytesIO(raw.encode()), sendall=sendall, settimeout=Mock())
        with self.assertLogs(logger, level="DEBUG") as logs:
            handler = self.handler(connection, ("127.0.0.1", 43210), object())
        self.assertTrue(handler.close_connection)
        self.assertNotIn("private-", " ".join(logs.output))
        return writes, logs.records

    def test_disconnect_during_headers_or_body_never_sends_another_response(self):
        for error in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            for index in (1, 2):
                with self.subTest(error=error, index=index):
                    self.read.reset_mock()
                    writes, logs = self.request(fail_at=index, error=error)
                    self.read.assert_called_once()
                    self.assertEqual(len(writes), index)
                    self.assertIn(b"200 OK", writes[0])
                    self.assertEqual([r.levelno for r in logs], [logging.DEBUG])
                    self.assertIn("route=/api/data-profiles/structure intended_code=200", logs[0].getMessage())
                    self.assertIn(error.__name__, logs[0].getMessage())
        writes, logs = self.request()
        self.assertEqual(len(writes), 2)
        self.assertEqual([r.levelno for r in logs], [logging.INFO])
        self.assertIn("status=200", logs[0].getMessage())

    def test_upstream_abort_still_reports_service_failure(self):
        self.read.side_effect = ConnectionAbortedError("private-upstream-detail")
        writes, logs = self.request()
        self.assertIn(b"503 Service Unavailable", writes[0])
        self.assertEqual(len(writes), 2)
        self.assertTrue(any("HTTP 操作失败" in r.getMessage() for r in logs))
        self.assertTrue(all(r.levelno == logging.ERROR for r in logs))

    def test_unexpected_output_error_remains_visible(self):
        writes, logs = self.request(fail_at=2, error=OSError)
        self.assertEqual(len(writes), 2)
        self.assertEqual([r.levelno for r in logs], [logging.ERROR])
        self.assertIn("响应写入失败", logs[0].getMessage())

    def test_lost_write_acknowledgement_warns_without_repeating_command(self):
        with patch.object(WorkbenchCommands, "execute", return_value=(202, {"task_id": "fixture"})) as action:
            writes, logs = self.request(method="POST", url="/api/intelligence/tasks", fail_at=2)
        action.assert_called_once()
        self.assertEqual(len(writes), 2)
        self.assertEqual([r.levelno for r in logs], [logging.WARNING])
        self.assertIn("intended_code=202", logs[0].getMessage())

    def test_protocol_errors_and_redirects_use_the_same_boundary(self):
        for url, code in (("/vue/", 308), ("/private-unknown", 404)):
            with self.subTest(url=url):
                writes, logs = self.request(url=url, fail_at=1)
                self.assertEqual(len(writes), 1)
                self.assertTrue(all(r.levelno == logging.DEBUG for r in logs))
                self.assertIn(f"intended_code={code}", logs[-1].getMessage())
