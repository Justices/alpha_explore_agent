"""Versioned whitelist of facts actually supplied for economic semantics."""
from alpha_research.state.fingerprint import fingerprint_json

FIELD_INPUT_VERSION = "field_semantic_input_v1"
DATASET_INPUT_VERSION = "dataset_semantic_input_v1"
FIELD_ATTRIBUTES = ("id", "name", "description", "type", "units")
DATASET_ATTRIBUTES = ("id", "name", "description", "category")


def dataset_definition(dataset):
    """Only native facts supplied for economic interpretation.

    Popularity, coverage and usage statistics change independently of meaning.
    """
    return {name: dataset.get(name) for name in DATASET_ATTRIBUTES}


def field_input(row):
    return fingerprint_json({"contract": FIELD_INPUT_VERSION,
                             "field": {name: row.get(name) for name in FIELD_ATTRIBUTES}})


def dataset_input(dataset, members):
    return fingerprint_json({"contract": DATASET_INPUT_VERSION, "dataset": dataset_definition(dataset),
                             "members": [{name: row.get(name) for name in FIELD_ATTRIBUTES}
                                         for row in members]})
