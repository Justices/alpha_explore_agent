"""Command-line adapters for the Alpha research application."""


def command_exit_code(args, data):
    """An inspection that did not reach its requested state must fail for scripts."""
    status = data.get("status")
    if args.command == "models" and args.models_action == "doctor":
        return 0 if status == "READY_LOCAL" else 2
    if args.command == "cognition-profile-plan":
        return 0 if status == "READY" else 2
    if args.command == "cognition-profile-prepare" and (args.snapshot_sha256 is not None or args.target is not None):
        return 0 if status == "RETAINED" else 2
    return 2 if status in ("failed", "blocked", "unresolved", "PARTIAL") else 0
