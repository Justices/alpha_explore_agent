"""Upgrade a recognized legacy catalog only after an independent, matching restoration."""

from datetime import datetime

from alpha_research.state.fingerprint import fingerprint_json

from .deployment import (catalog_digest, deployment_checks, inspect_schema, publish_release, script_body,
                         script_manifest)
from .migration import OWNERS, capture, compare, discrepancies, queued_commands
from .pool import Queries
from .sql import Statement, deployment, inventory, upgrade


# Original scripts, after LF normalization and the fixed deployment role substitutions.
# Operators supply their retained release media. Never infer an old release from a table count.
BASELINE = {
    "research_schema": "51f0ca5e59a827c237e44c93b251c0d5e338edcfc01bc150fb5efe59014b7f41",
    "catalog_access": "cfddffacffb5f883fe9506a74dc9d0128f97c5184209df2e1e10c5e5042cd99c",
    "task_service": "5f1aec80b456dd7afb99a064ac78bae8991c694faabc12b854e3bfc68c3e3efc",
    "batch_service": "ec6b8dd88bc7f9056c2bc0e5e91746b15eed68ce1366295586a96f9c8546c9bc",
    "model_service": "44c72cfeb74ec34470f4908bbc9d113ab22cf428f78acb3acced91352be35971",
    "simulation_service": "c7f8efaa7282402da3b8464e2fe2b26bc2b28dc9c3d772908258564126afba28",
    "profile_service": "2a6d6420dbee34894fd7222f98038bc1df5d73368365e96506df645c5305e203",
    "workbench_service": "57de3e1eca286414bbc0cf69f3cc4b6025e4609f7ee0904e165ae4f62d01eebe",
    "auxiliary_service": "1e23948aeb3e8f3151b569ef5918916677f7431e8d76f4db094a4ed33bfa7620",
    "knowledge_service": "b44f07775da32b84625e5dbbb1c642a01fbee8983d51d0fd0c975797b4f54765",
    "task_access": "7172d176db54f7e8f05d2dd32909848548125473c805f249948c8a1caed3360f",
    "brain_workspace_access": "b9b4c874bdee4487c5043d563964a10b2041538b2a7f18df898b69a100c4e157",
}


REVISION_TWO = {
    "research_schema": "09d9255a2fed7c58c1448f8d21677a115ba4cc21ea57465a7b54b5acd5c31664",
    "catalog_access": "cfddffacffb5f883fe9506a74dc9d0128f97c5184209df2e1e10c5e5042cd99c",
    "task_service": "e0f3110fc2504dbb21a6431e6287b0cb9a916da91bdc7841c018119f3f631b70",
    "batch_service": "3afbf63399f026e28a95b01fa2a4191e354e3516831c2a0d3497a113ecfe37ee",
    "model_service": "bdcc5c9d8631d10e6d7c33513d724f7471df1214286380187ca9c05c5c5e4c96",
    "simulation_service": "2efa254df375be51358dd921fb2925b9534b1fc97298047c8f99cb6b69e3fdc0",
    "profile_service": "9908e5e390b33b21fff8d32b5e4567dc478c0828a66f6446d765ef5234977a7e",
    "workbench_service": "8e042766415d428a584b03f36f9de8e4b565638713864a4a1718a2d918ab16b4",
    "auxiliary_service": "2ccd467165d904f5f2040d859e1f0db6e82981ffcc1f450f3ab7264697460d97",
    "knowledge_service": "70f45671e258b5e893ecb994a9291eb8fd6d2ced8c5797853030bebf771fbef1",
    "task_access": "7017026ebc37ea1e3c58cda1b9e0644e7526e03f5cd04114bb8bb349f2cc76e5",
    "brain_workspace_access": "b9b4c874bdee4487c5043d563964a10b2041538b2a7f18df898b69a100c4e157"
}

# The first revision-three media used the same table layout and execution
# contract. Match all scripts, not just that revision number, before refreshing.
PRIOR_THREE = {
    **REVISION_TWO,
    "research_schema": "aa64462c95c440492dbd0ede852f8ff5c265dd647284bf87d87ae0f4e09179ce",
    "task_service": "85850a2f59846cb21766f170e298ba40fddd1ad96e5cee8e798daa6e7771080c",
    "model_service": "0a2ed5793bcf16a9ebc6fcd16f71ae641b86258fee1154b216478846d81ae492",
    "simulation_service": "5e5f8e96d58b794ed604a8470128396722451f159248530b856c2f4c3f964646",
    "profile_service": "1c30232944bb4167a309121f0561dc2f2a030838529406f967696514752782ed",
    "workbench_service": "0fc09a38c89f8ed397bc1ecb3078a26f85d3b9c6a51d23577c503116f0c741db",
    "task_access": "94d9cbac3fe398ad864668bb5417d91bbeb453af0aac8d06a97b2dd7507a32b3",
}
PACKAGED_THREE = {
    **PRIOR_THREE,
    "simulation_service": "b89cf5dd9e69a97f28360aecbba36267662bea9db0ee6c44f3f513d8e55b9e50",
}


# Last v3 media before the Regular scope and Dataset settlement changes.
REGULAR_V5_MEDIA = {
    **PACKAGED_THREE,
    "research_schema": "0e509f2f3113c4145748800258ef0afad42abf0afda1aa0d6e188f0bc90ee94e",
    "task_service": "472b74a5bb90edf93e9a1db393c496a982c816369691a230f9c3ae2dfe2d1643",
    "model_service": "5d5f89f38aa4bcbec914ebfb98a15c62f3edb15847c113a8a5793f63c7f7d70f",
    "simulation_service": "e703b6e735bd2315b8ee3e113ed80d064a4f95181074a375f9ff1386b9783cc3",
    "profile_service": "901802a0f02811ee4eb64f0ffb1f7d5b83d32ca0dc69fe0491242340f6df9ef7",
    "workbench_service": "a4893c139bcf9ef77b28421d46c39e662a31a222deded5b848f7586ba366c7ba",
    "task_access": "7ea84ae2af2293dec6c903f62629e5a72e34a1eebaab742342b5263c32a829e1",
}


SERIAL_MODEL_MEDIA = {
    **REGULAR_V5_MEDIA,
    "research_schema": "596ededf4e1066419e439cfddb94707844a110af11c2cf94198eb16ddaed84f8",
    "task_service": "105fc4b3d2bf278038ee4a00902ef5a77426b646fc33b19a7ba458fc82ac177d",
    "batch_service": "fc8cca239a4049876d5a04a26f40c7b2fc6da55e45f092fd2403f5a5ca479c14",
    "model_service": "95d4b3c1b57509e0c2d0c709af0f175808083971f019fc1c1b24c845f4121375",
    "task_access": "a9c58dbfae630a0caa289b39cca492ba9951ddf82666417ca81767e77c0abbee",
}


NATIVE_V5_MEDIA = {
    **SERIAL_MODEL_MEDIA,
    "research_schema": "b644ab8acf6eec0a514249a3339c20293c744e2ca6e6705318a07a232182963c",
    "catalog_access": "5c7fe58ffe7a8445ece9dd456b038405bf86effb3ed3ce59086e6e0fd4cadc10",
    "model_service": "769a76df6f730387bf3ffbcf3d258808b98302db541b8110240d7e08503ea6dc",
    "workbench_service": "36a9caf361b0f3cad22af45b065a4bc0d91cd5bfc291eb10d0b333879d0fe666",
    "auxiliary_service": "062fd3bb4e9c435284a76367e7b9b557355a9a21b7edaec9895e42fda2b831f3",
    "knowledge_service": "596e5172b331460738fa1471b1a9a5b0866552d725c65e8318b3ee4c1e7ef266",
    "task_access": "17c0227757417b99a3b16e9196f61b54bc1f5195435b18f11f6579a99c162830",
}


GOAL_PREDECESSOR = {
    **NATIVE_V5_MEDIA,
    "research_schema": "8dad273ac0d08e04817e8d2f05f24ac485988368b62ab48ed2903903d398348f",
    "batch_service": "456319f3924a13b89d8308320b717d4e541bdcc76f3ead5ad2d0ad961a35b4e5",
    "profile_service": "173100acc1cda5ed78474e2c6f823e34b34de9ab5b402decb012a8f40a99b8bb",
    "workbench_service": "8ed100231de9863716319512415aef92d04008a0a95e5950f4b3f3edee217849",
}


# First v6 release. The amended session drain retains its schema and execution identity.
INITIAL_V6_MEDIA = {
    **GOAL_PREDECESSOR,
    "research_schema": "cbdd9a67659d1d4644bf2efe3719e76eb2a2797a278db0ad3a326dadaeadd17c",
    "task_service": "ddffad94b2a3ae5dc434cabe51c5f67f4f1c0adf4f70f545a35b17948a77f023",
    "batch_service": "acd96d72fed30925887f4d61db76f253e67134f717f32545f8586af00667ef01",
    "simulation_service": "95bde3c60ca5a13d1c3d995ba969724ed3d90fb2761779e68fc91cfa59940def",
    "task_access": "581cf6f1cdccdd3f6d4dc0f8efdac0bfb19396cc928ab7d86ea664dd2b6075ef",
}


def baseline_scripts(scripts):
    if script_manifest(scripts) != [{"name": k, "sha256": v} for k, v in BASELINE.items()]:
        raise ValueError("Unrecognized legacy script set")
    return tuple(Statement(script_body(source)) for _, source in scripts)


def _reference(connection, roles, statements):
    """Build both reference catalogs in an empty isolated database, always rolling them back."""
    with connection.transaction(force_rollback=True):
        queries = Queries(connection)
        deployment_checks(connection, queries, roles)
        if (any(queries.one(deployment.SCHEMAS)) or queries.one(inventory.REGISTRY)[0] is not None
                or queries.one(inventory.REHEARSAL)[0]):
            raise ValueError("An empty reference database is required")
        for statement in statements:
            queries.run(statement)
        return catalog_digest(queries)


def _review_queue(queries, original):
    """Run after the new functions are installed, before the new target exists."""
    current = queued_commands(queries)
    if ([dict(item, eligible=None) for item in current] != [dict(item, eligible=None) for item in original]
            or any(row["eligible"] is None or row["execution_observed"] for row in current)):
        raise ValueError("Queued commands cannot be reconciled")
    return [dict(item, disposition="normal_checks" if item["eligible"] else "hold_original",
                 basis="queue_eligible" if item["eligible"] else "incompatible_or_ineligible")
            for item in current]


def upgrade_schema(source, restored, reference, *, roles, scripts, legacy_scripts):
    """One transaction, no online traffic. The original execution version and receipts are untouched."""
    status = inspect_schema(source, scripts=scripts)
    if status["state"] == "active":
        return {**status, "changed": False}
    replacing = None
    revision = status.get("revision")
    if revision in (2, 3):
        media = script_manifest(legacy_scripts)
        approved = (REVISION_TWO,) if revision == 2 else (
            PRIOR_THREE, PACKAGED_THREE, REGULAR_V5_MEDIA, SERIAL_MODEL_MEDIA, NATIVE_V5_MEDIA, GOAL_PREDECESSOR, INITIAL_V6_MEDIA,
        )
        if all(media != [{"name": k, "sha256": v} for k, v in release.items()] for release in approved):
            raise ValueError("Unrecognized revision two release" if revision == 2 else "Unrecognized revision three release")
        prior = inspect_schema(source, scripts=legacy_scripts, expected_revision=revision)
        if prior["state"] != "active" or set(prior["roles"]) != set(roles):
            raise ValueError("Unverified prior registration")
        replacing = prior["target"]
        legacy = tuple(Statement(script_body(text)) for _, text in legacy_scripts)
    elif status["state"] == "unregistered":
        legacy = baseline_scripts(legacy_scripts)
    else:
        raise ValueError("Unrecognized or incomplete release")
    current = [(name, script_body(source)) for name, source in scripts]
    prior_sha = _reference(reference, roles, legacy)
    if prior_sha != status["catalog_sha"]:
        raise ValueError("The source differs from the approved legacy catalog")
    required_sha = _reference(reference, roles, (Statement(sql) for _, sql in current))
    comparison = compare(source, restored)
    base = comparison["source"]
    if not comparison["verified"] or base["data"]["catalog_sha"] != prior_sha:
        raise ValueError("The independent restore could not be verified")
    with source.transaction():
        queries = Queries(source)
        deployment_checks(source, queries, roles)
        queries.run(inventory.ADMIN_LOCK)
        if queries.one(inventory.REHEARSAL)[0]:
            raise ValueError("A rehearsal database cannot be an upgrade source")
        queries.run(upgrade.lock_business(sorted(OWNERS)))
        if queries.one(inventory.ACTIVE_USERS)[0] or queries.one(inventory.OPEN_LEASES)[0]:
            raise ValueError("Source sessions or leases have not drained")
        queries.run(inventory.PIN_FORMAT)
        checked = capture(queries, as_of=datetime.fromisoformat(base["data"]["as_of"]))
        if discrepancies(base, checked):
            raise ValueError("Source changed after the recovery checkpoint")
        if replacing is None:
            for statement in upgrade.pre_registry():
                queries.run(statement)
        else:
            prior = queries.one(inventory.RELEASE)
            guard = inventory.LEGACY_REGISTRY if revision == 2 else inventory.REGISTRY_TRUSTED
            if (not queries.one(guard)[0] or not prior or str(prior[0]) != replacing or prior[1] != revision or prior[2] != media
                    or prior[3] != prior_sha or prior[4] != fingerprint_json(media) or prior[5] != "active"
                    or set(prior[6]) != set(roles) or not prior[7] or not prior[8]):
                raise ValueError("Source release changed after the recovery checkpoint")
        for statement in upgrade.refresh(roles, current):
            queries.run(statement)
        if catalog_digest(queries) != required_sha:
            raise ValueError("Upgrade differs from the fresh installation")
        queue = _review_queue(queries, base["data"]["queue"])
        evidence = fingerprint_json({"source": base["sha256"], "backup": comparison["recovered"]["sha256"],
                                     "previous": prior_sha, "destination": required_sha, "queue": queue})
        target = publish_release(queries, roles, scripts, previous=prior_sha, basis=evidence, replacing=replacing)
    return {"changed": True, "target": target, "previous": prior_sha, "catalog_sha": required_sha,
            "comparison": evidence, "queue": queue, "takeover_authorized": False}
