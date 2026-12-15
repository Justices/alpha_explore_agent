"""Model registry and probe command argument definitions."""

def register_model_commands(sub):
    models = sub.add_parser(
        "models", help="inspect registered models or explicitly probe one model")
    models.add_argument("models_action", choices=(
        "list", "inspect", "doctor", "budget", "reconcile-saved", "acknowledge-unknown", "smoke"))
    models.add_argument("--research-id", help="research ID for model budget or reconciliation")
    models.add_argument("--call-id", help="call ID for saved-response reconciliation or acknowledgement")
    models.add_argument("--reason", help="human explanation for unknown outcome")
    models.add_argument("--role", choices=("research_lead", "research_executor", "both"),
                        help="one role or both sequentially with models smoke")
    models.add_argument("--allow-model-call", action="store_true",
                        help="explicit authorization for one paid model/API invocation")
