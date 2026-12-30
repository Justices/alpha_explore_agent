"""Presentation of PostgreSQL simulation rows shared by lists and comparison."""


def simulation_result(row):
    # browser_page joins alpha_result only for READ_BACK. The row id alone can
    # also identify a pending group, and members is a count, not a member list.
    if row["status"] != "READ_BACK":
        evidence = "INTENT_ONLY"
    elif row["alpha_id"] and row["evidence_id"] and row["id"] == row["result_id"]:
        evidence = "VERIFIED_LOCAL_READBACK"
    else:
        evidence = "READBACK_UNVERIFIED"
    metrics = {key: row[key] for key in ("sharpe", "fitness", "turnover")} if evidence == "VERIFIED_LOCAL_READBACK" else {}
    return {**row, "evidence_status": evidence, "metrics": metrics}
