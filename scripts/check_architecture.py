"""Static source audit. Never imports the application or executes tests/providers.

Run with Python 3.11+ from any directory. Includes lazy imports in cycle checks.
"""
import ast
import json
from pathlib import Path
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PREFIXES = ("alpha_research", "workbench")


def scan():
    modules = {}
    sources = {}
    errors = []
    for folder in (*PREFIXES, "tests", "scripts", "deploy"):
        for path in (ROOT / folder).rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
            except SyntaxError as exc:
                errors.append(f"{path.relative_to(ROOT)}:{exc.lineno}: {exc.msg}")
                continue
            sources[path] = tree
            if folder in PREFIXES:
                module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
                modules[module.removesuffix(".__init__")] = (path, tree)
    packaging = ROOT / "setup.py"
    sources[packaging] = ast.parse(packaging.read_text(encoding="utf-8-sig"), filename=str(packaging))
    graph = {name: set() for name in modules}
    symbols = {}
    for name, (_, tree) in modules.items():
        # Module-level names, including guarded imports/definitions; never function locals.
        names = set()
        pending = list(tree.body)
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
                continue
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names.add(node.id)
            pending.extend(ast.iter_child_nodes(node))
        symbols[name] = names
    for path, tree in sources.items():
        module = ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
        package = module if path.name == "__init__.py" else module.rsplit(".", 1)[0]
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = package.split(".")
                    base = ".".join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
                targets = [base]
                if base in modules:
                    for alias in node.names:
                        child = base + "." + alias.name
                        if child in modules:
                            targets.append(child)
                        elif alias.name not in symbols[base] and alias.name != "*":
                            errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing symbol {child}")
            for target in targets:
                if not target.startswith(PREFIXES):
                    continue
                if target not in modules:
                    errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing module {target}")
                elif module in graph:
                    graph[module].add(target)
                if module.startswith(("alpha_research.state.", "alpha_research.knowledge.")) and target.startswith(("alpha_research.application", "alpha_research.cli_commands", "alpha_research.orchestration", "workbench")):
                    errors.append(f"{module}: infrastructure depends on application/control plane {target}")
                if module in {"alpha_research.agents.invocation", "alpha_research.agents.router"} and target.startswith("alpha_research.integrations.model.providers"):
                    errors.append(f"{module}: generic invocation depends on concrete provider {target}")
                if module in {
                    "alpha_research.workflows.regular.campaign.runner",
                    "alpha_research.workflows.regular.field_pipeline.dispatcher",
                    "alpha_research.workflows.regular.errors",
                } and target.startswith("alpha_research.integrations.brain"):
                    errors.append(f"{module}: workflow depends on concrete platform adapter {target}")
                if module.startswith("alpha_research.integrations.") and target.startswith(("alpha_research.application", "alpha_research.cli_commands", "alpha_research.orchestration", "alpha_research.workflows", "workbench")):
                    errors.append(f"{module}: integration depends on upper layer {target}")
    index, low, stack, active, cycles = {}, {}, [], set(), []

    def visit(name):
        index[name] = low[name] = len(index)
        stack.append(name)
        active.add(name)
        for target in sorted(graph[name]):
            if target not in index:
                visit(target)
                low[name] = min(low[name], low[target])
            elif target in active:
                low[name] = min(low[name], index[target])
        if low[name] == index[name]:
            component = []
            while True:
                target = stack.pop()
                active.remove(target)
                component.append(target)
                if target == name:
                    break
            if len(component) > 1:
                cycles.append(sorted(component))

    for name in sorted(graph):
        if name not in index:
            visit(name)
    errors.extend("dependency cycle: " + " -> ".join(cycle) for cycle in cycles)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data = project.get("tool", {}).get("setuptools", {}).get("package-data", {})
    for package, patterns in data.items():
        for pattern in patterns:
            # The checkout and CLI-only distributions may omit the optional
            # prebuilt Vue bundle. If present, both declared resources must exist.
            if (package == "workbench" and pattern in {"frontend/dist/index.html", "frontend/dist/assets/*"}
                    and not (ROOT / "workbench/frontend/dist").exists()):
                continue
            if not list((ROOT / package.replace(".", "/")).glob(pattern)):
                errors.append(f"missing package resource: {package}/{pattern}")
    for entry in ("alpha_research/__main__.py", "alpha_research/cli.py", "workbench/serve.py"):
        if ROOT / entry not in sources:
            errors.append("missing/invalid entrypoint: " + entry)
    return {"mode": "static_only", "parsed_files": len(sources), "modules": len(modules),
            "dependency_cycles": cycles, "errors": sorted(set(errors))}


if __name__ == "__main__":
    report = scan()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(bool(report["errors"]))
