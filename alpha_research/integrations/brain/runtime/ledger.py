def _completed(marker, progress):
    return (isinstance(progress, dict) and progress.get("status") == "COMPLETE"
            and bool(marker.get("request_sha256"))
            and progress.get("request_sha256") == marker["request_sha256"])
