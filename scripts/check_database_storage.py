"""Audit importable runtime sources including modules outside the CLI import graph."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Explicit inputs are read-only. Certificates and credentials remain outside the database.
INPUTS = {
    "alpha_research/config.py": {"read_text"},
    "alpha_research/agents/registry.py": {"read_text"},
    "alpha_research/integrations/brain/client.py": {"read_text"},
    "alpha_research/integrations/model/providers/cli_environment.py": {"open"},
    "alpha_research/orchestration/authority/deployment.py": {"open"},
    "alpha_research/orchestration/authority/server.py": {"read_bytes", "read_text"},
    "alpha_research/research_cycle/__main__.py": {"read_text"},
    "workbench/http/handler.py": {"read_bytes"},
    "workbench/runtime_environment.py": {"iterdir"},
}
NON_FILE_OPEN = {"workspace.open", "self.workspace.open", "self._host.open", "self._pool.open"}
MUTATIONS = {"write_bytes", "write_text", "mkdir", "makedirs", "unlink", "rmdir", "rmtree",
             "touch", "rename", "move", "copyfile", "copytree", "NamedTemporaryFile", "FileHandler",
             "RotatingFileHandler", "TimedRotatingFileHandler", "fileConfig", "fsync"}
REMOVED = {"state.store", "state.writer_lock", "state.filesystem", "state.trusted_evidence",
           "state.operation_lock", "state.mock_workspace", "state.launch_lifecycle"}
DISALLOWED = {"sqlite3", "shelve", "dbm", "filelock", "portalocker", "tinydb",
              "alpha_research.qualification.publication", "alpha_research.integrations.brain.field_partition",
              "alpha_research.workflows.regular.field_pipeline.groups"} | {
    "alpha_research." + name for name in REMOVED}


def violations(relative, source):
    for node in ast.walk(ast.parse(source, filename=relative)):
        reason = None
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or "", *[f"{node.module}.{a.name}" for a in node.names]]
            else:
                modules = [a.name for a in node.names]
            if any(module == name or module.startswith(name + ".") for module in modules for name in DISALLOWED):
                reason = "retired storage dependency"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in {"--state-root", "state_root", "case_path", "thread_path", "batch_dir",
                               "ALPHA_RESEARCH_HOME", "NASTU_QUANT_HOME", "database_file",
                               "ALPHA_RESEARCH_PROGRESS_FILE", "NASTU_QUANT_STATE_DIR", "log_path"}:
                reason = "legacy storage selector"
        if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                and isinstance(node.right, (ast.Constant, ast.JoinedStr))
                and isinstance(getattr(node.right, "value", ""), str)
                and relative not in INPUTS and relative not in {
                    "alpha_research/integrations/model/providers/executable.py", "workbench/http/vue_assets.py"}):
            reason = "business path construction"
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            method = name.rsplit(".", 1)[-1]
            if (method in MUTATIONS and name not in {"self.writer.rename", "supervisor.rename"}
                    or name in {"os.replace", "os.remove", "os.link", "os.symlink"}):
                reason = "filesystem mutation"
            if method in {"path_for", "verified_archive", "read_json", "write_json", "append_jsonl", "save_json"}:
                reason = "retired storage operation"
            if method in {"open", "read_bytes", "read_text", "glob", "rglob", "iterdir", "listdir", "scandir"}:
                if name not in NON_FILE_OPEN and method not in INPUTS.get(relative, set()):
                    reason = "unexpected filesystem access"
                if method == "open" and any(isinstance(v, ast.Constant) and isinstance(v.value, str)
                                            and v.value and set(v.value) <= set("rwaxbt+")
                                            and any(flag in v.value for flag in "wax+")
                                            for v in (*node.args, *(k.value for k in node.keywords))):
                    reason = "writable input"
        if reason:
            yield f"{relative}:{node.lineno}: {reason}"


def scan():
    files = [p for name in ("alpha_research", "workbench") for p in (ROOT / name).rglob("*.py")
             if "node_modules" not in p.parts]
    return len(files), [issue for file in files for issue in
                        violations(file.relative_to(ROOT).as_posix(), file.read_text(encoding="utf-8-sig"))]


if __name__ == "__main__":
    total, errors = scan()
    print(f"Checked {total} runtime modules, {len(errors)} violations")
    for error in errors:
        print(error)
    raise SystemExit(int(bool(errors)))
