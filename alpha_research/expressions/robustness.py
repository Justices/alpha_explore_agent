"""Read-only, bounded window perturbation proposals from live operator signatures."""
from copy import deepcopy
import math

from alpha_research.expressions.validator import Parser, walk, operator_signature


def _render(node):
    if node.kind in {"num", "str", "ident"}:
        return node.value
    if node.kind == "call":
        args = [_render(arg) for arg in node.args]
        args.extend(key + "=" + _render(value) for key, value in node.kwargs.items())
        return node.value + "(" + ", ".join(args) + ")"
    if node.kind == "unary":
        return "(" + node.value + _render(node.children[0]) + ")"
    if node.kind == "binary":
        return "(" + _render(node.children[0]) + " " + node.value + " " + _render(node.children[1]) + ")"
    if node.kind == "ternary":
        return "(" + _render(node.children[0]) + " ? " + _render(node.children[1]) + " : " + _render(node.children[2]) + ")"
    raise ValueError("unsupported expression node")


class WindowPerturbationPlanner:
    """Own finite validation-plan policy; execution remains with the workflow."""

    def __init__(self, *, max_additional_simulations=2, fraction=0.2):
        if type(max_additional_simulations) is not int or not 0 <= max_additional_simulations <= 8:
            raise ValueError("perturbation proposal budget must be between zero and eight")
        if type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0 < fraction < 1:
            raise ValueError("perturbation fraction must be between zero and one")
        self.limit = max_additional_simulations
        self.fraction = fraction

    def plan(self, expression, operators):
        """Plan complete +/- pairs in one group (at most eight); reserve no slots.

        Numeric constants are not assumed to be windows. Only explicit integer
        window arguments in supported ts_* signatures are eligible. Every output
        still requires normal field/operator validation, preregistration and budget
        admission before the existing SimulationCoordinator may execute it.
        """
        max_additional_simulations, fraction = self.limit, self.fraction
        root = Parser(expression).parse()
        definitions = {}
        for row in operators:
            if isinstance(row, dict) and "REGULAR" in (row.get("scope") or []):
                name = row.get("name")
                definitions[name] = row.get("definition") if name not in definitions else None
        nodes = list(walk(root))
        indexes = {id(node): index for index, (node, _) in enumerate(nodes)}
        targets, unresolved, unavailable = [], set(), []
        for node, _ in nodes:
            if node.kind != "call" or not node.value.startswith("ts_"):
                continue
            signature = operator_signature(node.value, definitions.get(node.value))
            if signature is None:
                unresolved.add(node.value)
                continue
            for position, name in enumerate(signature["names"]):
                if name not in {"d", "window", "lookback"}:
                    continue
                value = node.kwargs.get(name)
                if value is None and position < len(node.args):
                    value = node.args[position]
                if value is None or value.kind != "num":
                    unavailable.append({"operator": node.value, "argument": name, "reason": "explicit_integer_window_required"})
                    continue
                number = float(value.value)
                if not math.isfinite(number) or not number.is_integer() or number <= 1:
                    unavailable.append({"operator": node.value, "argument": name, "reason": "two_sided_integer_perturbation_unavailable"})
                    continue
                window = int(number)
                targets.append({"node_index": indexes[id(value)], "operator": node.value,
                                "argument": name, "baseline_window": window,
                                "windows": [max(1, math.floor(window * (1 - fraction))),
                                            math.ceil(window * (1 + fraction))]})
        selected = targets[:max_additional_simulations // 2]
        variants = []
        for target in selected:
            for window in target["windows"]:
                changed = deepcopy(root)
                list(walk(changed))[target["node_index"]][0].value = str(window)
                variants.append({"parameter": target["node_index"], "operator": target["operator"],
                                 "argument": target["argument"], "baseline_window": target["baseline_window"],
                                 "window": window, "expression": _render(changed), "purpose": "robustness_validation"})
        return {"schema_version": 1,
                "status": ("proposal_only" if variants else "budget_required" if targets
                           else "unresolved" if unresolved or unavailable else "no_eligible_windows"),
                "baseline_expression": expression, "fraction": fraction,
                "required_simulations": len(targets) * 2, "proposal_limit": max_additional_simulations,
                "reserved_simulations": 0, "execution_authorized": False,
                "unexamined_parameter_count": len(targets) - len(selected),
                "unresolved_operators": sorted(unresolved), "unavailable_parameters": unavailable,
                "variants": variants,
                "interpretation": "Compare the predeclared pair; do not select its best result as validation."}
