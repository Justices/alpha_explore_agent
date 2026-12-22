"""Normalize either browser request to the same database group admission contract."""


def prestudy_request(request):
    if "groups" in request:
        return request
    if "dataset_id" not in request or "field_refs" not in request:
        raise ValueError("字段预研需要指定 Dataset 和字段定义")
    payload = dict(request)
    payload["groups"] = [{key: payload.pop(key) for key in ("field_refs", "dataset_id")}]
    if "max_simulations" in payload:
        if "simulation_budget_cap" in payload:
            raise ValueError("预研预算不能重复指定")
        payload["simulation_budget_cap"] = payload.pop("max_simulations")
    return payload
