"""Model registry and probe command argument definitions."""

def register_model_commands(sub):
    models = sub.add_parser(
        "models", help="inspect registrations and existing PostgreSQL call receipts")
    models.add_argument("models_action", choices=(
        "list", "inspect", "doctor", "budget", "reconcile-saved", "acknowledge-unknown"))
    models.add_argument("--task-id", "--research-id", dest="research_id", help="database task ID")
    models.add_argument("--call-id", help="original model call ID")
    models.add_argument("--reason", help="reason for marking a closed launch's outstanding call unknown")
