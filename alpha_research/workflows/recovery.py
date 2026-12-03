"""Route verified native receipts to the same completion services as execution."""


class WorkflowRecoveryService:
    def __init__(self, *, simulation, runs, super_completion, optimization_completion):
        self.simulation = simulation
        self.runs = runs
        self.super_completion = super_completion
        self.optimization_completion = optimization_completion

    def recover(self, intent_path):
        path = self.simulation.intents.resolve(intent_path)
        record = self.simulation.intents.load(path).snapshot
        workflow, run_id, batch_id = (
            record["workflow"],
            record["run_id"],
            record["batch_id"],
        )
        if workflow == "super":
            aggregate = self.runs.load_super(run_id)
            completion = self.super_completion
        elif workflow == "optimization":
            aggregate = self.runs.branch_for_intent(path, run_id=run_id)
            self.runs.source_details(aggregate.source)
            completion = self.optimization_completion
        else:
            raise ValueError("unsupported simulation intent workflow")
        execution = aggregate.execution
        if (
            execution.simulation_intent_ref != str(path)
            or execution.batch_id != batch_id
        ):
            raise ValueError("native aggregate disagrees with its recorded simulation")
        response, receipt = self.simulation.reconcile(
            path,
            response_path=path.with_name(
                f"{run_id}_{batch_id}_recovered_response.json"
            ),
            receipt_path=path.with_name(f"{run_id}_{batch_id}_recovered_readback.json"),
            source_alpha_id=aggregate.source.alpha_id
            if workflow == "optimization"
            else None,
        )
        result = completion.complete(
            aggregate, intent_path=path, response=response, receipt=receipt
        )
        return {**result, "reconciled": True}
