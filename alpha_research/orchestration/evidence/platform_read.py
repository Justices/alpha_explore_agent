import re

_FIELDS = frozenset({
    "status", "region", "delay", "universe",
    "platform_settings_readable", "dataset_catalog_readable",
    "dataset_count", "brain_read_invoked", "simulation_invoked",
    "model_invoked", "alpha_submission_invoked",
})

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

def _check_probe(probe):
    if (not isinstance(probe, dict) or set(probe) != _FIELDS
            or probe["status"] != "READ_ONLY_SCOPE_VERIFIED"
            or not isinstance(probe["region"], str)
            or not re.fullmatch(r"[A-Z]{3,8}", probe["region"])
            or type(probe["delay"]) is not int
            or probe["delay"] not in (0, 1)
            or not isinstance(probe["universe"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", probe["universe"])
            or type(probe["dataset_count"]) is not int
            or probe["dataset_count"] < 0
            or probe["platform_settings_readable"] is not True
            or probe["dataset_catalog_readable"] is not True
            or probe["brain_read_invoked"] is not True
            or probe["simulation_invoked"] is not False
            or probe["model_invoked"] is not False
            or probe["alpha_submission_invoked"] is not False):
        raise ValueError("platform read evidence requires successful read-only summary")
