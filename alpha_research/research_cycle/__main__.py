"""Manual, mock-only smoke entrypoint.

Usage:
    python -m alpha_research.research_cycle --config model.json \
      --fixtures '{...}' --research-id R1 --objective "demo" --region CHN
"""
import argparse
import json
from pathlib import Path
from alpha_research.application.model_factory import build_model_runtime
from alpha_research.application.task_composition import open_offline_checkpoints
from alpha_research.research_cycle.engine import OfflineResearchCycle, OfflineSimulationGateway
from alpha_research.research_cycle.durable import DurableOfflineResearchRunner


def main(argv=None):
    p = argparse.ArgumentParser(description="Offline mock-only research cycle")
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--fixtures", type=json.loads, required=True)
    p.add_argument("--research-id", required=True)
    p.add_argument("--objective", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--durable", action="store_true", help="enable persisted multi-round mock workflow")
    p.add_argument("--max-rounds", type=int, default=1)
    p.add_argument("--max-total-experiments", type=int, default=4)
    p.add_argument("--max-per-round", type=int, default=4)
    p.add_argument("--resume-blocked", action="store_true", help="explicitly resume after a safe, non-simulation failure")
    args = p.parse_args(argv)
    config = json.loads(args.config.read_text(encoding="utf-8"))
    model_cfg = config.get("model", config)
    if model_cfg.get("provider") != "role_router":
        p.error("offline cycle requires role_router model configuration")
    backends = model_cfg.get("backends", {})
    if not isinstance(backends, dict) or not backends or any(
            not isinstance(v, dict) or v.get("provider") != "mock"
            for v in backends.values()):
        p.error("offline cycle permits only mock model providers")
    fixtures = args.fixtures
    model = build_model_runtime(model_cfg)
    gateway = OfflineSimulationGateway(fixtures)
    if args.durable:
        with open_offline_checkpoints() as store:
            report = DurableOfflineResearchRunner(
                model, gateway, store,
                max_rounds=args.max_rounds,
                max_total_experiments=args.max_total_experiments,
                max_per_round=args.max_per_round,
            ).run(research_id=args.research_id, objective=args.objective,
                  region=args.region, resume_blocked=args.resume_blocked)
    else:
        if args.resume_blocked:
            p.error("--resume-blocked requires --durable")
        with open_offline_checkpoints() as store, store.claim(args.research_id):
            if store.read(args.research_id) is not None:
                p.error("research-id already exists")
            report = OfflineResearchCycle(model, gateway).run_once(
                research_id=args.research_id, objective=args.objective, region=args.region)
            store.save({"mode": "offline_mock", "request": {"research_id": args.research_id},
                        "status": "SINGLE_ROUND", "report": report})
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
