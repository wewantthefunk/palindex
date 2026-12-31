#!/usr/bin/env python3
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

from engine import DiskIndex, IndexFileError, matches, parse_pattern, search_disk, search_keys

FileData = namedtuple('FileData', ['search_file_name', 'filename', 'folder_location'])

# Resolve symlinks so the index is found from any working directory.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.environ.get('PALINDEX_DATA_DIR', os.path.join(BASE_DIR, 'data'))
LIST_PATH = os.path.join(DATA_DIR, 'list.idx')
FORWARD_PATH = os.path.join(DATA_DIR, 'sorted_files.csv')
REVERSE_PATH = os.path.join(DATA_DIR, 'rev_sorted_files.csv')
CONTAINS_PATH = os.path.join(DATA_DIR, 'contains.idx')

def api_port():
    """The API's port on this computer: from the environment, then .env, then 8080.

    Inside the container there is no .env, and the port is always 8080.
    """
    if os.environ.get("PALINDEX_PORT"):
        return os.environ["PALINDEX_PORT"]
    try:
        with open(os.path.join(BASE_DIR, ".env"), encoding="utf-8") as env_file:
            found = re.findall(r"^\s*PALINDEX_PORT\s*=[\s\"']*(\d+)", env_file.read(), re.MULTILINE)
    except OSError:
        found = []
    return found[-1] if found else "8080"

DEFAULT_API_URL = os.environ.get("PALINDEX_API_URL") or f"http://localhost:{api_port()}"

def collection_paths(name, key=0):
    """Return the index paths for one key of a collection of CSV records."""
    if not re.fullmatch(r"\w[\w.-]*", name):
        raise ValueError(
            f"{name!r} can't be used as a collection name. "
            "Use letters, digits, dots, dashes and underscores."
        )
    prefix = f"key{key + 1}_" if key else ""
    return tuple(
        os.path.join(DATA_DIR, name, prefix + os.path.basename(path))
        for path in (FORWARD_PATH, REVERSE_PATH, CONTAINS_PATH)
    )

def collection_names():
    return sorted(
        entry.name for entry in os.scandir(DATA_DIR)
        if os.path.exists(os.path.join(entry.path, os.path.basename(FORWARD_PATH)))
    ) if os.path.isdir(DATA_DIR) else []

def indexed_file_count():
    with DiskIndex(FORWARD_PATH) as index:
        return index.count

def print_folders():
    if not os.path.exists(LIST_PATH):
        print("none yet")
        return
    with open(LIST_PATH, 'r', newline='') as idxfile:
        for line in idxfile:
            print(line.rstrip('\n'))

def print_info(verbose=False):
    start = time.perf_counter()
    count = indexed_file_count()
    elapsed = time.perf_counter() - start

    print(f"\n{count} total indexed files\n\nFolders Indexed:")
    print_folders()

    if verbose:
        print()
        print(f"Files searched: {count:,}")
        print("Binary comparisons: n/a")
        print(f"Total time: {elapsed:.3f}s")

def parse_args(argv):
    verbose = False
    use_cache = False
    read_files = False
    small_output = False
    api_url = DEFAULT_API_URL
    collection = None
    args = []
    index = 1
    while index < len(argv):
        arg = argv[index]
        if arg in ('-v', '--verbose'):
            verbose = True
        elif arg == '--cache':
            use_cache = True
        elif arg == '--read':
            read_files = True
        elif arg == '--small':
            small_output = True
        elif arg == '--url':
            if index + 1 >= len(argv):
                print("Error: --url requires a URL argument.", file=sys.stderr)
                sys.exit(1)
            api_url = argv[index + 1]
            index += 1
        elif arg == '--in':
            if index + 1 >= len(argv):
                print("Error: --in requires a collection name.", file=sys.stderr)
                sys.exit(1)
            collection = argv[index + 1]
            index += 1
        else:
            args.append(arg)
        index += 1
    return verbose, use_cache, read_files, small_output, api_url, collection, args

def api_get(url):
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()
        try:
            message = json.loads(body).get("error", body)
        except json.JSONDecodeError:
            message = body or exc.reason
        print(f"API error: {message}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"Could not connect to API at {url}: {exc.reason}", file=sys.stderr)
        print("Start the cache service with: make up", file=sys.stderr)
        sys.exit(1)

def search_via_cache(pattern, verbose=False, api_url=DEFAULT_API_URL):
    params = urllib.parse.urlencode({
        "pattern": pattern,
        "verbose": "true" if verbose else "false",
    })
    url = f"{api_url.rstrip('/')}/search?{params}"
    return api_get(url)

def print_info_cache(verbose=False, api_url=DEFAULT_API_URL):
    started_at = time.perf_counter()
    cache = api_get(f"{api_url.rstrip('/')}/cache")
    elapsed = time.perf_counter() - started_at

    print(f"\n{cache['forward_files']} total indexed files\n\nFolders Indexed:")
    print_folders()

    if verbose:
        print()
        print(f"Files searched: {cache['forward_files']:,}")
        print("Binary comparisons: n/a")
        print(f"Total time: {elapsed:.3f}s")

def highlight(text, *match_terms):
    """Return text with every occurrence of the match terms in red."""
    spans = sorted(
        (start, start + len(term))
        for term in match_terms for start in get_occurrences(text.lower(), term)
    )
    parts = []
    position = 0
    for start, end in spans:
        start = max(start, position)  # terms can overlap
        if start < end:
            parts += [text[position:start], "\033[91m", text[start:end], "\033[00m"]
            position = end
    return "".join(parts) + text[position:]

def print_match(folder, filename, match_term):
    print(f"{folder}/{highlight(filename, match_term)}")

def print_records(columns, records, conditions, key_count):
    """Print each record's first key, with its other values indented below it."""
    for record in records:
        values = list(record[1:])
        for key in range(key_count):
            values[key] = highlight(values[key], *(
                parse_pattern(pattern)[1] for only_key, pattern in conditions
                if only_key in (None, key) and matches(pattern, values[key])
            ))
        print(values[0])
        for column, value in zip(columns[2:], values[1:]):
            if value:
                print(f"  {column}: " + "\n    ".join(value.splitlines()))
        print()
    print(f"{len(records)} {'record' if len(records) == 1 else 'records'} found.")

def print_search_results(found_file, match_term):
    for file_data in found_file:
        print_match(file_data.folder_location, file_data.filename, match_term)

    print()
    if len(found_file) == 0:
        print("0 files found.")
    else:
        print(f"{len(found_file)} files found.")

def print_small_results(paths, label="files"):
    if not paths:
        print(f"0 {label} found.")
        return

    for path in paths:
        print(path)

def print_small_results_from_filedata(found_file):
    print_small_results([
        os.path.join(file_data.folder_location, file_data.filename)
        for file_data in found_file
    ])

def print_small_results_from_cache(response):
    results = response.get("results", [])
    print_small_results([result["path"] for result in results])

def print_cache_results(response):
    results = response.get("results", [])
    match_term = response.get("match_term", "")

    for result in results:
        print_match(result["folder"], result["filename"], match_term)

    print()
    count = response.get("count", len(results))
    if count == 0:
        print("0 files found.")
    else:
        print(f"{count} files found.")

def print_cache_verbose_stats(response, elapsed):
    stats = response.get("stats")
    if stats:
        print()
        print(f"Files searched: {stats['files_searched']:,}")
        if stats["linear_scan"]:
            print(
                "Binary comparisons: n/a "
                f"(linear scan, {stats['comparisons']:,} comparisons)"
            )
        else:
            print(f"Binary comparisons: {stats['comparisons']:,}")
        print(f"Total time: {stats['elapsed_seconds']:.3f}s")
        return

    print()
    print("Binary comparisons: n/a")
    print(f"Total time: {elapsed:.3f}s")

def print_file_contents(path):
    print(f"=== {path} ===")
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            content = handle.read()
    except OSError as exc:
        print(f"Could not read file: {exc}", file=sys.stderr)
        return

    sys.stdout.write(content)
    if content and not content.endswith('\n'):
        print()

def print_read_results(paths):
    if not paths:
        print("0 files found.")
        return

    for index, path in enumerate(paths):
        if index:
            print()
        print_file_contents(path)

def print_read_results_from_filedata(found_file):
    print_read_results([
        os.path.join(file_data.folder_location, file_data.filename)
        for file_data in found_file
    ])

def print_read_results_from_cache(response):
    print_read_results([result["path"] for result in response.get("results", [])])

def file_to_dict(file_data):
    return {
        "filename": file_data.filename,
        "folder": file_data.folder_location,
        "path": f"{file_data.folder_location}/{file_data.filename}",
    }

def print_verbose_stats(files_searched, stats, elapsed, label="Files"):
    print()
    print(f"{label} searched: {files_searched:,}")
    if stats.linear_scan:
        print(f"Binary comparisons: n/a (linear scan, {stats.comparisons:,} comparisons)")
    else:
        print(f"Binary comparisons: {stats.comparisons:,}")
    print(f"Total time: {elapsed:.3f}s")

def warn_if_contains_missing(search_result):
    if search_result["contains_missing"]:
        print("No contains index, so this was a full scan. Rebuild the index to fix that.", file=sys.stderr)

def search_collection(name, patterns, verbose=False, small_output=False):
    """Search a collection on disk. The API only holds the file index."""
    started_at = time.perf_counter()
    if name not in collection_names():
        known = ", ".join(collection_names()) or "none yet"
        print(f"There is no collection called {name!r}. Collections: {known}", file=sys.stderr)
        sys.exit(1)

    if "--info" in patterns:
        with DiskIndex(collection_paths(name)[0]) as index:
            first_other = index.key_count + 1
            print(f"\n{index.count} records in {name}\n")
            print(f"Searched by: {', '.join(index.columns[1:first_other])}")
            print(f"Also holds: {', '.join(index.columns[first_other:]) or 'nothing else'}")
        return

    try:
        result = search_keys(patterns, lambda key: collection_paths(name, key))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    warn_if_contains_missing(result)
    records = result["results"]
    if small_output:
        # One line each, even if a key has a line break in it.
        print_small_results([" ".join(record[1].splitlines()) for record in records], "records")
        return
    print_records(result["columns"], records, result["conditions"], len(result["keys"]))
    if verbose:
        elapsed = time.perf_counter() - started_at
        print_verbose_stats(result["files_searched"], result["stats"], elapsed, "Records")

def main():
    verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(sys.argv)
    if read_files or small_output:
        verbose = False

    if len(args) < 1:
        print("Please provide a filename as a command-line argument.")
        return
    if len(args) > 1 and collection is None:
        # The shell probably expanded an unquoted pattern into several filenames.
        print("Search for one pattern at a time, and put it in quotes: '*.md'", file=sys.stderr)
        sys.exit(1)

    if collection is not None:
        if read_files:
            print("--read only works for files, not with --in.", file=sys.stderr)
            sys.exit(1)
        search_collection(collection, args, verbose, small_output)
        return

    target_filename = str(args[0]).lower()
    started_at = time.perf_counter()

    if target_filename == "--info":
        if use_cache:
            print_info_cache(verbose, api_url=api_url)
        else:
            print_info(verbose)
        return

    if not small_output:
        print("Searching ...")
    if use_cache:
        response = search_via_cache(args[0], verbose=verbose, api_url=api_url)
        if read_files:
            print_read_results_from_cache(response)
        elif small_output:
            print_small_results_from_cache(response)
        else:
            print_cache_results(response)
            if verbose:
                print_cache_verbose_stats(response, time.perf_counter() - started_at)
        return

    search_result = search_disk(
        args[0], FORWARD_PATH, REVERSE_PATH, CONTAINS_PATH, make=FileData._make
    )
    warn_if_contains_missing(search_result)
    found_file = search_result["results"]
    stats = search_result["stats"]
    files_searched = search_result["files_searched"]
    match_term = search_result["match_term"]

    if read_files:
        print_read_results_from_filedata(found_file)
    elif small_output:
        print_small_results_from_filedata(found_file)
    else:
        print_search_results(found_file, match_term)
        if verbose:
            print_verbose_stats(files_searched, stats, time.perf_counter() - started_at)

def get_occurrences(string, substring):
    positions = []
    if not substring:
        return positions

    start = 0
    while True:
        start = string.find(substring, start)
        if start == -1:
            break
        positions.append(start)
        start += len(substring)

    return positions

if __name__ == "__main__":
    # Filenames can hold bytes that aren't valid UTF-8. Print them unchanged.
    sys.stdout.reconfigure(errors="surrogateescape")
    try:
        main()
    except IndexFileError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)

