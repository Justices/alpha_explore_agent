from alpha_research.state.fingerprint import fingerprint_json

class ModelGatewayPermissionError(ValueError):
    pass

READ_ACTIONS = frozenset({
    "get_platform_setting_options", "get_simulation_settings_schema",
    "get_datasets", "get_datafields", "get_operators",
})

def _digest(value):
    try:
        return fingerprint_json(value)
    except (TypeError, ValueError) as exc:
        raise ModelGatewayPermissionError("unserializable BRAIN evidence") from exc
