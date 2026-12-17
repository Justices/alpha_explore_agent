"""Independent cognition task grammar and admission policy.

A cognition task has model authorization, but no Simulation authorization.
The same immutable command is parsed at admission and at execution.
"""
from dataclasses import dataclass
import argparse
import re
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.domain.profile_build import operation_id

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
        target.add_argument("--profile-plan")
        parser.add_argument("--plan-sha256")
        parser.add_argument("--accept-partial", action="store_true")
        parser.add_argument("--expected")
        parser.add_argument("--include-field-semantics", action="store_true")
        parser.add_argument("--include-dataset-semantics", action="store_true")
    else:
        parser.add_argument("--dataset", dest="dataset_id", required=True)
        parser.add_argument("--include-signal-patterns", action="store_true")
    parser.add_argument("--sample-size", type=int, default=None if data else 100)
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
    include_field_semantics: bool = False
    include_signal_patterns: bool = False
    include_dataset_semantics: bool = False
    profile_plan: str | None = None
    plan_sha256: str | None = None
    accept_partial: bool = False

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
        plan = getattr(args, "profile_plan", None)
        digest = getattr(args, "plan_sha256", None)
        if plan is not None:
            operation_id(plan)
            digest_value(digest)
            if (args.sample_size is not None or args.expected is not None
                    or args.include_field_semantics or args.include_dataset_semantics):
                raise ValueError("画像计划不允许覆盖样本、版本或建设阶段")
            names = [part.split("=", 1)[0] for part in command[1:] if part.startswith("--")]
            if len(names) != len(set(names)):
                raise ValueError("画像计划参数不能重复")
        elif digest is not None or getattr(args, "accept_partial", False):
            raise ValueError("计划摘要必须与计划标识一起提供")
        for value in (args.region, args.universe, plan or args.dataset_id or category):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value):
                raise ValueError("invalid cognition platform scope or target")
        maximum = 100 if args.sample_size is None else args.sample_size
        if not 1 <= maximum <= 100:
            raise ValueError("invalid cognition sample size")
        expected = getattr(args, "expected", None)
        if expected is not None:
            digest_value(expected)
        include_field_semantics = getattr(args, "include_field_semantics", False)
        include_dataset_semantics = getattr(args, "include_dataset_semantics", False)
        include_signal_patterns = getattr(args, "include_signal_patterns", False)
        if include_field_semantics and args.dataset_id is None:
            raise ValueError("field semantics require a Dataset target")
        if include_dataset_semantics and args.dataset_id is None:
            raise ValueError("Dataset semantics require a Dataset target")
        return cls(workflow, args.region, args.delay, args.universe, args.dataset_id,
                   category, maximum, expected, include_field_semantics, include_signal_patterns,
                   include_dataset_semantics, plan, digest, getattr(args, "accept_partial", False))

    @property
    def scope(self):
        return {"region": self.region, "delay": self.delay, "universe": self.universe}

    @property
    def target(self):
        if self.profile_plan is not None:
            return {"profile_plan": self.profile_plan, "plan_sha256": self.plan_sha256}
        return {"dataset_id": self.dataset_id} if self.dataset_id is not None else {"category_id": self.category_id}


def validate_cognition_admission(workflow, command, selection, slots):
    if workflow not in COGNITION_WORKFLOWS or type(slots) is not int or slots != 0:
        raise ValueError("cognition requires zero Simulation slots")
    if (not isinstance(selection, dict) or set(selection) != {"lead", "executor", "profile_sha256"}
            or any(not isinstance(selection[key], str) or not selection[key].strip()
                   for key in ("lead", "executor"))):
        raise ValueError("cognition requires explicitly selected registered models")
    digest_value(selection["profile_sha256"])
    task = CognitionTask.parse(command)
    if task.workflow != workflow:
        raise ValueError("cognition workflow mismatch")
    return task
