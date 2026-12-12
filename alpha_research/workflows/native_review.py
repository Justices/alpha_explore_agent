"""Independent review of native Selection/Combo and immutable-source candidates."""
from alpha_research.agents.decisions import DecisionRequest
from alpha_research.expressions.economic_review import component_inventory, validate_review
from alpha_research.state.fingerprint import fingerprint_json

CONTRACT = "native_signal_economic_review_v1"


def review_native(recorder, identity, *, workflow, proposal, settings, evidence,
                  knowledge_pack, pack_path):
    parts = ("expression",) if workflow == "optimization_regular" else ("selection", "combo")
    request = {
        "workflow": workflow,
        "review_contract": CONTRACT,
        "parts": [{"part": part, "expression": proposal[part],
                   "components": component_inventory(proposal[part])} for part in parts],
        "proposal": {key: proposal[key] for key in (
            "hypothesis", "rationale", "failure_criterion", "changes", "experiment", "research")
            if key in proposal},
        "settings": settings,
        "evidence": evidence,
        "knowledge_pack": knowledge_pack,
    }
    result = recorder.invoke(DecisionRequest.create(
        "review_native_signal", request, identity=identity,
        knowledge_pack_ref=str(pack_path)))
    decision = result.decision
    rows = decision.get("reviews") if isinstance(decision, dict) else None
    if not isinstance(rows, list) or len(rows) != len(parts):
        raise ValueError("native economic review must cover every expression part")
    for row, expected in zip(rows, request["parts"]):
        if not isinstance(row, dict) or row.get("part") != expected["part"]:
            raise ValueError("native economic review part identity changed")
        if validate_review(row, expected)["verdict"] != "PASS":
            raise ValueError("native economic review did not pass")
    if (decision.get("overall_verdict") != "PASS"
            or decision.get("overall_hypothesis_consistent") is not True
            or decision.get("overall_material_risk_unresolved") is not False
            or not isinstance(decision.get("overall_reason"), str)
            or not decision["overall_reason"].strip()
            or not isinstance(decision.get("overall_risks"), list)
            or any(not isinstance(v, str) or not v.strip() for v in decision["overall_risks"])):
        raise ValueError("native combined economic review did not pass")
    return {"contract": CONTRACT, "input_sha256": fingerprint_json(request),
            "model_call_id": result.call_id,
            "model_session_id": result.identity.session_id, "decision": decision}
