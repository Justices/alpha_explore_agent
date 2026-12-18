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
from alpha_research.state.store import atomic_write_json
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.orchestration.tasks.repository import TaskRepository
from workbench.http.handler import handler_for
from workbench.serve import WorkbenchServer

PORT=18765

def seed_confirmed_task(root):
    """One interrupted Campaign confirmed before launch-bound acknowledgements existed."""
    tasks = TaskRepository(root)
    task, launch, campaign = "a" * 32, "b" * 32, "c" * 32
    tasks.save({"task_id": task, "launch_id": launch, "workflow": "regular", "active_workflow": "regular",
                "research_contract_version": RESEARCH_CONTRACT_VERSION, "status": "execution_unknown",
                "stop_requested": True, "created_at": "2026-12-18T00:00:00+00:00",
                "exit_acknowledged_at": "2026-12-18T01:00:00+00:00", "slots": 1,
                "campaign_id": campaign, "args": ["run-campaign", "--dataset=disposable_fixture"]})
    manifest, _, _ = tasks.launch_paths(task, launch)
    atomic_write_json(manifest, {"schema_version": 1, "task_id": task, "launch_id": launch,
                                 "status": "superseded", "started_at": "2026-12-18T00:00:00+00:00"})
    workspace = tasks.workspace(task)
    atomic_write_json(workspace / "state/research_v1_1/campaign_runs" / (campaign + ".json"), {
        "campaign_id": campaign, "status": "unresolved", "research_contract_version": RESEARCH_CONTRACT_VERSION,
        "request": {"dataset_ids": ["disposable_fixture"]}, "items": [], "completed": [],
        "budget": {"used": {"batches": 0}, "limits": {"batches": 1}}})

def seed_queued_plan(root):
    TaskRepository(root).save({
        "task_id": "d" * 32, "launch_id": "e" * 32, "workflow": "super_plan",
        "task_name": "待执行预检", "args": ["plan-super"], "status": "queued",
        "created_at": "2026-12-18T02:00:00+00:00", "slots": 1})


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
            seed_confirmed_task(root)
            seed_queued_plan(root)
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
