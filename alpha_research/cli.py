"""CLI boundary for research operations and local audits."""
import sys

from alpha_research.application.model_probe import run_model_probe
from alpha_research.integrations.brain.gateway import Gateway
from alpha_research.application.model_factory import build_model_runtime
from alpha_research.orchestration.authorization.consent import verify_external_consent
from alpha_research.orchestration.authorization.consent import reserve_consent_for_audit
from alpha_research.cli_commands.parser import build_parser
from alpha_research.application.dependencies import CliDependencies
from alpha_research.cli_commands.control_dispatch import dispatch_control_command
from alpha_research.application.cli import run_application


def main(argv=None):
    args = build_parser().parse_args(argv)
    dependencies = CliDependencies(
        gateway_factory=Gateway,
        model_client_factory=build_model_runtime,
        model_probe=run_model_probe,
        verify_external_consent=verify_external_consent,
        reserve_consent_for_audit=reserve_consent_for_audit,
        control_command_dispatcher=dispatch_control_command,
    )
    return run_application(args, dependencies)


if __name__ == "__main__":
    sys.exit(main())
