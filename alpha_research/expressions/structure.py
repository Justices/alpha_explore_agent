"""Compare operator structures without treating new windows as new mechanisms."""
import hashlib
import json

from alpha_research.expressions.validator import Parser, operator_signature
from alpha_research.state.fingerprint import fingerprint_json


def signal_structure_fingerprint(expression, fields, operator_definitions=None):
    """Compare field-dependent operations, ignoring tuning and cosmetic rewrites.

    This is a conservative syntactic filter. Distinct trees still need
    independent economic review. Historical comparison hashes stay unchanged.
    """
    definitions = {row["name"]: row.get("definition") for row in operator_definitions or ()
                   if isinstance(row, dict) and isinstance(row.get("name"), str)}
    aliases = {"add": "+", "subtract": "-", "multiply": "*", "divide": "/",
               "if_else": "?:", "reverse": "negate"}

    def encode(node):
        if node.kind == "ident":
            return "FIELD" if node.value in fields else None
        if node.kind == "unary":
            return encode(node.children[0])
        if node.kind == "call":
            operands = list(node.args)
            if node.kwargs:
                signature = operator_signature(node.value, definitions.get(node.value))
                names = signature["names"] if signature else sorted(node.kwargs)
                operands.extend(node.kwargs[k] for k in names if k in node.kwargs)
            op = aliases.get(node.value, node.value)
        else:
            operands = node.children
            op = "?:" if node.kind == "ternary" else node.value
        parts = [encode(child) for child in operands]
        inputs = [part for part in parts if part is not None]
        if not inputs:
            return None
        if len(inputs) == 1:
            if op in ("negate", "+", "-", "*") or (op == "/" and parts[0] is not None):
                return inputs[0]
            if op == "rank" and isinstance(inputs[0], list) and inputs[0][0] == "rank":
                return inputs[0]
        if op in ("+", "*", "-"):
            # Swapping a difference only reverses its sign.
            inputs.sort(key=repr)
        return [op, inputs]

    return fingerprint_json(encode(Parser(expression).parse()))


def structure_fingerprint(expression, fields):
    def encode(node):
        if node.kind == "unary" and node.value == "-":
            return encode(node.children[0])
        if node.kind == "call" and node.value == "reverse" and len(node.args) == 1:
            return encode(node.args[0])
        value = node.value
        if node.kind == "ident" and value in fields:
            value = "FIELD"
        elif node.kind == "num":
            value = "NUMBER"
        return [node.kind, value, [encode(n) for n in node.args],
                {k: encode(v) for k, v in sorted(node.kwargs.items())},
                [encode(n) for n in node.children]]

    payload = json.dumps(encode(Parser(expression).parse()), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
