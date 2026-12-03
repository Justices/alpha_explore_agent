"""Verify a transport connection against its durable admitted task."""


class TaskConnectionAdmission:
    def __init__(self, tasks):
        self.tasks = tasks

    def workspace(self, task_id, *, launch_id, runtime_id, slots):
        manifest = self.tasks.load(task_id)
        if (
            manifest.get("task_id") != task_id
            or manifest.get("slots") != slots
            or manifest.get("runtime_id") != runtime_id
            or not isinstance(launch_id, str)
            or manifest.get("launch_id") != launch_id
            or manifest.get("status") not in {"running", "recovering"}
        ):
            raise ValueError("task not admitted")
        return self.tasks.binding(task_id).root
