"""Compare operator structures without treating new windows as new mechanisms."""
import hashlib
import json

from alpha_research.expressions.validator import Parser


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
