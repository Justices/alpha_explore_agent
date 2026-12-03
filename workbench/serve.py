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
    parser.add_argument(
        "--port", type=int, default=8765, choices=range(1, 65536), metavar="PORT"
    )
    parser.add_argument("--state-root")
    parser.add_argument("--config")
    parser.add_argument("--registry")
    parser.add_argument(
        "--credentials-from-config",
        action="store_true",
        help="Use BRAIN_CREDENTIALS_FILE instead of browser credentials",
    )
    args = parser.parse_args()
    state_root = (
        expand_path(args.state_root).resolve()
        if args.state_root
        else default_state_root()
    )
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
            with ThreadingHTTPServer(
                ("127.0.0.1", args.port),
                handler_for(
                    agent_args,
                    args.port,
                    credentials_from_config=args.credentials_from_config,
                ),
            ) as server:
                try:
                    if args.credentials_from_config:
                        server.RequestHandlerClass.workspace_resources.open()
                    print(f"Open http://127.0.0.1:{args.port}/", flush=True)
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    server.RequestHandlerClass.workspace_resources.close()
    except (WriterLockError, OSError, ValueError) as exc:
        detail = str(exc) if type(exc) is ValueError else type(exc).__name__
        print(
            f"工作台无法启动：{detail}；请检查端口、状态目录、研究配置及已有服务进程",
            file=sys.stderr,
        )
        sys.exit(1)
