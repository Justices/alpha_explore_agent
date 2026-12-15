"""One executable research contract; historical artifacts are not migrated.

This version is independent of storage schemas and platform receipt formats.
Bump only for incompatible workflow changes. A missing version is legacy, not
the current version. Never stamp old work with a new version.
"""

RESEARCH_CONTRACT_VERSION = 3


class IncompatibleResearchTaskError(ValueError):
    """The original research execution contract is no longer supported."""


def current_research_contract(record):
    return (isinstance(record, dict)
            and type(record.get("research_contract_version")) is int
            and record["research_contract_version"] == RESEARCH_CONTRACT_VERSION)


def require_current_research_contract(record):
    if not current_research_contract(record):
        raise IncompatibleResearchTaskError(
            "RESEARCH_CONTRACT_INCOMPATIBLE：旧版研究任务不能继续执行；"
            "请创建当前版本的新任务。原始回测意图、回执和研究成果保留。"
        )
