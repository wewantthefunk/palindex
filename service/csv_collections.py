"""Search, add and remove CSV collections for the API.

Unlike the file index, collections are read from disk on every request. That
takes a few milliseconds, uses no memory between searches, and means a new or
rebuilt collection is searchable at once, with no refresh.
"""
import codecs
import csv
import io
import multiprocessing
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor

from engine import DiskIndex, IndexFileError, search_keys
from find import collection_names, collection_paths
from index import index_csv

# Only one collection is changed at a time.
change_lock = threading.Lock()


class NameTaken(Exception):
    pass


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


def csv_line(values):
    line = io.StringIO()
    csv.writer(line).writerow(values)
    return line.getvalue()


def preview_csv(data, partial, row_count=5):
    """Return the columns and first rows of a CSV file, given how it starts."""
    try:
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=not partial)
    except UnicodeDecodeError:
        raise ValueError("The file isn't UTF-8. Save it as UTF-8 and try again.") from None
    try:
        rows = [row for row in csv.reader(io.StringIO(text, newline="")) if row]
    except csv.Error as exc:
        raise ValueError(f"This doesn't look like a CSV file: {exc}") from None
    if partial and len(rows) > 1:
        rows.pop()  # probably cut off in the middle
    if not rows:
        raise ValueError("The file is empty.")
    return {"columns": [column.strip() for column in rows[0]], "rows": rows[1:row_count + 1]}


def add_collection(name, path, keys, replace=False):
    """Index a CSV file as a collection. Returns the number of rows skipped."""
    folder = os.path.dirname(collection_paths(name)[0])  # also checks the name
    with change_lock:
        if name in collection_names():
            if not replace:
                raise NameTaken(f"There is already a collection called {name!r}.")
        elif os.path.exists(folder) and not os.path.isdir(folder):
            raise NameTaken(f"{name!r} is used by palindex itself. Choose another name.")
        # Indexing keeps the processor busy and needs memory. In a process of its
        # own, searches carry on meanwhile and the memory is given back afterwards.
        spawn = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(1, mp_context=spawn) as pool:
            return pool.submit(index_csv, path, csv_line(keys).strip(), name).result()


def delete_collection(name):
    with change_lock:
        number = 0
        while old_paths := [p for p in collection_paths(name, number) if os.path.exists(p)]:
            for path in old_paths:
                os.remove(path)
            number += 1
        try:
            os.rmdir(os.path.dirname(collection_paths(name)[0]))
        except OSError:  # it holds something palindex didn't put there
            pass


def export_csv(name):
    """Yield a collection as CSV text, one line at a time. Its keys come first."""
    with DiskIndex(collection_paths(name)[0]) as index:
        yield csv_line(index.columns[1:])
        position = index.start
        while position < index.end:
            yield csv_line(index.record(position)[1:])
            position = index.line_end(position)
