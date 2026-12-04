"""Optional read-only measurements; their absence never changes qualification."""
import json


class DiagnosticEvidenceReader:
    """Fetch optional measurements through the caller's bound platform port."""

    def read_yearly(self, gateway, alpha_id):
        """Use the already bound project gateway; caller retains the returned evidence."""
        try:
            payload = gateway.call("get_alpha_yearly_stats", alpha_id=alpha_id)
            if not isinstance(payload, (dict, list)):
                raise TypeError("yearly evidence must be a recordset")
            # Optional provider data must not poison the surrounding durable
            # receipt, whose fingerprint requires strict finite JSON.
            json.dumps(payload, allow_nan=False)
            return payload
        except Exception as exc:
            return {"status": "unresolved", "measurement": "yearly_stats",
                    "alpha_id": alpha_id, "error_type": type(exc).__name__}
