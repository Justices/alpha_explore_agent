"""Append-only offline research checkpoints, isolated from live tasks."""

from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.state.postgresql.tasks import result, task_transaction
from alpha_research.state.sealed import seal_state


class OfflineCheckpoints:
    def __init__(self, database):
        self.database = database

    def claim(self, research_id):
        return self.database.owner(scope=("offline_cycle", research_id))

    def read(self, research_id):
        with task_transaction(self.database, readonly=True) as session:
            return result(session, "SELECT ar.offline_checkpoint(%s,%s,%s,NULL,NULL) AS result",
                          research_id)["state"]

    def save(self, state):
        sealed = seal_state(dict(state))
        with task_transaction(self.database) as session:
            result(session, "SELECT ar.offline_checkpoint(%s,%s,%s,%s,%s) AS result",
                   state["request"]["research_id"], state.get("state_sha256"), canonical_json_bytes(sealed))
        state["state_sha256"] = sealed["state_sha256"]
