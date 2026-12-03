"""CLI adapter for the local, read-only status projection."""
import json

from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.state.records import ResearchRecordStore
from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.application.queries.research.service import build_status_report


def run_status_command(args, root, stop_flag):
    report = build_status_report(
        args, root, stop_flag,
        candidate_pool_type=CandidatePool,
        record_store_type=ResearchRecordStore,
        policy_hash_fn=policy_hash,
        campaign_can_resume_fn=campaign_can_resume,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0
