"""Minimum service roles for an action. Database authorization remains authoritative."""


FULL_RESEARCH_COMMANDS = frozenset({"start", "resume", "continue"})


def required_roles(command, target=None, *, mode=None):
    if command == "reconcile":
        return frozenset({"TASK_READ"} if mode == "profile" else {"TASK_READ", "OBSERVER"})
    if command == "delete":
        return frozenset({"TASK_READ", "CLEANUP"})
    roles = {"TASK_READ", "SUPERVISOR"}
    if command in {"resume-queue", "pause"}:
        roles.add("CONTROL")
    elif command in {"abandon_group", "settle_probe", "settle_batch"}:
        roles.add("DISPOSITION")
    elif command in FULL_RESEARCH_COMMANDS:
        if mode == "profile":
            roles.update(("PROFILE", "MODEL"))
        elif mode == "field_prestudy":
            roles.update(("DISPATCH", "RUNTIME", "TAGS", "READ"))
        else:
            roles.update(("DISPATCH", "RUNTIME", "REVIEW", "MODEL", "TAGS", "READ"))
    elif command in {"attribute", "attribution"}:
        roles.update(("DISPATCH", "MODEL"))
    elif command in {"batch", "prestudy", "intent"}:
        steps = target.get("steps", ()) if isinstance(target, dict) else ()
        if command == "intent" or steps not in (["tag"], ["review"], ["attribution", "settle"], ["settle"]):
            roles.add("RUNTIME")
        if steps not in (["tag"], ["review"]):
            roles.add("DISPATCH")
        for step, role in (("tag", "TAGS"), ("review", "REVIEW"), ("attribution", "MODEL")):
            if step in steps:
                roles.add(role)
    elif command not in {"rename", "stop", "check-queue"}:
        raise ValueError("Unknown task action")
    return frozenset(roles)
