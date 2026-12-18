"""Derive Dataset coverage without confusing recovery stops with spent budgets."""

from collections import Counter

from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign


class CampaignCoverageProjection:
    def __init__(self, state):
        self.state = state
        self.dataset_limit = state.get("request", {}).get("max_batches")
        self.dataset_used = Counter()
        if type(self.dataset_limit) is int and self.dataset_limit > 0:
            campaign = RegularCampaign(state)
            self.dataset_used.update(
                state["items"][campaign.schedule[attempt - 1]]["dataset_id"]
                for attempt in campaign.settled_attempts()
            )

    def _remaining_status(self, dataset_id):
        if (type(self.dataset_limit) is int and self.dataset_limit > 0
                and self.dataset_used[dataset_id] >= self.dataset_limit):
            return "skipped_budget"
        status = self.state["status"]
        if status == "simulation_budget_exhausted":
            return "skipped_budget"
        if status in {"budget_complete", "scope_complete", "partial"}:
            budget = self.state.get("budget", {})
            limit = budget.get("limits", {}).get("batches")
            used = budget.get("used", {}).get("batches")
            if (type(limit) is int and type(used) is int
                    and limit > 0 and used >= limit
                    and self.state.get("active_item") is None):
                return "skipped_budget"
            return "unexamined"
        if status in {"unresolved", "user_stopped"}:
            return "unexamined"
        return "eligible"

    def summarize(self):
        state = self.state
        groups = {}
        completed = {entry["item_index"] for entry in state["completed"]}
        fully_completed = {
            entry["item_index"] for entry in state["completed"]
            if entry.get("field_research_status") != "partial"
        }
        failures = {}
        for failure in state.get("failures", []):
            failures.setdefault(failure["item_index"], []).append(failure)
        running = {row["item_index"] for row in state.get("running_batches", [])}
        pending = {row["item_index"] for row in state.get("pending_batches", [])}
        for entry in state.get("pending_batches", []):
            failures.setdefault(entry["item_index"], []).append(entry)
        for index, item in enumerate(state["items"]):
            group = groups.setdefault(item["dataset_id"], {
                "dataset_id": item["dataset_id"], "combinations": [],
                "completed_batches": 0, "status": "eligible",
            })
            if item["dataset_id"] in state.get("dataset_blocks", {}) or index in pending:
                status = "unresolved"
                group["status"] = "unresolved"
            elif index == state.get("active_item") or index in running:
                status = state["status"]
                group["status"] = status
            elif index in completed:
                status = "completed" if index in fully_completed else "partial"
                if status == "partial" and group["status"] == "eligible":
                    group["status"] = "partial"
            elif index in failures:
                status = "unresolved"
                group["status"] = "unresolved"
            else:
                status = self._remaining_status(item["dataset_id"])
            group["combinations"].append({
                "region": item["region"], "delay": item["delay"],
                "universe": item["universe"], "status": status,
                "failure_history": failures.get(index, []),
            })
        for entry in state["completed"]:
            groups[entry["dataset_id"]]["completed_batches"] += 1
        for group in groups.values():
            remaining_status = self._remaining_status(group["dataset_id"])
            review = state.get("dataset_reviews", {}).get(group["dataset_id"])
            if review:
                group["dataset_review"] = review
            if group["status"] != "eligible":
                continue
            if all(item["status"] == "completed" for item in group["combinations"]):
                group["status"] = "covered"
            elif remaining_status == "skipped_budget":
                group["status"] = "partial_budget"
            elif remaining_status == "unexamined":
                group["status"] = "partial" if group["completed_batches"] else "unexamined"
        return [groups[key] for key in sorted(groups)]
