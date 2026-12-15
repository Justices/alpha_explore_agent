"""Status, execution trace and maintenance command argument definitions."""
import argparse

def register_maintenance_commands(sub):
    trace = sub.add_parser(
        "orchestration-execution-trace",
        help="verify and inspect the complete local Task/model/domain evidence chain; read-only")
    trace.add_argument("task_id")
    sub.add_parser("status", help="inspect local state without platform access")
    sync_cache = sub.add_parser("sync-backtest-cache", help="index completed BRAIN IS and OS history")
    sync_cache.add_argument("--brain-credentials-stdin", action="store_true", help=argparse.SUPPRESS)
    tags = sub.add_parser("tag-alpha", help="preview or explicitly apply a verified local tag plan")
    tags.add_argument("alpha_id")
    tags.add_argument("--apply", action="store_true", help="apply the reviewed changes to BRAIN")
    tags.add_argument("--diagnostic", action="store_true", help="include audit diagnostic name and color")
    tags.add_argument("--brain-credentials-stdin", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("rebuild-pools", help="rebuild global Candidate/Preferred index without BRAIN requests")
    sub.add_parser("stop", help="block new simulations")
    sub.add_parser("resume", help="clear the stop flag by explicit command")
