"""Use frozen, dispatch-bound inputs with the same validators as the account Runtime."""

from alpha_research.domain.task_execution import required_id
from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.admission import SimulationAdmission
from alpha_research.integrations.brain.runtime.history import SimulationHistory
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.simulation.cache import BacktestCache
from alpha_research.simulation.platform_cache import cache_record, submission_key
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.fingerprint import fingerprint_json


def _member(request, variant, payload, validation, kind):
    regular = payload["type"] == "REGULAR"
    history = BacktestCache.fingerprint(**cache_record(payload)) if regular else None
    settings = request["settings"]
    local = (BacktestCache.fingerprint(payload["regular"], request["dataset_id"], settings, settings)
             if kind in {"regular", "diagnostic"} else None)
    return {
        "variant": variant, "validation": validation, "fields": validation.get("fields", []),
        "payload": payload, "payload_sha": fingerprint_json(payload), "key_sha": submission_key(payload),
        "history": None if history is None else f"{history:016x}",
        "local": None if local is None else f"{local:016x}",
    }


def checked_group(context, batch, group_key, settings, variants, *, diagnostic=False, branch_id=None):
    refuse_inline_secrets((settings, variants))
    kind = context["workflow"]
    if diagnostic:
        if kind != "regular":
            raise PlatformError("Probes require Regular research")
        kind = "diagnostic"
    if not isinstance(variants, list) or not 1 <= len(variants) <= GROUP_SIZE:
        raise PlatformError("One to eight members required")
    names = [required_id(v["name"]) for v in variants]
    if len(set(names)) != len(names):
        raise PlatformError("Duplicate variant names")
    native_super = kind == "super" or context["family"] == "SUPER"
    request = {"settings": settings, "variants": variants, "dataset_id": context["dataset_id"],
               "origin_alpha_id": context["origin_alpha_id"], "label": ("probe_" if diagnostic else "") + group_key,
               "type": "SUPER" if native_super else "REGULAR"}
    choices = context["settings"]["instrument_options"]
    if native_super:
        SimulationAdmission.validate_super_inputs(settings, context["settings"]["simulation_settings_schema"], choices)
        if len(variants) != 1 or not variants[0].get("research"):
            raise PlatformError("Native Super requires one documented selection and combo")
        for key in ("selection", "combo"):
            required_id(variants[0][key])
        checks = [{}]
    else:
        SimulationSettings.validate(settings)
        SimulationAdmission.require_combination(settings, choices)
        checks = [item["validation"] for item in SimulationAdmission.validate_members(
            request, context["fields"] or [], context["operators"], ppa=context["ppa"])]
    if settings["region"] != context["region"]:
        raise PlatformError("Research region mismatch")
    payloads = SimulationHistory.payloads(request)
    members = [_member(request, v, wire, check, kind)
               for v, wire, check in zip(variants, payloads, checks, strict=True)]
    if len({m["key_sha"] for m in members}) != len(members):
        raise PlatformError("Duplicate platform requests")
    return {"batch_id": batch["batch_id"], "dispatch_id": batch["dispatch_id"],
            "group_key": required_id(group_key), "kind": kind, "branch_id": branch_id,
            "ppa": kind == "regular" and context["ppa"],
            "members": members, "settings": settings, "settings_sha": fingerprint_json(settings),
            **{key: context[key] for key in ("settings_id", "operators_id", "pool_id", "dataset_id", "origin_alpha_id")}}
