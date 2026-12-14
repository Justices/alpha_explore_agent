"""Disposable real Workbench HTTP server for Playwright integration tests.

The server binds only to loopback and owns a TemporaryDirectory state root.
No credentials, model calls, BRAIN sessions, or platform writes are configured.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import signal
import sys

PROJECT=Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0,str(PROJECT))

from alpha_research.application.task_configuration import initialize_research_config
from alpha_research.state.writer_lock import SingleWriterLock
from workbench.http.handler import handler_for
from workbench.serve import WorkbenchServer

PORT=18765

def main():
    stopped=Event()
    def request_stop(_signum,_frame):
        stopped.set()
    signal.signal(signal.SIGTERM,request_stop)
    signal.signal(signal.SIGINT,request_stop)

    with TemporaryDirectory(prefix='alpha-workbench-e2e-') as directory:
        root=Path(directory).resolve()
        arguments=['--state-root',str(root)]
        service_lock=root/'state'/'workbench-service.lock'
        with SingleWriterLock(service_lock):
            initialize_research_config(arguments,root)
            server=WorkbenchServer(('127.0.0.1',PORT),handler_for(arguments,PORT))
            thread=Thread(target=server.serve_forever,kwargs={'poll_interval':0.2},daemon=True)
            thread.start()
            try:
                stopped.wait()
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.RequestHandlerClass.workspace_resources.close()
                server.server_close()

if __name__=='__main__':
    main()
