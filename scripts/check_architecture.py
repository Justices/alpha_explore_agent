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


def in_package(module, package):
    return module == package or module.startswith(package + ".")


def in_any_package(module, *packages):
    return any(in_package(module, package) for package in packages)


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
                        if module in modules and alias.name.startswith("_") and not alias.name.startswith("__"):
                            errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: private import {child}")
                        if child in modules:
                            targets.append(child)
                        elif alias.name not in symbols[base] and alias.name != "*":
                            errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing symbol {child}")
            for target in targets:
                if not any(in_package(target, package) for package in PREFIXES):
                    continue
                if target not in modules:
                    errors.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing module {target}")
                elif module in graph:
                    graph[module].add(target)
                if (in_package(module, "alpha_research.state") or in_package(module, "alpha_research.knowledge")) and in_any_package(target, "alpha_research.application", "alpha_research.cli_commands", "alpha_research.orchestration", "alpha_research.workflows", "workbench"):
                    errors.append(f"{module}: infrastructure depends on application/control plane {target}")
                if module in {"alpha_research.agents.invocation", "alpha_research.agents.router"} and in_package(target, "alpha_research.integrations.model.providers"):
                    errors.append(f"{module}: generic invocation depends on concrete provider {target}")
                if in_package(module, "alpha_research.integrations") and in_any_package(target, "alpha_research.application", "alpha_research.cli_commands", "alpha_research.orchestration", "alpha_research.workflows", "workbench"):
                    errors.append(f"{module}: integration depends on upper layer {target}")
                if in_package(module, "alpha_research.workflows") and in_any_package(target, "alpha_research.cli", "alpha_research.cli_commands", "workbench"):
                    errors.append(f"{module}: workflow depends on CLI / Workbench adapter {target}")
                if in_package(module, "alpha_research.workflows") and in_package(target, "alpha_research.integrations"):
                    errors.append(f"{module}: workflow depends on a concrete integration adapter {target}")
                if in_package(module, "alpha_research.qualification") and in_any_package(target, "alpha_research.workflows", "alpha_research.cli_commands", "workbench"):
                    errors.append(f"{module}: qualification policy depends on workflow / adapter {target}")
                if in_package(module, "alpha_research.simulation") and in_any_package(target, "alpha_research.workflows", "alpha_research.cli_commands", "workbench"):
                    errors.append(f"{module}: simulation contract depends on workflow / adapter {target}")
                if in_package(module, "alpha_research.knowledge") and in_any_package(target, "alpha_research.workflows", "alpha_research.cli_commands", "workbench"):
                    errors.append(f"{module}: knowledge domain depends on workflow / adapter {target}")
                if in_package(module, "alpha_research.knowledge") and in_package(target, "alpha_research.integrations"):
                    errors.append(f"{module}: knowledge domain depends on a concrete integration adapter {target}")
                if in_package(module, "alpha_research.domain") and in_any_package(target, "alpha_research.application", "alpha_research.integrations", "alpha_research.orchestration", "alpha_research.workflows", "alpha_research.cli_commands", "workbench"):
                    errors.append(f"{module}: domain model depends on an outer layer {target}")
                if in_package(module, "workbench") and in_any_package(target, "alpha_research.workflows", "alpha_research.cli_commands"):
                    errors.append(f"{module}: Workbench adapter bypasses application boundary {target}")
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
    # Additional whole-repository diagnostics. These are deliberately reported as
    # review candidates, not automatic failures: public entrypoints, plugin hooks,
    # registries and string-based dispatch can make a symbol appear unused.
    duplicate_definitions = []
    duplicate_bodies = {}
    duplicate_constants = {}
    unreferenced_definitions = []
    unused_imports = []
    long_modules = []
    long_functions = []
    private_attribute_chains = []
    dynamic_imports = []

    def property_accessor_role(node):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return None
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Name) and decorator.id == "property":
                return "getter"
            if (isinstance(decorator, ast.Attribute)
                    and decorator.attr in {"setter", "deleter"}
                    and isinstance(decorator.value, ast.Name)
                    and decorator.value.id == node.name):
                return decorator.attr
        return None

    def is_trivial_stub(node):
        body = list(node.body)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            if isinstance(body[0].value.value, str):
                body = body[1:]
        return len(body) == 1 and (
            isinstance(body[0], ast.Pass)
            or (isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and body[0].value.value is Ellipsis)
        )

    def scope_definitions(body, scope):
        seen = {}
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                previous = seen.setdefault(node.name, [])
                current_role = property_accessor_role(node)
                previous_roles = [property_accessor_role(item) for item in previous]
                is_property_pair = (
                    current_role is not None and previous_roles
                    and all(role is not None and role != current_role for role in previous_roles)
                )
                if previous and not is_property_pair:
                    duplicate_definitions.append({
                        "module": scope, "name": node.name,
                        "lines": [previous[-1].lineno, node.lineno],
                    })
                previous.append(node)
                if isinstance(node, ast.ClassDef):
                    scope_definitions(node.body, scope + "." + node.name)

    def attribute_chain(node):
        depth = 0
        private = []
        current = node
        while isinstance(current, ast.Attribute):
            depth += 1
            if current.attr.startswith("_") and not current.attr.startswith("__"):
                private.append(current.attr)
            current = current.value
        return depth, private

    def explicit_exports(tree):
        """Literal module exports, including append/extend and += declarations."""
        exports = set()
        for statement in tree.body:
            value = None
            if isinstance(statement, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "__all__"
                    for target in statement.targets):
                value = statement.value
            elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)) and (
                    isinstance(statement.target, ast.Name) and statement.target.id == "__all__"):
                value = statement.value
            elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                call = statement.value
                if (isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "__all__"
                        and call.func.attr in {"append", "extend"}
                        and len(call.args) == 1 and not call.keywords):
                    value = call.args[0]
            if value is None:
                continue
            try:
                declared = ast.literal_eval(value)
            except (ValueError, TypeError):
                continue
            if isinstance(declared, str):
                exports.add(declared)
            elif isinstance(declared, (list, tuple, set)):
                exports.update(item for item in declared if isinstance(item, str))
        return exports

    for name, (path, tree) in modules.items():
        source_lines = len(path.read_text(encoding="utf-8-sig").splitlines())
        if source_lines > 1000:
            long_modules.append({"module": name, "lines": source_lines})
        scope_definitions(tree.body, name)
        loaded = {
            node.id for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        loaded.update(explicit_exports(tree))
        imports = []
        dynamic_import_names = {"__import__"}
        for imported in ast.walk(tree):
            if isinstance(imported, ast.ImportFrom) and imported.module in {"importlib", "builtins"}:
                expected = "import_module" if imported.module == "importlib" else "__import__"
                dynamic_import_names.update(
                    alias.asname or alias.name
                    for alias in imported.names if alias.name == expected
                )
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    imports.append((bound, node.lineno, alias.name))
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name != "*":
                        imports.append((alias.asname or alias.name, node.lineno,
                                        (node.module or "") + "." + alias.name))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                lines = (getattr(node, "end_lineno", node.lineno) - node.lineno + 1)
                if lines > 150:
                    long_functions.append({
                        "module": name, "function": node.name,
                        "line": node.lineno, "lines": lines,
                    })
                if not is_trivial_stub(node):
                    normalized = ast.dump(ast.Module(body=node.body, type_ignores=[]), annotate_fields=True, include_attributes=False)
                    duplicate_bodies.setdefault(normalized, []).append({
                        "module": name, "function": node.name, "line": node.lineno,
                    })
            elif isinstance(node, ast.Call):
                func = node.func
                if ((isinstance(func, ast.Name) and func.id in dynamic_import_names)
                        or (isinstance(func, ast.Attribute) and func.attr == "import_module")):
                    dynamic_imports.append({
                        "module": name, "line": node.lineno,
                        "call": ast.unparse(func),
                    })
            if isinstance(node, ast.Attribute):
                depth, private = attribute_chain(node)
                if depth >= 4 or (depth >= 3 and private):
                    private_attribute_chains.append({
                        "module": name, "line": node.lineno,
                        "depth": depth, "private_members": private,
                        "expression": ast.unparse(node)[:180],
                    })
        # Exact module-level immutable constants are reported as review
        # candidates; identical values may still represent separate domain policy.
        for statement in tree.body:
            targets = []
            value = None
            if isinstance(statement, ast.Assign):
                targets = [target for target in statement.targets if isinstance(target, ast.Name)]
                value = statement.value
            elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                targets = [statement.target]
                value = statement.value
            if value is None:
                continue
            for target in targets:
                if not target.id.isupper():
                    continue
                try:
                    literal = ast.literal_eval(value)
                    fingerprint = json.dumps(literal, sort_keys=True, ensure_ascii=False)
                except (ValueError, TypeError):
                    continue
                duplicate_constants.setdefault((target.id, fingerprint), []).append({
                    "module": name, "line": statement.lineno,
                })
        for bound, line, target in imports:
            if bound not in loaded:
                unused_imports.append({
                    "module": name, "line": line, "name": bound, "target": target,
                })

    # Candidate only: include tests, scripts, deployment and packaging sources.
    # Keep application and non-application references distinct: a test-only
    # reference is evidence of a contract, not production reachability.
    application_paths = {path for path, _ in modules.values()}
    application_refs, support_refs = set(), set()
    for path, tree in sources.items():
        references = application_refs if path in application_paths else support_refs
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                references.add(node.id)
            elif isinstance(node, ast.ImportFrom):
                references.update(alias.name for alias in node.names if alias.name != "*")
                references.update(alias.asname for alias in node.names if alias.asname)
            elif isinstance(node, ast.Attribute):
                references.add(node.attr)
        references.update(explicit_exports(tree))
    referenced_names = application_refs | support_refs
    support_only_definitions = []
    for name, (path, tree) in modules.items():
        if path.name == "__init__.py":
            continue
        top_level = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and not node.name.startswith("__") and node.name != "main"
        ]
        for node in top_level:
            if node.name not in referenced_names:
                unreferenced_definitions.append({
                    "module": name, "name": node.name, "line": node.lineno,
                })
            elif node.name not in application_refs and node.name in support_refs:
                support_only_definitions.append({
                    "module": name, "name": node.name, "line": node.lineno,
                })

    duplicate_body_groups = [
        rows for rows in duplicate_bodies.values() if len(rows) > 1
    ]
    duplicate_constant_groups = [
        {"name": key[0], "value": key[1], "definitions": rows}
        for key, rows in duplicate_constants.items() if len(rows) > 1
    ]
    for rows in duplicate_body_groups:
        rows.sort(key=lambda row: (row["module"], row["line"], row["function"]))
    duplicate_body_groups.sort(key=lambda rows: (
        rows[0]["module"], rows[0]["line"], rows[0]["function"], len(rows)
    ))
    for group in duplicate_constant_groups:
        group["definitions"].sort(key=lambda row: (row["module"], row["line"]))
    duplicate_constant_groups.sort(key=lambda row: (row["name"], row["value"]))
    duplicate_definitions.sort(key=lambda row: (row["module"], row["name"], row["lines"]))
    unreferenced_definitions.sort(key=lambda row: (row["module"], row["name"], row["line"]))
    support_only_definitions.sort(key=lambda row: (row["module"], row["name"], row["line"]))
    unused_imports.sort(key=lambda row: (row["module"], row["line"], row["name"]))
    long_modules.sort(key=lambda row: row["module"])
    long_functions.sort(key=lambda row: (row["module"], row["line"], row["function"]))
    private_attribute_chains.sort(key=lambda row: (row["module"], row["line"], row["expression"]))
    dynamic_imports.sort(key=lambda row: (row["module"], row["line"]))
    # Identical ASTs across modules are useful review leads, but can be
    # intentional protocol adapters or test fixtures; do not fail the scan.
    duplicate_body_groups.sort(key=lambda rows: (-len(rows), rows[0]["module"]))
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
    fan_in = {name: 0 for name in graph}
    for targets in graph.values():
        for target in targets:
            fan_in[target] = fan_in.get(target, 0) + 1
    fan_out = {name: len(targets) for name, targets in graph.items()}
    high_fan_in = sorted(
        ({"module": name, "count": count} for name, count in fan_in.items()),
        key=lambda row: (-row["count"], row["module"]),
    )[:30]
    high_fan_out = sorted(
        ({"module": name, "count": count} for name, count in fan_out.items()),
        key=lambda row: (-row["count"], row["module"]),
    )[:30]
    return {
        "mode": "static_only",
        "parsed_files": len(sources),
        "modules": len(modules),
        "dependency_edges": sum(len(targets) for targets in graph.values()),
        "dependency_graph": {name: sorted(targets) for name, targets in sorted(graph.items())},
        "dependency_fan_in_top_30": high_fan_in,
        "dependency_fan_out_top_30": high_fan_out,
        "dependency_cycles": cycles,
        "errors": sorted(set(errors)),
        "diagnostics": {
            "duplicate_definitions_in_scope": duplicate_definitions,
            "identical_function_body_groups": duplicate_body_groups[:100],
            "duplicate_module_constants": duplicate_constant_groups[:200],
            "unreferenced_top_level_definitions": unreferenced_definitions[:200],
            "support_only_top_level_definitions": support_only_definitions[:200],
            "unused_import_candidates": unused_imports[:300],
            "long_modules_over_1000_lines": long_modules,
            "long_functions_over_150_lines": long_functions[:200],
            "deep_or_private_attribute_chains": private_attribute_chains[:300],
            "dynamic_import_calls": dynamic_imports,
        },
        "diagnostic_counts": {
            "duplicate_definitions_in_scope": len(duplicate_definitions),
            "identical_function_body_groups": len(duplicate_body_groups),
            "duplicate_module_constants": len(duplicate_constant_groups),
            "unreferenced_top_level_definitions": len(unreferenced_definitions),
            "support_only_top_level_definitions": len(support_only_definitions),
            "unused_import_candidates": len(unused_imports),
            "long_modules_over_1000_lines": len(long_modules),
            "long_functions_over_150_lines": len(long_functions),
            "deep_or_private_attribute_chains": len(private_attribute_chains),
            "dynamic_import_calls": len(dynamic_imports),
        },
    }


if __name__ == "__main__":
    report = scan()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(bool(report["errors"]))
