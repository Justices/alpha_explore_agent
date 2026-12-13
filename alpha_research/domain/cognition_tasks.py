"""Independent cognition task grammar and admission policy.

A cognition task has model authorization, but no Simulation authorization.
The same immutable command is parsed at admission and at execution.
"""
from dataclasses import dataclass
import argparse
import re
def digest_value(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("invalid version digest")

COGNITION_WORKFLOWS = frozenset({"data_cognition", "research_cognition"})
COMMANDS = {"cognition-data": "data_cognition", "cognition-research": "research_cognition"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def add_arguments(parser, *, data):
    parser.add_argument("--region", required=True)
    parser.add_argument("--delay", required=True, type=int, choices=(0, 1))
    parser.add_argument("--universe", required=True)
    if data:
        target = parser.add_mutually_exclusive_group(required=True)
        target.add_argument("--dataset", dest="dataset_id")
        target.add_argument("--category", dest="category_id")
        parser.add_argument("--expected")
    else:
        parser.add_argument("--dataset", dest="dataset_id", required=True)
    parser.add_argument("--sample-size", type=int, default=100)
    parser.add_argument("--allow-model-call", action="store_true", required=True)


@dataclass(frozen=True)
class CognitionTask:
    workflow: str
    region: str
    delay: int
    universe: str
    dataset_id: str | None
    category_id: str | None
    maximum: int
    expected: str | None

    @classmethod
    def parse(cls, command):
        if (not isinstance(command, (tuple, list)) or not command
                or any(not isinstance(item, str) or "\x00" in item for item in command)
                or command[0] not in COMMANDS):
            raise ValueError("invalid cognition command")
        workflow = COMMANDS[command[0]]
        parser = _Parser(add_help=False, allow_abbrev=False)
        add_arguments(parser, data=workflow == "data_cognition")
        args = parser.parse_args(command[1:])
        category = getattr(args, "category_id", None)
        for value in (args.region, args.universe, args.dataset_id or category):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value):
                raise ValueError("invalid cognition platform scope or target")
        if not 1 <= args.sample_size <= 100:
            raise ValueError("invalid cognition sample size")
        expected = getattr(args, "expected", None)
        if expected is not None:
            digest_value(expected)
        return cls(workflow, args.region, args.delay, args.universe, args.dataset_id,
                   category, args.sample_size, expected)

    @property
    def scope(self):
        return {"region": self.region, "delay": self.delay, "universe": self.universe}

    @property
    def target(self):
        return {"dataset_id": self.dataset_id} if self.dataset_id is not None else {"category_id": self.category_id}


def validate_cognition_admission(workflow, command, selection, slots):
    if workflow not in COGNITION_WORKFLOWS or type(slots) is not int or slots != 0:
        raise ValueError("cognition requires zero Simulation slots")
    if (not isinstance(selection, dict) or set(selection) != {"lead", "executor", "profile_sha256"}
            or any(not isinstance(selection[key], str) or not selection[key].strip()
                   for key in ("lead", "executor"))):
        raise ValueError("cognition requires explicitly selected registered models")
    digest_value(selection["profile_sha256"])
    if CognitionTask.parse(command).workflow != workflow:
        raise ValueError("cognition workflow mismatch")
