"""Local Workbench server bootstrap and public module composition."""

import argparse
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

WORKBENCH = Path(__file__).resolve().parent
PROJECT = WORKBENCH.parent
if not __package__:
    sys.path.insert(0, str(PROJECT))

from alpha_research.state.paths import expand_path  # noqa: E402
from alpha_research.application.task_configuration import (  # noqa: E402
    initialize_research_config,
)
from workbench.http.handler import handler_for  # noqa: E402
from workbench.persistence.credentials import system_store  # noqa: E402
from alpha_research.observability import configure_logging, failure_detail, get_logger  # noqa: E402
from workbench.runtime_environment import workbench_environment  # noqa: E402

logger = get_logger("workbench.serve")


class WorkbenchServer(ThreadingHTTPServer):
    # Route changes load several lazy JS and CSS chunks in parallel.
    request_queue_size = 128

    def handle_error(self, request, client_address):
        logger.error("HTTP 请求处理异常 error=%s", failure_detail(sys.exc_info()[1]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, default=8765, choices=range(1, 65536), metavar="PORT"
    )
    parser.add_argument("--config")
    parser.add_argument("--registry")
    credentials = parser.add_mutually_exclusive_group()
    credentials.add_argument("--credentials-vault", action="store_true",
                             help="Verify login and save credentials in the system vault")
    credentials.add_argument(
        "--credentials-from-config",
        action="store_true",
        help="Use BRAIN_CREDENTIALS_FILE instead of browser credentials",
    )
    args = parser.parse_args()
    runtime_env, selected_nvm = workbench_environment(os.environ)
    os.environ.update(runtime_env)
    configure_logging()
    if selected_nvm is not None:
        logger.info("Workbench nvm Node selected version=%s", selected_nvm.parent.name)
    agent_args = []
    for name in ("config", "registry"):
        if value := getattr(args, name):
            agent_args.extend(["--" + name, str(expand_path(value).absolute())])
    try:
        initialize_research_config(agent_args)
        store = system_store(os.environ) if args.credentials_vault else None
        with WorkbenchServer(("127.0.0.1", args.port), handler_for(
                agent_args, args.port, credentials_from_config=args.credentials_from_config,
                credential_store=store)) as server:
            handler = server.RequestHandlerClass
            resources = handler.workspace_resources
            try:
                if not handler.login_required:
                    database = handler.default_database
                    database.reader.capacity()
                logger.info("工作台已启动 http://127.0.0.1:%s/", args.port)
                server.serve_forever()
            except KeyboardInterrupt:
                logger.info("收到工作台停止请求")
            finally:
                resources.close()
    except (OSError, ValueError, RuntimeError) as exc:
        logger.error("工作台启动失败，请检查 PostgreSQL 配置、连接权限及端口 error=%s", type(exc).__name__)
        sys.exit(1)
