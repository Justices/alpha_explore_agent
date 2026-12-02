"""Regular Canary commands command argument definitions."""

def register_canary_commands(sub, path_argument):
    prep = sub.add_parser("canary-prepare", help="read-only prepare one pinned BRAIN canary")
    prep.add_argument("--plan-id", required=True)
    execute = sub.add_parser("canary-execute", help="post one explicitly authorized pinned Simulation")
    execute.add_argument("--plan-id", required=True)
    execute.add_argument("--allow-one-simulation", action="store_true")
    inspect = sub.add_parser("canary-status", help="inspect local single-shot reservation")
    inspect.add_argument("--plan-id", required=True)
    review = sub.add_parser("canary-review", help="offline verify saved canary evidence and metric gates")
    review.add_argument("--plan-id", required=True)
    diagnosis = sub.add_parser("canary-diagnose", help="offline analyze verified canary metrics and RA failures")
    diagnosis.add_argument("--plan-id", required=True)
    design = sub.add_parser(
        "canary-design", help="offline design static-contract candidates from failed Canary")
    design.add_argument("--plan-id", required=True)
    shortlist = sub.add_parser(
        "canary-shortlist", help="offline triage design by coverage and matching DataField alternatives")
    shortlist.add_argument("--plan-id", required=True)
    field_review = sub.add_parser(
        "canary-field-review",
        help="offline verify field coverage, semantic risks and alternative expression contracts")
    field_review.add_argument("--plan-id", required=True)
    decision = sub.add_parser(
        "canary-field-decision",
        help="offline determine whether verified field alternatives improve catalog coverage")
    decision.add_argument("--plan-id", required=True)
    distribution = sub.add_parser(
        "canary-distribution-audit",
        help="offline audit signed field/portfolio evidence; no remote calls")
    distribution.add_argument("--plan-id", required=True)
    distribution.add_argument("--evidence-dir", type=path_argument)
    recordsets = sub.add_parser(
        "canary-recordsets-observe",
        help="opt-in BRAIN GET-only Alpha recordset capture; never simulates")
    recordsets.add_argument("--plan-id", required=True)
    recordsets.add_argument("--allow-brain-read", action="store_true",
                            help="authorize only pinned Alpha and its listed recordset GETs")
    rs_review = sub.add_parser(
        "canary-recordsets-review",
        help="offline typed audit of immutable native Alpha recordset evidence")
    rs_review.add_argument("--plan-id", required=True)
    rs_review.add_argument("--evidence-path", type=path_argument, required=True)
    package = sub.add_parser(
        "canary-distribution-package",
        help="validate real local CSV exports, bind immutable checksums and run offline audit")
    package.add_argument("--plan-id", required=True)
    package.add_argument("--evidence-dir", type=path_argument)
    package.add_argument("--universe-source", required=True,
                         help="origin of universe.csv; record actual export provenance")
    package.add_argument("--signal-source", required=True,
                         help="origin of signal.csv; record actual export provenance")
    package.add_argument("--weights-source", required=True,
                         help="origin of weights.csv; record actual export provenance")
    package.add_argument("--universe-complete", action="store_true",
                         help="explicitly attest complete universe; no automatic inference")
    package.add_argument("--signal-exhaustive", action="store_true",
                         help="explicitly attest one signal row per universe instrument/date")
    package.add_argument("--weights-exhaustive", action="store_true",
                         help="explicitly attest complete portfolio weights for all included dates")
