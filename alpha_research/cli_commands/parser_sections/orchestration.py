"""Orchestration, authorization and recovery command argument definitions."""

def register_orchestration_commands(sub, path_argument):
    orchestrate = sub.add_parser("orchestrate-offline", help="run or resume fixture-only research orchestration")
    orchestrate.add_argument("--workflow", choices=("regular", "super", "optimization"))
    orchestrate.add_argument("--objective")
    orchestrate.add_argument("--alpha-id")
    orchestrate.add_argument("--task-id")
    orchestrate.add_argument("--fixtures", type=path_argument, required=True)
    orchestrate.add_argument("--budget", type=int, default=1)
    prepare = sub.add_parser(
        "orchestration-prepare",
        help="create a one-batch task and immutable model identity without model/BRAIN calls")
    prepare.add_argument("--workflow", choices=("regular", "super", "optimization"),
                         required=True)
    prepare.add_argument("--objective", required=True)
    prepare.add_argument("--alpha-id")
    prepare.add_argument("--region")
    prepare.add_argument("--delay", type=int)
    prepare.add_argument("--dataset", action="append")
    prepare.add_argument("--category")
    prepare.add_argument("--universe")
    prepare.add_argument("--ppa", action="store_true")
    offline_e2e = sub.add_parser(
        "orchestration-e2e-offline",
        help="prepare and execute one isolated domain-mock Task; no provider/BRAIN")
    offline_e2e.add_argument("--mode", choices=("mock",), required=True)
    offline_e2e.add_argument(
        "--workflow", choices=("regular", "super", "optimization"), required=True)
    offline_e2e.add_argument("--objective", required=True)
    offline_e2e.add_argument("--region")
    offline_e2e.add_argument("--delay", type=int)
    offline_e2e.add_argument("--universe")
    offline_e2e.add_argument("--dataset", action="append")
    offline_e2e.add_argument("--category")
    offline_e2e.add_argument("--ppa", action="store_true")
    offline_e2e.add_argument("--alpha-id")
    offline_e2e.add_argument(
        "--fault", choices=("lost-simulation-response",),
        help="offline fault injection: reserve the Task and prohibit replay")
    mock_run = sub.add_parser(
        "orchestration-run",
        help="run a prepared task with built-in synthetic fixtures only; no model/BRAIN")
    mock_run.add_argument("task_id")
    mock_run.add_argument("--mode", choices=("mock",), required=True)
    domain_mock = sub.add_parser(
        "orchestration-domain-mock",
        help="run Super/Optimization domain workflow using scripted offline Gateway/Model")
    domain_mock.add_argument("task_id")
    domain_mock.add_argument("--mode", choices=("mock",), required=True)
    domain_mock.add_argument("--fault", choices=("lost-simulation-response",))
    research_prepare = sub.add_parser(
        "orchestration-research-prepare",
        help="prepare Agent candidate + internal Manifest in isolated offline mock only")
    research_prepare.add_argument("task_id")
    research_prepare.add_argument("--mode", choices=("mock",), required=True)
    research_status = sub.add_parser(
        "orchestration-research-prepare-status",
        help="read-only Agent preparation journal status; no provider calls")
    research_status.add_argument("task_id")
    runtime_status = sub.add_parser(
        "orchestration-research-runtime-status",
        help="read-only scripted model attempt recovery; never starts any provider")
    runtime_status.add_argument("task_id")
    runtime_plan = sub.add_parser(
        "orchestration-research-runtime-plan",
        help="compose signed research grant, Catalog read scope and cost; NEVER run live")
    runtime_plan.add_argument("task_id")
    runtime_plan.add_argument("--receipt", type=path_argument)
    runtime_plan.add_argument("--trust-policy", type=path_argument)
    runtime_plan.add_argument("--input-tokens", type=int)
    runtime_plan.add_argument("--max-output-tokens", type=int)
    runtime_plan.add_argument("--global-consumption-ack", type=path_argument)
    runtime_plan.add_argument("--consumer-trust-policy", type=path_argument)
    control_plane = sub.add_parser(
        "orchestration-research-status",
        help="single read-only control-plane status (Task, Agent, Manifest, Grant, live blockers)")
    control_plane.add_argument("task_id")
    admission = sub.add_parser(
        "orchestration-admission-audit",
        help="inspect production authorization blockers without provider or BRAIN calls")
    admission.add_argument("task_id")
    authorization = sub.add_parser(
        "orchestration-authorization-inspect",
        help="verify a signed execution receipt without granting live execution")
    authorization.add_argument("task_id")
    authorization.add_argument("--receipt", required=True, type=path_argument)
    reserve_receipt = sub.add_parser(
        "orchestration-authorization-reserve",
        help="reserve signed execution receipt once for audit ONLY; never execute")
    reserve_receipt.add_argument("task_id")
    reserve_receipt.add_argument("--receipt", required=True, type=path_argument)
    simulation_scope = sub.add_parser(
        "orchestration-simulation-scope-check",
        help="verify external Simulation scope receipt and manifest; NEVER dispatch")
    simulation_scope.add_argument("task_id")
    simulation_scope.add_argument("--receipt", required=True, type=path_argument)
    simulation_scope.add_argument(
        "--manifest", type=path_argument,
        help="optional external manifest, otherwise use internal Agent snapshot")
    sim_stage = sub.add_parser(
        "orchestration-simulation-stage",
        help="atomically stage one signed Simulation intent; NO BRAIN dispatch")
    sim_stage.add_argument("task_id")
    sim_stage.add_argument("--receipt", required=True, type=path_argument)
    sim_stage.add_argument(
        "--manifest", type=path_argument,
        help="optional external manifest, otherwise use internal Agent snapshot")
    sim_stage_status = sub.add_parser(
        "orchestration-simulation-stage-status",
        help="read-only inspection of staged Simulation attempt")
    sim_stage_status.add_argument("task_id")
    consent_status = sub.add_parser(
        "orchestration-consent-status",
        help="read-only one-shot operator consent audit status; NEVER grant execution")
    consent_status.add_argument("task_id")
    scope_handoff = sub.add_parser(
        "orchestration-scope-issuer-request",
        help="read-only scope-signature request; does NOT sign or authorize")
    scope_handoff.add_argument("task_id")
    scope_handoff.add_argument(
        "--manifest", type=path_argument,
        help="optional reviewed external manifest; default is Agent-produced snapshot")
    manifest_status = sub.add_parser(
        "orchestration-manifest-status",
        help="read-only inspection of Agent-produced Simulation snapshot")
    manifest_status.add_argument("task_id")
    consent_handoff = sub.add_parser(
        "orchestration-consent-issuer-request",
        help="read-only operator approval handoff; requires staged Intent")
    consent_handoff.add_argument("task_id")
    research_issuer = sub.add_parser(
        "orchestration-research-issuer-request",
        help="read-only independent research-only approval request; no model/BRAIN")
    research_issuer.add_argument("task_id")
    pilot_readiness = sub.add_parser(
        "orchestration-local-pilot-readiness",
        help="audit a fresh pinned Regular Task and local prerequisites; no provider/POST")
    pilot_readiness.add_argument("task_id")
    research_gate = sub.add_parser(
        "orchestration-research-live-readiness",
        help="read-only model/price/issuer readiness audit; live dispatch disabled")
    research_gate.add_argument("task_id")
    research_gate.add_argument("--receipt", type=path_argument)
    research_gate.add_argument("--trust-policy", type=path_argument)
    research_claim = sub.add_parser(
        "orchestration-research-grant-audit-reserve",
        help="single-use LOCAL research grant audit; never authorizes provider/POST")
    research_claim.add_argument("task_id")
    research_claim.add_argument("--receipt", required=True, type=path_argument)
    research_claim.add_argument("--trust-policy", required=True, type=path_argument)
    research_claim_status = sub.add_parser(
        "orchestration-research-grant-audit-status",
        help="inspect local research grant audit, never a live permission")
    research_claim_status.add_argument("task_id")
    catalog_contract = sub.add_parser(
        "orchestration-research-catalog-contract",
        help="inspect exact read-only BRAIN Catalog scope; no network")
    catalog_contract.add_argument("task_id")
    for command, help_text in (
        ("orchestration-consent-verify",
         "verify external Ed25519 consent evidence without creating authorization"),
        ("orchestration-consent-reserve",
         "reserve consent evidence once for audit ONLY; never dispatch"),
    ):
        consent_command = sub.add_parser(command, help=help_text)
        consent_command.add_argument("task_id")
        consent_command.add_argument(
            "--receipt", type=path_argument, required=True)
        consent_command.add_argument(
            "--trust-policy", type=path_argument, required=True)
    escrow_reserve = sub.add_parser(
        "orchestration-predispatch-escrow-reserve",
        help="one-shot offline evidence escrow; NO platform POST or model call")
    escrow_reserve.add_argument("task_id")
    escrow_status = sub.add_parser(
        "orchestration-predispatch-escrow-status",
        help="read-only pre-POST escrow evidence status; NEVER dispatch BRAIN")
    escrow_status.add_argument("task_id")
    recovery_audit = sub.add_parser(
        "orchestration-simulation-recovery-audit",
        help="inspect persisted Simulation unknown outcomes; no BRAIN/model calls")
    recovery_audit.add_argument("task_id")
    takeover = sub.add_parser(
        "orchestration-recovery-takeover",
        help="append a human disposition to a BLOCKED recovery; never unblocks or replays")
    takeover.add_argument("target", type=path_argument)
    takeover.add_argument("--operator", required=True)
    takeover.add_argument("--decision", choices=("TAKE_OVER", "ABANDON", "ESCALATE"),
                          required=True)
    takeover.add_argument("--reason", required=True)
    takeover.add_argument("--evidence", type=path_argument, action="append", default=[])
    takeover.add_argument("--task-id")
    release_gate = sub.add_parser(
        "orchestration-release-gate",
        help="integrated read-only production release checklist; NEVER authorize")
    release_gate.add_argument("task_id")
    production_audit = sub.add_parser(
        "orchestration-production-admission-audit",
        help="final read-only production admission audit; NEVER authorize or dispatch")
    production_audit.add_argument("task_id")
    production_audit.add_argument("--platform-read-evidence-id")
    release_gate.add_argument(
        "--platform-read-evidence-id",
        help="local BRAIN read-only observation ID; NEVER production authority")
    sim_dispatch_audit = sub.add_parser(
        "orchestration-simulation-dispatch-audit",
        help="read-only full Simulation write admission blockers; never dispatch")
    sim_dispatch_audit.add_argument("task_id")
    handoff = sub.add_parser(
        "orchestration-handoff",
        help="inspect prepared identity and existing domain model ledger without external calls")
    handoff.add_argument("task_id")
    recovery_check = sub.add_parser(
        "orchestration-recovery-check",
        help="read blocked task, Intent and model budget; never call BRAIN")
    recovery_check.add_argument("task_id")
    orchestration_status = sub.add_parser("orchestration-status", help="read a persisted orchestration task")
    orchestration_status.add_argument("task_id")
    pilot = sub.add_parser(
        "orchestration-local-pilot-regular",
        help="explicitly approved single-batch real Regular pilot; NOT production release")
    pilot.add_argument("task_id", help="existing fresh prepared Regular Task ID")
    pilot.add_argument("--allow-model-call", action="store_true",
                       help="approve real metered Lead/Executor model calls within configured policy")
    pilot.add_argument("--allow-brain-simulation", action="store_true",
                       help="approve at most one real BRAIN simulate_batch POST (1-8 variants)")
