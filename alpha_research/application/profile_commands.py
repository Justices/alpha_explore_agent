"""Composition for CLI and Workbench local profile preparation and preview."""
import json

from alpha_research.agents.registry import load_registry
from alpha_research.application.profile_build_state import ProfilePlanStore
from alpha_research.application.profile_planning import ProfilePlanner
from alpha_research.application.task_configuration import registry_path
from alpha_research.config import default_config
from alpha_research.domain.profile_build import (
    ProfileBuildRequest, ProfilePlanConflict, profile_scope, dataset_targets, checked_target,
)
from alpha_research.integrations.brain.catalog_evidence import LocalProfileCatalog
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.state.project_layout import ProjectLayout


class ProfileCommands:
    def __init__(self, root, *, account=None, credentials=None):
        username = (credentials["username"] if credentials is not None
                    else BrainHttpClient.configured_account())
        if account is not None and username != account.catalog_account:
            raise ProfilePlanConflict("画像账号与当前工作区不一致")
        self.root = root
        self.knowledge_root = ProjectLayout.discover().catalog_root(root)
        self.catalog = (account.local_profile_catalog() if account is not None
                        else LocalProfileCatalog.for_account(self.knowledge_root, username, BrainHttpClient.base_url))

    def prepare(self, *, region, delay, universe, snapshot_sha256=None, target=None):
        scope = profile_scope(region, delay, universe)
        if target is not None:
            target = checked_target(target)
        if snapshot_sha256 is not None:
            digest_value(snapshot_sha256)
        partition = self.catalog.current(scope, retain=True, pinned=snapshot_sha256)
        rows = self.catalog.read_verified_catalog(partition["evidence"])
        if rows != partition["rows"]:
            raise ProfilePlanConflict("本地 Dataset 目录与归档不一致")
        retained, missing = {}, []
        for dataset in dataset_targets(target, rows) if target else []:
            try:
                fields = self.catalog.fields(scope, dataset, retain=True)
                if self.catalog.read_verified_catalog(fields["evidence"]) != fields["rows"]:
                    raise ValueError("字段归档不一致")
                retained[dataset] = fields["snapshot_sha256"]
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                missing.append(dataset)
        return {"status": "PARTIAL" if missing else "RETAINED", "catalog_sha256": partition["snapshot_sha256"],
                "field_partitions": retained, "missing_partitions": missing,
                "scope": scope, "targets_total": len(rows)}

    def preview(self, request, arguments):
        source = registry_path(arguments, self.root)
        if source.is_symlink():
            raise ValueError("模型注册文件不能是符号链接")
        # Model governance is application-owned. Avoid initializing or migrating
        # the research configuration from this read-only preview.
        snapshot = {"registry": load_registry(source), "config": default_config()}
        return ProfilePlanner(ProfilePlanStore(self.root), self.catalog,
                              IntelligenceRepository(self.knowledge_root)).preview(request, snapshot)


def run_profile_command(args, root, selected_registry):
    try:
        if args.command == "cognition-profile-prepare":
            if args.lead or args.executor:
                raise ValueError("本地归档不接受模型参数")
            response = ProfileCommands(root).prepare(
                region=args.region, delay=args.delay, universe=args.universe,
                snapshot_sha256=args.snapshot_sha256,
                target=json.loads(args.target.read_text(encoding="utf-8-sig")) if args.target else None)
        else:
            request = ProfileBuildRequest.parse(json.loads(args.request.read_text(encoding="utf-8-sig")))
            if any(getattr(args, k) is not None and getattr(args, k) != value
                   for k, value in request.roles.items()):
                raise ValueError("模型选择与画像计划不一致")
            response = ProfileCommands(root).preview(request, ("--registry", str(selected_registry)))
        print(json.dumps(response, ensure_ascii=False))
        return 0 if response["status"] in {"READY", "RETAINED"} else 2
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "UNRESOLVED", "error": str(exc) if isinstance(exc, ValueError)
                          else "画像目录或配置不可用"}, ensure_ascii=False))
        return 2
