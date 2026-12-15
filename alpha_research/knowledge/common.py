"""Shared contracts and deterministic helpers for the knowledge domain."""
import hashlib
from pathlib import Path
import re


class KnowledgeError(RuntimeError):
    pass


VALIDITY = {"valid", "void", "falsified", "pending"}
CORE_TAGS = ("dataset_id", "mechanism", "failure_signature", "field_generation")

RULE_MAP = {
    "optimize_alpha": [("canonical", "Model and platform responsibilities"),
                       ("canonical", "Research scope and evidence"),
                       ("advisory", "## 四、Alpha 优化方法论")],
    "construct_super": [("canonical", "Model and platform responsibilities"),
                        ("canonical", "Research scope and evidence")],
    "select_scope": [("canonical", "Research scope and evidence"),
                     ("canonical", "Model and platform responsibilities")],
    "select_dataset": [("canonical", "Research scope and evidence"),
                       ("canonical", "Model and platform responsibilities")],
    "plan_probes": [("canonical", "Research scope and evidence"),
                    ("canonical", "Model and platform responsibilities")],
    "construct_batch": [
        ("canonical", "Model and platform responsibilities"),
        ("canonical", "Research scope and evidence"),
        ("advisory", "## 一、回测设置"),
        ("advisory", "## 二、模型的选择"),
        ("advisory", "## 三、时序窗口与日期的选择依赖"),
        ("advisory", "## 四、Alpha 优化方法论"),
    ],
    "attribute_results": [
        ("canonical", "Model and platform responsibilities"),
        ("canonical", "Research scope and evidence"),
        ("advisory", "## 四、Alpha 优化方法论"),
    ],
    "review_dataset_results": [
        ("canonical", "Model and platform responsibilities"),
        ("canonical", "Research scope and evidence"),
    ],
    "diagnose_failures": [
        ("canonical", "Research scope and evidence"),
        ("canonical", "Model and platform responsibilities"),
    ],
    "review_candidate": [("canonical", "Research scope and evidence")],
    "decide_next": [("canonical", "Research scope and evidence"),
                    ("canonical", "Model and platform responsibilities")],
}

SCOPE_RULE_MAP = {
    "optimize_alpha": ("1. Product purpose and workflows",
                       "5. Alpha Optimization",
                       "7. Outputs and evidence",
                       "9. Dependencies and exclusions"),
    "construct_super": ("1. Product purpose and workflows",
                        "4. BRAIN-native Super Alpha Research",
                        "7. Outputs and evidence",
                        "9. Dependencies and exclusions"),
    "select_scope": ("1. Product purpose and workflows",
                     "2. Inputs and scope resolution",
                     "3. Regular Research and Campaign boundary"),
    "select_dataset": ("2. Inputs and scope resolution",
                       "3. Regular Research and Campaign boundary"),
    "plan_probes": ("3. Regular Research and Campaign boundary",
                    "7. Outputs and evidence"),
    "construct_batch": ("3. Regular Research and Campaign boundary",
                        "7. Outputs and evidence"),
    "attribute_results": ("7. Outputs and evidence",
                          "8. Budgets, stopping and completeness"),
    "review_dataset_results": ("5. Alpha Optimization", "7. Outputs and evidence"),
    "diagnose_failures": ("5. Alpha Optimization",
                          "7. Outputs and evidence"),
    "review_candidate": ("7. Outputs and evidence",
                         "9. Dependencies and exclusions"),
    "decide_next": ("3. Regular Research and Campaign boundary",
                    "8. Budgets, stopping and completeness"),
}


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _document_date(text: str, path: Path) -> str:
    match = re.search(r"20\d{2}-\d{2}-\d{2}", text[:6000])
    return match.group(0) if match else "unknown"


def _matches_preconditions(expected, observed):
    """Match an exact nested subset; missing facts never satisfy a condition."""
    if isinstance(expected, dict):
        return (isinstance(observed, dict) and
                all(key in observed and _matches_preconditions(value, observed[key])
                    for key, value in expected.items()))
    return expected == observed


def _tokens(text: str):
    text = str(text).casefold()
    tokens = re.findall(r"[a-z0-9_]+", text)
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        tokens.extend(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return tokens


def _heading_sections(text: str):
    lines = text.splitlines()
    headings = []
    for i, line in enumerate(lines):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            headings.append((i, len(match.group(1)), match.group(2).strip()))
    sections = []
    for index, (start, level, title) in enumerate(headings):
        end = len(lines)
        for next_start, next_level, _ in headings[index + 1:]:
            if next_level <= level:
                end = next_start
                break
        sections.append((title, "\n".join(lines[start:end]).strip()))
    return sections
