"""Local diagnostics and platform-read command argument definitions."""

def register_diagnostics_commands(sub):
    readiness = sub.add_parser(
        "preflight", help="check local research/model/BRAIN prerequisites without external calls")
    readiness.add_argument("--region",
                           help="planned research Region; conflicts with fixed scope are blocked")
    brain_read = sub.add_parser(
        "brain-readonly-check",
        help="explicit BRAIN read-only OPTIONS/GET connectivity and Region catalog check")
    brain_read.add_argument("--region", required=True)
    brain_read.add_argument("--delay", type=int, choices=(0, 1), required=True)
    brain_read.add_argument("--universe", required=True)
    brain_read.add_argument("--allow-brain-read", action="store_true",
                            help="authorize authentication and two read-only BRAIN calls")
    brain_read.add_argument("--record-evidence", action="store_true",
                            help="append local read result evidence; NO live authorization")
    read_evidence = sub.add_parser(
        "brain-read-evidence-status",
        help="inspect local read probe evidence; never contact BRAIN")
    read_evidence.add_argument("record_id")
