"""PostgreSQL statements for catalog."""

from dataclasses import dataclass

from . import Statement


READ_CATALOG_INPUT = Statement("SELECT * FROM ar.read_catalog_input(%s,%s,%s,%s,%s,%s,%s)")
FREEZE_CATALOG_INPUT = Statement("SELECT ar.freeze_catalog_input(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::text[]) AS id")

# All fragments are closed sets of schema identifiers. Values always use parameters.
_PARTITIONS = {
    "settings": ("ar.current_scope_options", "account_id",
                 "scope_id,instrument_type,region,delay,universe,neutralizations",
                 "instrument_type,region,delay,universe"),
    "datasets": ("ar.current_dataset", "scope_id",
                 """dataset_key,dataset_id,name,description,category_id,category_name,
                    subcategory_id,subcategory_name,date_coverage,coverage,value_score,
                    user_count,alpha_count,field_count,pyramid_multiplier,underutilized,
                    theme_ids,date_updated,to_jsonb(research_papers) AS research_papers,
                    ordinal,definition_sha""", "ordinal"),
    "fields": ("ar.platform_field", "dataset_key",
               """field_id,storage_type,description,date_coverage,coverage,user_count,
                  alpha_count,pyramid_multiplier,underutilized,theme_ids,
                  coalesce(cardinality(theme_ids)>0,theme_flag) AS has_theme,
                  date_created,units,invalid_keys,ordinal,definition_sha""", "ordinal"),
    "operators": ("ar.platform_operator", "account_id",
                  """operator_name,category,scopes,definition,description,documentation,
                     access_level,ordinal,definition_sha,operator_name||'#'||definition_sha AS member_key""",
                  "ordinal"),
    "themes": ("ar.platform_theme", "account_id",
               """theme_id,name,multiplier,power_pool,announcement_date,start_date,end_date,
                  requirements,to_jsonb(recommended_datasets) AS recommended_datasets,
                  to_jsonb(recommended_articles) AS recommended_articles,
                  multiplier_description,ordinal,definition_sha""", "ordinal"),
}
_DOCUMENTS = {
    "datasets": ("platform_scope", "scope_id", "datasets_bytes"),
    "fields": ("platform_dataset", "dataset_key", "fields_bytes"),
    "operators": ("platform_account", "account_id", "operators_bytes"),
    "settings": ("platform_account", "account_id", "settings_bytes"),
    "themes": ("platform_account", "account_id", "themes_bytes"),
}


@dataclass(frozen=True)
class Partition:
    page: Statement
    count: Statement
    document: Statement


def _partition(kind):
    table, column, columns, order = _PARTITIONS[kind]
    source, key, data = _DOCUMENTS[kind]
    return Partition(
        Statement(f"SELECT {columns}, count(*) OVER () AS total_matches "
                  f"FROM {table} WHERE {column}=%s ORDER BY {order} LIMIT %s OFFSET %s"),
        Statement(f"SELECT count(*) AS n FROM {table} WHERE {column}=%s"),
        Statement(f"SELECT {data} AS body FROM ar.{source} WHERE {key}=%s"),
    )


PARTITIONS = {kind: _partition(kind) for kind in _PARTITIONS}

SCOPE = Statement("""
    SELECT scope_id, observed_at AS settings_at
    FROM ar.current_scope_options WHERE account_id=%s AND instrument_type='EQUITY'
      AND region=%s AND delay=%s AND universe=%s
""")
DATASET = Statement("""
    SELECT scope_id, dataset_key, settings_at, datasets_at, source_consistent
    FROM ar.current_dataset WHERE account_id=%s AND instrument_type='EQUITY'
      AND region=%s AND delay=%s AND universe=%s AND dataset_id=%s
""")
STATUS = Statement("""
    SELECT observed_at, observed_at + interval '168 hours' AS expires_at,
           ar.catalog_fresh_at(observed_at,t,'choice') AS choice_fresh,
           ar.catalog_fresh_at(observed_at,t,'snapshot') AS snapshot_fresh,
           ar.catalog_fresh_at(settings_at,t,'choice') AS scope_fresh,
           ar.catalog_fresh_at(datasets_at,t,'choice') AS dataset_fresh,
           ar.catalog_fresh_at(settings_at,t,'snapshot') AS scope_snapshot_fresh,
           ar.catalog_fresh_at(datasets_at,t,'snapshot') AS dataset_snapshot_fresh
    FROM ar.platform_catalog
    CROSS JOIN (SELECT transaction_timestamp() AS t,
                       %s::timestamptz AS settings_at, %s::timestamptz AS datasets_at) times
    WHERE account_id=%s AND kind=%s AND catalog_id=%s
""")
SETTINGS = Statement("""
    SELECT setting_key,instrument_type,region,choices,value_type,
           min_value,max_value,default_value
    FROM ar.platform_simulation_setting WHERE account_id=%s
    ORDER BY setting_key,instrument_type,region
""")
PUBLISH = Statement("""
    SELECT ar.publish_catalog(%s,%s,%s,%s,%s,%s,%s::jsonb,%s,true) AS observed_at
""")
