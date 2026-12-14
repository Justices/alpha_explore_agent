"""Gateway (C3, AGENT_DESIGN.md §4): the single client of the driver
process. Enforces the command whitelist client-side and the RA-Gate
precondition for correlation checks before anything reaches the driver.
"""

import json
import os
import subprocess
import socket
import sys
import time
from alpha_research.observability import get_logger
from threading import RLock
from pathlib import Path
from alpha_research.progress import write_progress

from alpha_research.qualification.gates import (
    assert_correlation_allowed,
    local_self_correlation_state,
    ra_correlation_check_state,
)
from alpha_research.integrations.brain.guarded_protocol import (
    GUARDED_ORCHESTRATION_READS,
    GUARDED_FORBIDDEN_CLAIMS,
    READONLY_PROBE_COMMANDS,
    guarded_request_allowed,
)
from alpha_research.integrations.brain.runtime.qualification_jobs import (
    QUALIFICATION_READ_OPERATIONS, QUALIFICATION_JOB_COMMANDS,
    BEGIN_QUALIFICATION_READ, COLLECT_QUALIFICATION_READ,
)
from alpha_research.integrations.brain.catalog_contract import (
    research_catalog_request_allowed,
)
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_COMMANDS,
    CATALOG_FAILURE_CODES,
    CATALOG_FAILURE_STAGES,
    CATALOG_DRIVER_PHASES,
)

WHITELIST = {
    "check_simulation_cache",
    "readonly_probe_datasets",
    "sync_backtest_cache",
    "tag_alpha",
    "get_platform_setting_options",
    "get_simulation_settings_schema",
    "get_datasets",
    "get_dataset_details",
    "get_datafields",
    "get_operators",
    "validate_simulation_settings",
    "simulate_batch",
    "simulate_canary_once",
    "simulate_super",
    "resume_simulation_batch",
    "simulation_slots",
    "research_memory_identity",
    "get_pinned_field_evidence",
    "research_knowledge_identity",
    "enqueue_regular_batch",
    "enqueue_simulation_resume",
    "collect_simulation_job",
    "audit_alphas",
    "check_local_self_correlation",
    "get_alpha_details",
    "get_alpha_pnl",
    "get_alpha_yearly_stats",
    "check_correlation",
    "get_user_alphas",
}
READ_ONLY_COMMANDS = {
    "check_simulation_cache",
    "get_platform_setting_options",
    "get_simulation_settings_schema",
    "get_datasets",
    "get_dataset_details",
    "get_datafields",
    "get_operators",
    "validate_simulation_settings",
    "get_alpha_details",
    "get_alpha_pnl",
    "check_local_self_correlation",
    "get_alpha_yearly_stats",
    "check_correlation",
    "get_user_alphas",
    "audit_alphas",
}


# Strict probe actions: no state-changing research commands, even if the
# broader Gateway whitelist grows over time.
# Orchestration production mode defaults to a minimal *positive* read
# allowlist. Future commands cannot silently become authorized writes.
class GatewayError(RuntimeError):
    def __init__(
        self, message, *, code=None, stage=None, kind=None, phase=None, source=None
    ):
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.kind = kind
        self.phase = phase
        self.source = source


class Gateway:
    def __init__(
        self,
        driver_path: Path = None,
        alpha_lookup=None,
        *,
        credentials=None,
        read_only=False,
        orchestration_guarded=False,
        research_catalog_scope=None,
        research_catalog_source_alpha_id=None,
        environ=None,
    ):
        """alpha_lookup: callable(alpha_id) -> alpha state dict, used for
        the correlation precondition check (design §3.3, second layer)."""
        if type(read_only) is not bool or type(orchestration_guarded) is not bool:
            raise GatewayError("Gateway execution modes require explicit booleans")
        self.environ = dict(os.environ if environ is None else environ)
        self._custom_driver = driver_path is not None
        self.driver_path = driver_path or (Path(__file__).resolve().parents[2] / "application" / "brain_driver.py")
        self.alpha_lookup = alpha_lookup
        self._audit_evidence = {}
        self._credentials = credentials
        self.read_only = read_only
        # Controlled orchestration uses this explicit admission boundary.
        # Ordinary research follows its own full task admission.
        # No trusted live admission consumer exists yet: guarded mutating
        # commands are always refused, even if a caller fabricates params.
        self.orchestration_guarded = orchestration_guarded
        # Exact research-only profile is separate from ordinary research and
        # the narrow read_only probe. It is NOT a grant or live enablement.
        self.research_catalog_scope = research_catalog_scope
        self.research_catalog_source_alpha_id = research_catalog_source_alpha_id
        if research_catalog_scope is not None:
            if read_only or orchestration_guarded:
                raise GatewayError(
                    "research catalog profile cannot combine Gateway modes"
                )
            if not research_catalog_request_allowed(
                "get_datasets", research_catalog_scope, research_catalog_scope
            ):
                raise GatewayError("research catalog requires exact pinned scope")
        elif research_catalog_source_alpha_id is not None:
            raise GatewayError("research catalog source Alpha needs pinned scope")
        self.proc = None
        self.auth_info = None
        self._socket = None
        self._stream = None
        self._transport_lock = RLock()
        # Serial qualification ownership, not the shared frame transport.
        # Simulation dispatch/collection can proceed while this lock is held.
        self._qualification_lock = RLock()

    @property
    def supports_deferred_simulations(self):
        return (
            not self.read_only
            and not self.orchestration_guarded
            and self.research_catalog_scope is None
        )

    def start(self) -> dict:
        # A second start must never abandon a running BRAIN session/child.
        if self.proc is not None or self._socket is not None:
            raise GatewayError("BRAIN driver already started; shut it down first")
        if self.research_catalog_scope is not None:
            # No independent remote consumption/session attestation exists.
            # A local key file or claim cannot permit subprocess startup.
            raise GatewayError(
                "research Catalog requires independent grant consumer; live disabled"
            )
        endpoint = self.environ.get("ALPHA_BRAIN_RUNTIME_ENDPOINT")
        if not self._custom_driver:
            from alpha_research.state.paths import default_state_root
            from alpha_research.state.task_workspace import task_identity

            state = Path(
                self.environ.get(
                    "NASTU_QUANT_STATE_DIR", default_state_root() / "state"
                )
            ).resolve()
            from alpha_research.state.workspaces import admitted_identity

            identity = admitted_identity(state.parent, self.environ) or task_identity(
                state.parent
            )
            if identity and not endpoint:
                raise GatewayError("managed task requires shared BRAIN runtime")
            if not endpoint:
                discovered = state / "brain-runtime.json"
                if discovered.exists() or discovered.is_symlink():
                    endpoint = str(discovered)
        if endpoint:
            if self._credentials is not None:
                raise GatewayError(
                    "shared runtime owns credentials; per-task credentials forbidden"
                )
            return self._connect_shared(endpoint)
        env = dict(self.environ)
        command = [sys.executable, str(self.driver_path)]
        if self.read_only:
            command.append("--read-only")
        if self.orchestration_guarded:
            command.append("--orchestration-guarded")
        if self._credentials is not None:
            command.append("--brain-credentials-stdin")
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        try:
            if self._credentials is not None:
                # Credentials never appear in the CLI or process environment.
                # Discard the original object after handing it to the child.
                credential_line = json.dumps(self._credentials)
                self._credentials = None
                self.proc.stdin.write(credential_line + "\n")
                self.proc.stdin.flush()
                del credential_line
            self.auth_info = self._read_response()
            if not isinstance(self.auth_info, dict) or not self.auth_info.get("ok"):
                raise GatewayError("platform runtime did not become ready")
            return self.auth_info
        except Exception as exc:
            # Never retain a failed child process holding a credential/session
            # and never relay raw driver responses into agent logs.
            self._stop_driver()
            raise GatewayError(
                "platform runtime unavailable; authentication or session initialization failed"
            ) from exc

    def _connect_shared(self, endpoint):
        try:
            from alpha_research.state.paths import default_state_root
            from alpha_research.state.workspaces import WorkspaceRegistry

            state = Path(
                self.environ.get(
                    "NASTU_QUANT_STATE_DIR", default_state_root() / "state"
                )
            ).resolve()
            task_id = self.environ.get("ALPHA_RESEARCH_TASK_ID")
            parent = Path(
                self.environ.get("ALPHA_BRAIN_SHARED_ROOT", str(state.parent))
            ).resolve()
            if (
                task_id
                and WorkspaceRegistry(parent).load(task_id).root / "state" != state
            ):
                raise ValueError("task workspace mismatch")
            if not task_id and parent / "state" != state:
                raise ValueError("runtime workspace mismatch")
            expected = parent / "state" / "brain-runtime.json"
            path = Path(endpoint)
            if path.is_symlink() or path.resolve() != expected:
                raise ValueError("unexpected runtime endpoint")
            info = json.loads(path.read_text(encoding="utf-8"))
            if info.get("protocol") != 2 or not isinstance(info.get("runtime_id"), str):
                raise ValueError("unsupported shared runtime endpoint")
            if type(info.get("port")) is not int or not 1 <= info["port"] <= 65535:
                raise ValueError("invalid runtime port")
            if not isinstance(info.get("token"), str) or len(info["token"]) < 32:
                raise ValueError("invalid runtime token")
            self._socket = socket.create_connection(
                ("127.0.0.1", info["port"]), timeout=10
            )
            self._stream = self._socket.makefile("rwb")
            mode = (
                "read_only"
                if self.read_only
                else "guarded"
                if self.orchestration_guarded
                else "regular"
            )
            slots = int(self.environ.get("ALPHA_SIMULATION_SLOTS", "1"))
            self._socket.settimeout(1230)
            self.auth_info = self._send(
                {
                    "token": info["token"],
                    "mode": mode,
                    "task_id": task_id,
                    "slots": slots,
                    "launch_id": self.environ.get("ALPHA_RESEARCH_TASK_LAUNCH_ID"),
                    "runtime_id": info["runtime_id"],
                }
            )
            if not self.auth_info.get("ok"):
                raise ValueError("runtime admission failed")
            self._socket.settimeout(None)
            return self.auth_info
        except Exception as exc:
            self._close_shared()
            raise GatewayError(
                "shared BRAIN runtime unavailable; no private fallback"
            ) from exc

    def _close_shared(self):
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        self.auth_info = None

    def _stop_driver(self):
        proc = self.proc
        self.proc = None
        self.auth_info = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        finally:
            for stream in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        # The child is already stopped; a broken pipe on
                        # close must not mask the original driver failure.
                        pass

    def _read_response(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise GatewayError("driver closed stdout unexpectedly")
        return json.loads(line)

    def _send(self, payload: dict) -> dict:
        waiting = time.monotonic()
        with self._transport_lock:
            entered = time.monotonic()
            try:
                return self._send_locked(payload)
            finally:
                command = payload.get("cmd")
                get_logger(__name__).debug(
                    "gateway_rpc command=%s lock_wait_ms=%.3f rpc_ms=%.3f",
                    command if isinstance(command, str) and command in WHITELIST | QUALIFICATION_JOB_COMMANDS else "OTHER",
                    (entered - waiting) * 1000, (time.monotonic() - entered) * 1000)

    def _qualification_job_enabled(self, command, params):
        return (command in QUALIFICATION_READ_OPERATIONS
                and self._stream is not None and self.supports_deferred_simulations
                and isinstance(self.auth_info, dict)
                and self.auth_info.get("qualification_read_jobs_v1") is True
                and all(isinstance(params.get(key), str) and params[key]
                        for key in ("case_key", "run_id")))

    def _send_qualification_read(self, command, params):
        """Release the frame lock between short, nonblocking job polls.

        The original call's client-side gate has already run. The same
        admitted connection executes the exact operation in its own lane;
        no new session, read-only/guarded authority or auto-replay.
        """
        with self._qualification_lock:
            if not self._qualification_job_enabled(command, params):
                raise GatewayError("qualification runtime disconnected; no automatic replay")
            response = self._send({"cmd": BEGIN_QUALIFICATION_READ,
                                   "operation": command, "params": params})
            if response.get("ok") is not True:
                return response
            submitted = response.get("result")
            if (not isinstance(submitted, dict) or submitted.get("status") != "SUBMITTED"
                    or not isinstance(submitted.get("job_id"), str)
                    or len(submitted["job_id"]) != 32
                    or any(c not in "0123456789abcdef" for c in submitted["job_id"])):
                raise GatewayError("qualification job receipt unavailable; no automatic replay")
            job_id = submitted["job_id"]
            started = time.monotonic()
            polls = 0
            while True:
                if self._stream is None:
                    raise GatewayError("qualification runtime disconnected; no automatic replay")
                response = self._send({"cmd": COLLECT_QUALIFICATION_READ, "job_id": job_id,
                                       "wait_seconds": 0.025})
                polls += 1
                if response.get("ok") is not True:
                    return response
                result = response.get("result")
                if not isinstance(result, dict) or result.get("job_id") != job_id:
                    raise GatewayError("qualification job identity mismatch; no automatic replay")
                if result.get("status") == "COMPLETE" and "result" in result:
                    get_logger(__name__).debug(
                        "qualification_rpc command=%s polls=%s elapsed_ms=%.3f",
                        command, polls, (time.monotonic() - started) * 1000)
                    return {"ok": True, "result": result["result"]}
                if result.get("status") != "PENDING":
                    raise GatewayError("qualification job status unavailable; no automatic replay")
                # Sleep outside _transport_lock; the dispatcher can use its
                # existing simulation RPCs and maintain slot ownership.
                time.sleep(0.025)

    def _send_locked(self, payload: dict) -> dict:
        if self._stream is not None:
            try:
                self._stream.write(
                    json.dumps(payload, ensure_ascii=True).encode() + b"\n"
                )
                self._stream.flush()
                line = self._stream.readline(32 * 1024 * 1024 + 1)
                if not line or len(line) > 32 * 1024 * 1024 or not line.endswith(b"\n"):
                    raise ValueError("invalid runtime response")
                return json.loads(line)
            except (OSError, ValueError) as exc:
                self._close_shared()
                raise GatewayError(
                    "shared runtime response unavailable; never automatically replay"
                ) from exc
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        return self._read_response()

    def set_audit_evidence(self, details, self_corr_max, local_self=None):
        alpha_id = details.get("id")
        if (
            not isinstance(alpha_id, str)
            or not alpha_id
            or ra_correlation_check_state(details) != "pass"
        ):
            raise GatewayError("terminal RA evidence is required for the audit")
        self._audit_evidence[alpha_id] = {
            "state": "RA_PASSED",
            "ra_readable": True,
            "ra_fail_count": 0,
            "self_corr_max": self_corr_max,
            "local_self": local_self,
        }

    def clear_audit_evidence(self, alpha_id):
        self._audit_evidence.pop(alpha_id, None)

    def check_simulation_cache(self, **params):
        return self.call("check_simulation_cache", **params)

    def research_memory_identity(self):
        return self.call("research_memory_identity")

    def call(self, cmd: str, **params) -> dict:
        if self.research_catalog_scope is not None:
            if not research_catalog_request_allowed(
                cmd,
                params,
                self.research_catalog_scope,
                source_alpha_id=self.research_catalog_source_alpha_id,
            ):
                raise GatewayError("research Catalog command or scope is not admitted")
            raise GatewayError(
                "research Catalog requires independent grant consumer; live disabled"
            )
        if self.orchestration_guarded and cmd not in GUARDED_ORCHESTRATION_READS:
            # Negative admission is independently rechecked by the driver.
            raise GatewayError(
                "orchestrated BRAIN write requires trusted live admission "
                "consumer; dispatch disabled"
            )
        if self.orchestration_guarded and not guarded_request_allowed(cmd, params):
            raise GatewayError(
                "orchestrated BRAIN read refuses untrusted execution claims"
            )
        if self.read_only and cmd not in READONLY_PROBE_COMMANDS:
            raise GatewayError("read-only BRAIN probe forbids this command")
        if cmd not in WHITELIST:
            raise GatewayError(f"command not in whitelist: {cmd}")
        if cmd in {"check_correlation", "check_local_self_correlation"}:
            alpha_id = params.get("alpha_id") or params.get("alphaId")
            alpha = self._audit_evidence.get(alpha_id)
            if alpha is None and self.alpha_lookup is not None and alpha_id:
                alpha = self.alpha_lookup(alpha_id)
            if alpha is None:
                raise GatewayError("correlation check refused: alpha state unknown")
            assert_correlation_allowed(alpha)  # raises GateOrderError
            if (
                cmd == "check_correlation"
                and local_self_correlation_state(
                    alpha.get("local_self"), alpha.get("self_corr_max")
                )
                != "pass"
            ):
                raise GatewayError(
                    "platform correlation requires a completed local self prefilter"
                )
        if self._stream is None and (self.proc is None or self.proc.poll() is not None):
            raise GatewayError("driver is not running")
        catalog_label = {
            "get_datasets": "Dataset 目录", "get_datafields": "字段目录",
            "get_dataset_details": "Dataset 详情", "get_operators": "算子目录",
        }.get(cmd)
        if catalog_label and cmd != "get_operators":
            context = " / ".join(str(params[key]) for key in (
                "dataset_id", "region", "delay", "universe",
            ) if isinstance(params.get(key), (str, int)) and len(str(params[key])) <= 128
                and all(c.isalnum() or c in "_-" for c in str(params[key])))
            write_progress(f"正在准备{catalog_label} · {context} · 自动复用或获取")
        resp = (self._send_qualification_read(cmd, params)
                if self._qualification_job_enabled(cmd, params)
                else self._send({"cmd": cmd, **params}))
        if not resp.get("ok"):
            # Never propagate untrusted provider error bodies: they may
            # contain credentials, request headers or account identifiers.
            code = resp.get("error_code")
            from alpha_research.integrations.brain.common import NETWORK_FAILURE_MESSAGES, SIMULATION_FAILURE_MESSAGES
            if isinstance(code, str) and code in NETWORK_FAILURE_MESSAGES:
                raise GatewayError(NETWORK_FAILURE_MESSAGES[code], code=code)
            if isinstance(code, str) and code in SIMULATION_FAILURE_MESSAGES:
                raise GatewayError(SIMULATION_FAILURE_MESSAGES[code], code=code)
            if code == "CATALOG_MANUAL_PULL_REQUIRED" and cmd in {
                "get_datasets",
                "get_datafields",
                "get_operators",
                "get_dataset_details",
            }:
                raise GatewayError(
                    f"{cmd}: 本地目录缺失或过期，请在工作台手动拉取", code=code
                )
            if cmd in CATALOG_COMMANDS and code in CATALOG_FAILURE_CODES:
                write_progress(f"{catalog_label}准备未完成 · {code}")
                stage = resp.get("error_stage")
                kind = resp.get("error_kind")
                phase = resp.get("error_phase")
                source = resp.get("error_source")
                if (
                    not isinstance(source, dict)
                    or set(source) != {"module", "function", "line"}
                    or not isinstance(source["module"], str)
                    or not (
                        source["module"].startswith(
                            "alpha_research.integrations.brain."
                        )
                        or source["module"]
                        in {
                            "alpha_research.state.writer_lock",
                            "alpha_research.state.store",
                            "alpha_research.progress",
                        }
                    )
                    or not isinstance(source["function"], str)
                    or type(source["line"]) is not int
                    or not 1 <= source["line"] <= 100000
                ):
                    source = None
                raise GatewayError(
                    f"{cmd} failed in platform driver",
                    code=code,
                    stage=stage if stage in CATALOG_FAILURE_STAGES else None,
                    kind=kind
                    if kind
                    in {
                        "LOCK",
                        "PERMISSION",
                        "OS",
                        "PLATFORM",
                        "DATA_SHAPE",
                        "UNEXPECTED",
                    }
                    else None,
                    phase=phase if phase in CATALOG_DRIVER_PHASES else None,
                    source=source,
                )
            raise GatewayError(f"{cmd} failed in platform driver")
        result = resp.get("result", resp)
        if catalog_label and cmd != "get_operators":
            write_progress(f"{catalog_label}已就绪" +
                           (f" · {len(result)} 条" if isinstance(result, list) else ""))
        return result

    def shutdown(self) -> None:
        """Bound shutdown even when a child never acknowledges its exit.

        Never synchronously read a shutdown acknowledgement: waiting for that
        JSON line could deadlock indefinitely if the driver is unresponsive.
        """
        if self._socket is not None:
            self._close_shared()
            return
        try:
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.stdin.write('{"cmd":"shutdown"}\n')
                    self.proc.stdin.flush()
                    self.proc.wait(timeout=10)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    # Absent acknowledgement is not a reason to retry BRAIN
                    # operations or leave a hung subprocess running.
                    pass
        finally:
            self._stop_driver()
