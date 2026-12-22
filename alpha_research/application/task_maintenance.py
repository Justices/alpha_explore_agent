def local_deletion_allowed(row):
    """Use observed local execution, independent of the research outcome."""
    return (row.get("status") not in {"running", "recovering"}
            and not row.get("old_process_may_be_running")
            and not row.get("reserved_slots"))
