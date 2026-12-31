"""Search CSV collections for the API.

Unlike the file index, collections are read from disk on every request. That
takes a few milliseconds, uses no memory between searches, and means a new or
rebuilt collection is searchable at once, with no refresh.
"""
import time

from engine import DiskIndex, IndexFileError, search_keys
from find import collection_names, collection_paths


def unique_names(columns):
    """Name empty and repeated columns, so each can be a key in a JSON object."""
    names = []
    for number, column in enumerate(columns, start=1):
        name = column or f"column {number}"
        while name in names:
            name += f" ({number})"
        names.append(name)
    return names


def list_collections():
    collections = []
    for name in collection_names():
        try:
            with DiskIndex(collection_paths(name)[0]) as index:
                columns = unique_names(index.columns[1:])
                collections.append({
                    "name": name,
                    "records": index.count,
                    "keys": columns[:index.key_count],
                    "columns": columns,
                })
        except IndexFileError as exc:
            collections.append({"name": name, "error": str(exc)})
    return collections


def search_collection(name, patterns, limit=None, verbose=False):
    started_at = time.perf_counter()
    found = search_keys(patterns, lambda key: collection_paths(name, key), limit)
    columns = unique_names(found["columns"][1:])
    response = {
        "in": name,
        "patterns": patterns,
        "keys": columns[:len(found["keys"])],
        "columns": columns,
        "count": found["count"],
        "results": [dict(zip(columns, record[1:])) for record in found["results"]],
    }
    if verbose:
        response["stats"] = {
            "records_searched": found["files_searched"],
            "comparisons": found["stats"].comparisons,
            "linear_scan": found["stats"].linear_scan,
            "elapsed_seconds": round(time.perf_counter() - started_at, 6),
        }
    return response
