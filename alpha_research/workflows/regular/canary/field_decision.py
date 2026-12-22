RESEARCH_MATERIAL_GAIN = 0.05

def _semantic_group(record):
    facts = record["semantics"]
    field_id = record["field_id"]
    measure = facts["catalog_measure_clue"]
    direction = facts["directionality_clue"]
    if measure == "revision_count":
        return "COUNT_" + direction.upper()
    if measure == "revision_ratio":
        return ("RATIO_TO_CONSENSUS" if "to_consensus" in field_id
                else "OTHER_REVISION_RATIO")
    if "revision_value" in field_id:
        return "REVISION_VALUE_UNVERIFIED_UNITS"
    return "OTHER_UNVERIFIED_MEASURE"
