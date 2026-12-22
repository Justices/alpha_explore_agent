"""Current catalog projections. No transport, historical lookup or cache repair."""

from dataclasses import replace

from alpha_research.domain.catalog_storage import CatalogStorageError, CatalogVersion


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


def _partition(session, key):
    if key.region is None:
        return session.account_id, None, {}
    params = (session.account_id, key.region, key.delay, key.universe)
    if key.kind == "datasets":
        parent = session.connection.execute(
            """SELECT scope_id, observed_at AS settings_at
               FROM ar.current_scope_options WHERE account_id=%s AND instrument_type='EQUITY'
                 AND region=%s AND delay=%s AND universe=%s""", params,
        ).fetchone()
    else:
        parent = session.connection.execute(
            """SELECT scope_id, dataset_key, settings_at, datasets_at, source_consistent
               FROM ar.current_dataset WHERE account_id=%s AND instrument_type='EQUITY'
                 AND region=%s AND delay=%s AND universe=%s AND dataset_id=%s""",
            (*params, key.dataset_id),
        ).fetchone()
    if parent is None:
        raise CatalogStorageError("CATALOG_PARENT_NOT_FOUND")
    scope_id = parent.pop("scope_id")
    return parent.pop("dataset_key", scope_id), scope_id, parent


class CatalogQueries:
    def __init__(self, session):
        self._session = session

    def status(self, key):
        session = self._session
        catalog_id, scope_id, parent = _partition(session, key)
        facts = session.connection.execute(
            """SELECT observed_at, observed_at + interval '168 hours' AS expires_at,
                      ar.catalog_fresh_at(observed_at,t,'choice') AS choice_fresh,
                      ar.catalog_fresh_at(observed_at,t,'snapshot') AS snapshot_fresh,
                      ar.catalog_fresh_at(settings_at,t,'choice') AS scope_fresh,
                      ar.catalog_fresh_at(datasets_at,t,'choice') AS dataset_fresh,
                      ar.catalog_fresh_at(settings_at,t,'snapshot') AS scope_snapshot_fresh,
                      ar.catalog_fresh_at(datasets_at,t,'snapshot') AS dataset_snapshot_fresh
               FROM ar.platform_catalog
               CROSS JOIN (SELECT transaction_timestamp() AS t,
                                  %s::timestamptz AS settings_at, %s::timestamptz AS datasets_at) times
               WHERE account_id=%s AND kind=%s AND catalog_id=%s""",
            (parent.get("settings_at"), parent.get("datasets_at"),
             session.account_id, key.kind, catalog_id),
        ).fetchone()
        if facts is None:
            raise CatalogStorageError("CATALOG_NOT_FOUND")
        version = CatalogVersion(session.project_id, session.account_id, session.source_type,
                                 key, catalog_id, facts.pop("observed_at"), scope_id)
        for column, label in (("settings_at", "scope"), ("datasets_at", "dataset")):
            if column not in parent:
                del facts[label + "_fresh"], facts[label + "_snapshot_fresh"]
        consistent = parent.get("source_consistent", True) is True
        return version, {
            **parent, **facts, "complete": version.observed_at is not None,
            "catalog_fresh": consistent and facts["choice_fresh"]
            and facts.get("scope_fresh", True) and facts.get("dataset_fresh", True),
            "catalog_snapshot_fresh": consistent and facts["snapshot_fresh"]
            and facts.get("scope_snapshot_fresh", True) and facts.get("dataset_snapshot_fresh", True),
        }

    def document(self, key, *, choice=False):
        import json

        version, facts = self.status(key)
        if not facts["catalog_fresh" if choice else "catalog_snapshot_fresh"]:
            raise CatalogStorageError("CATALOG_NOT_CURRENT")
        table, column, data = {
            "datasets": ("platform_scope", "scope_id", "datasets_bytes"),
            "fields": ("platform_dataset", "dataset_key", "fields_bytes"),
            "operators": ("platform_account", "account_id", "operators_bytes"),
            "settings": ("platform_account", "account_id", "settings_bytes"),
            "themes": ("platform_account", "account_id", "themes_bytes"),
        }[key.kind]
        row = self._session.catalog_row(version, f"SELECT {data} AS body FROM ar.{table} WHERE {column}=%s",
                                        (version.catalog_id,))
        if not row or not row["body"]:
            raise CatalogStorageError("CATALOG_NOT_OBSERVED")
        return version, json.loads(row["body"])

    def read_current(self, key, *, limit=100, offset=0):
        if type(limit) is not int or not 1 <= limit <= 1000 or type(offset) is not int or offset < 0:
            raise CatalogStorageError("INVALID_CATALOG_PAGE")
        version, facts = self.status(key)
        if not facts["complete"]:
            return {"version": version, **facts, "rows": None, "total": None}
        table, column, columns, order = _PARTITIONS[key.kind]
        connection = self._session.connection
        rows = connection.execute(
            f"""SELECT {columns}, count(*) OVER () AS total_matches
                FROM {table} WHERE {column}=%s ORDER BY {order} LIMIT %s OFFSET %s""",
            (version.catalog_id, limit, offset),
        ).fetchall()
        if rows:
            total = rows[0]["total_matches"]
            for row in rows:
                del row["total_matches"]
        elif offset:
            total = connection.execute(
                f"SELECT count(*) AS n FROM {table} WHERE {column}=%s", (version.catalog_id,),
            ).fetchone()["n"]
        else:
            total = 0
        if key.kind == "settings":
            facts["parameters"] = connection.execute(
                """SELECT setting_key,instrument_type,region,choices,value_type,
                          min_value,max_value,default_value
                   FROM ar.platform_simulation_setting WHERE account_id=%s
                   ORDER BY setting_key,instrument_type,region""", (version.account_id,),
            ).fetchall()
        return {"version": version, **facts, "rows": rows, "total": total}


class CatalogPublisher:
    def __init__(self, session):
        self._session = session

    def publish_catalog(self, version, document):
        if version.key != document.key:
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        result = self._session.catalog_row(
            version,
            """SELECT ar.publish_catalog(%s,%s,%s,%s,%s,%s,%s::jsonb,%s,true) AS observed_at""",
            (version.account_id, version.key.kind, version.catalog_id, version.observed_at,
             document.observed_at, document.raw, document.members_json, document.count),
        )
        return replace(version, observed_at=result["observed_at"])
