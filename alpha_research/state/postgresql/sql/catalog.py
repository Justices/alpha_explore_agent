"""PostgreSQL statements for catalog."""

from dataclasses import dataclass

from . import Statement
from .projections import READS


READ_CATALOG_INPUT = Statement("""
    SELECT e.*, b.body
    FROM ar.research_evidence e JOIN ar.evidence_blob b USING(account_id,blob_ref,bytes_sha)
    WHERE e.account_id=%s AND e.project_id=%s AND e.evidence_id=%s
      AND e.owner_kind=%s AND e.owner_id=%s AND e.usage_key=%s AND e.retention_key=%s
""")
READ_MEMBERS = Statement("""
    SELECT member_key, member_pos, source_ordinal, definition_sha FROM ar.evidence_member
    WHERE account_id=%s AND evidence_id=%s ORDER BY member_pos
""")

# All fragments are closed sets of schema identifiers. Values always use parameters.
_PARTITIONS = {
    "datasets": (READS["dataset_catalog"], "scope_id",
                 """dataset_key,dataset_id,name,description,category_id,category_name,
                    subcategory_id,subcategory_name,date_coverage,coverage,value_score,
                    user_count,alpha_count,field_count,pyramid_multiplier,underutilized,
                    theme_ids,date_updated,to_jsonb(research_papers) AS research_papers,
                    ordinal,definition_sha"""),
    "fields": (READS["field_catalog"], "dataset_key",
               """field_id,storage_type,description,date_coverage,coverage,user_count,
                  alpha_count,pyramid_multiplier,underutilized,theme_ids,theme_flag,
                  date_created,units,invalid_keys,ordinal,definition_sha"""),
    "operators": ("ar.platform_operator", None,
                  """operator_name,category,scopes,definition,description,documentation,
                     access_level,ordinal,definition_sha"""),
    "themes": ("ar.platform_theme", None,
               """theme_id,name,multiplier,power_pool,announcement_date,start_date,end_date,
                  requirements,to_jsonb(recommended_datasets) AS recommended_datasets,
                  to_jsonb(recommended_articles) AS recommended_articles,
                  multiplier_description,ordinal,definition_sha"""),
}
DOCUMENTS = {
    "datasets": Statement("SELECT datasets_bytes AS body FROM ar.platform_scope WHERE account_id=%s AND scope_id=%s"),
    "fields": Statement("""
        SELECT d.fields_bytes AS body FROM ar.platform_dataset d JOIN ar.platform_scope s USING(scope_id)
        WHERE s.account_id=%s AND d.dataset_key=%s
    """),
    "operators": Statement("SELECT operators_bytes AS body FROM ar.platform_account WHERE account_id=%s"),
    "settings": Statement("SELECT settings_bytes AS body FROM ar.platform_account WHERE account_id=%s"),
    "themes": Statement("SELECT themes_bytes AS body FROM ar.platform_account WHERE account_id=%s"),
}


@dataclass(frozen=True)
class Partition:
    page: Statement
    count: Statement


def _partition(kind):
    table, column, columns = _PARTITIONS[kind]
    filters = "account_id=%s" + (f" AND {column}=%s" if column else "")
    return Partition(
        Statement(f"SELECT {columns}, count(*) OVER () AS total_matches "
                  f"FROM {table} WHERE {filters} ORDER BY ordinal LIMIT %s OFFSET %s"),
        Statement(f"SELECT count(*) AS n FROM {table} WHERE {filters}"),
    )


PARTITIONS = {kind: _partition(kind) for kind in _PARTITIONS}

SETTINGS = Statement("""
    SELECT setting_key,instrument_type,region,choices,value_type,
           min_value,max_value,default_value
    FROM ar.platform_simulation_setting WHERE account_id=%s
    ORDER BY setting_key,instrument_type,region
""")
