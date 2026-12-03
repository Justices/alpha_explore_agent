"""Local Workbench server bootstrap and public module composition."""
import argparse
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

WORKBENCH = Path(__file__).resolve().parent
PROJECT = WORKBENCH.parent
if not __package__:
    sys.path.insert(0, str(PROJECT))

from alpha_research.state.paths import default_state_root, expand_path
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.application.task_configuration import (
    initialize_research_config,
)
from workbench.http.handler import handler_for


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, choices=range(1, 65536),
                        metavar="PORT")
    parser.add_argument("--state-root")
    parser.add_argument("--config")
    parser.add_argument("--registry")
    parser.add_argument("--credentials-from-config", action="store_true",
                        help="Use BRAIN_CREDENTIALS_FILE instead of browser credentials")
    parser.add_argument("--parallel", action="store_true", help="Enable isolated multi-task research and one shared BRAIN runtime")
    args = parser.parse_args()
    if args.parallel and not args.credentials_from_config:
        parser.error("--parallel requires --credentials-from-config")
    state_root = (expand_path(args.state_root).resolve()
                  if args.state_root else default_state_root())
    # Resolve arguments against the invoking directory before spawning a child
    # whose working directory is PROJECT. Do not dereference config symlinks.
    agent_args = ["--state-root", str(state_root)]
    for name in ("config", "registry"):
        if value := getattr(args, name):
            agent_args.extend(["--" + name, str(expand_path(value).absolute())])
    # One workbench process per state root, regardless of listening port.
    # Do not acquire agent.lock here: the child CLI owns that lock.
    service_lock = state_root / "state" / "workbench-service.lock"
    try:
        if service_lock.parent.is_symlink() or service_lock.is_symlink():
            raise ValueError("工作台服务锁路径不能是符号链接")
        with SingleWriterLock(service_lock):
            initialize_research_config(agent_args, state_root)
            from contextlib import nullcontext
            from alpha_research.integrations.brain.service import running_service
            runtime_context = running_service(state_root) if args.parallel else nullcontext(None)
            with runtime_context as runtime, ThreadingHTTPServer(("127.0.0.1", args.port),
                                     handler_for(agent_args, args.port,
                                         credentials_from_config=args.credentials_from_config,
                                         runtime_transport=runtime)) as server:
                print(f"Open http://127.0.0.1:{args.port}/", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    if server.RequestHandlerClass.parallel_manager is not None:
                        server.RequestHandlerClass.parallel_manager.supervisor.close()
    except (WriterLockError, OSError, ValueError) as exc:
        detail = str(exc) if type(exc) is ValueError else type(exc).__name__
        print(f"工作台无法启动：{detail}；请检查端口、状态目录、研究配置及已有服务进程",
              file=sys.stderr)
        sys.exit(1)

