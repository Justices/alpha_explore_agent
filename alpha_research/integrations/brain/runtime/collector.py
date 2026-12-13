"""SimulationCollector owns its injected platform capabilities."""

import re
import time
from datetime import datetime, timezone
from alpha_research.simulation.tags import research_tags
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.integrations.brain.common import (
    PlatformError, PlatformNetworkError, PlatformSimulationError, SIMULATION_TERMINAL_FAILURES,
)
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.runtime.evidence import simulation_path
from alpha_research.integrations.brain.runtime.simulation_failures import save_simulation_failure


class SimulationCollector:
    def __init__(self, *, transport, workspace, tags, history, poll_timeout):
        self.transport = transport
        self.workspace = workspace
        self.tags = tags
        self.history = history
        self.poll_timeout = poll_timeout

    def poll(self, location):
        path = simulation_path(location)
        deadline = time.monotonic() + self.poll_timeout
        while time.monotonic() < deadline:
            response = self._readback_request(path)
            try:
                data = self.transport.json(response)
            except PlatformError:
                if response.status_code not in (202, 204) and not response.headers.get(
                    "Retry-After"
                ):
                    raise
                data = {}
            if data is None and (
                response.status_code in (202, 204)
                or response.headers.get("Retry-After")
            ):
                data = {}
            if not isinstance(data, dict):
                raise PlatformError("simulation status is unreadable")
            status = str(data.get("status") or "").upper()
            if status in SIMULATION_TERMINAL_FAILURES:
                raise PlatformSimulationError(path, data)
            if data.get("alpha") or data.get("children"):
                return data
            try:
                wait = max(
                    0.1, min(30.0, float(response.headers.get("Retry-After", 2)))
                )
            except (TypeError, ValueError):
                wait = 2.0
            time.sleep(wait)
        raise PlatformNetworkError("SIMULATION_READBACK_PENDING")

    def _readback_request(self, path):
        try:
            return self.transport.request("GET", path)
        except PlatformNetworkError as exc:
            # A failed GET does not change the already submitted POST outcome.
            raise PlatformNetworkError(
                "SIMULATION_READBACK_PENDING", recovery_code=exc.recovery_code
            ) from exc

    def finish(self, request, paths, progress):
        try:
            return self._finish(request, paths, progress)
        except PlatformSimulationError as exc:
            raise save_simulation_failure(self, request, paths, progress, exc) from exc

    def _finish(self, request, paths, progress):
        data = self.poll(progress["resume_url"])
        variants = request["variants"]
        if len(variants) == 1:
            ids = [data.get("alpha")]
        else:
            children = data.get("children")
            if not isinstance(children, list) or len(children) != len(variants):
                raise PlatformError(
                    "simulation children are incomplete; recovery required"
                )
            ids = []
            for child in children:
                location = (
                    child.get("location") or child.get("id")
                    if isinstance(child, dict)
                    else child
                )
                if isinstance(location, str) and not location.startswith(
                    ("/", "https://")
                ):
                    location = "/simulations/" + location
                ids.append(self.poll(location).get("alpha"))
        if any(
            not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value)
            for value in ids
        ) or len(set(ids)) != len(ids):
            raise PlatformError(
                "simulation Alpha IDs are incomplete; recovery required"
            )
        rows = []
        for variant, alpha_id in zip(variants, ids):
            details = self.transport.json(
                self._readback_request("/alphas/" + alpha_id)
            )
            if not isinstance(details, dict) or details.get("id") != alpha_id:
                raise PlatformError("simulation Alpha readback is unavailable")
            if request.get("type") == "SUPER":
                selected = details.get("selection")
                combined = details.get("combo")
                actual_settings = details.get("settings")
                expected_settings = SimulationSettings.to_platform(request["settings"])
                if (
                    details.get("type") != "SUPER"
                    or not isinstance(selected, dict)
                    or selected.get("code") != variant["selection"]
                    or not isinstance(combined, dict)
                    or combined.get("code") != variant["combo"]
                    or not isinstance(actual_settings, dict)
                    or any(
                        actual_settings.get(key) != value
                        for key, value in expected_settings.items()
                    )
                ):
                    raise PlatformError("Super Alpha readback does not match intent")
                rows.append(
                    {
                        "name": variant.get("name"),
                        "selection": variant["selection"],
                        "combo": variant["combo"],
                        "alpha_id": alpha_id,
                        "success": True,
                        "is": details.get("is"),
                        "details": details,
                    }
                )
            else:
                rows.append(
                    {
                        "name": variant.get("name"),
                        "expression": variant["expression"],
                        "alpha_id": alpha_id,
                        "success": True,
                        "is": details.get("is"),
                        "details": details,
                    }
                )
        regular = request.get("type") != "SUPER"
        tag_enabled = regular and request.get("canary_no_tags") is not True
        if tag_enabled:
            tags = research_tags(request)
            for row in rows:
                row["research_tags"] = {"status": "planned", "tags": tags}
                atomic_write_json(
                    self.tags.plan_path(row["alpha_id"]),
                    {
                        "alpha_id": row["alpha_id"],
                        "tags": tags,
                        "family": request.get("type", "REGULAR"),
                        "request_ref": str(paths["request"]),
                        "request_sha256": progress["request_sha256"],
                    },
                )
        atomic_write_json(paths["output"], rows)
        if regular:
            self.history.record_completed(request)
        progress["output_sha256"] = file_sha256(paths["output"])
        progress["status"] = "COMPLETE"
        progress["capacity_completed_at"] = datetime.now(timezone.utc).isoformat()
        atomic_write_json(paths["progress"], progress)
        if tag_enabled:
            self.tags.apply_completed(rows, progress["request_sha256"])
        return {"results": rows, "runner": self.workspace.metadata(paths)}
