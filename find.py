#!/usr/bin/env python3
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

from engine import DiskIndex, IndexFileError, search_disk

FileData = namedtuple('FileData', ['search_file_name', 'filename', 'folder_location'])

# Resolve symlinks so the index is found from any working directory.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.environ.get('PALINDEX_DATA_DIR', os.path.join(BASE_DIR, 'data'))
LIST_PATH = os.path.join(DATA_DIR, 'list.idx')
FORWARD_PATH = os.path.join(DATA_DIR, 'sorted_files.csv')
REVERSE_PATH = os.path.join(DATA_DIR, 'rev_sorted_files.csv')
CONTAINS_PATH = os.path.join(DATA_DIR, 'contains.idx')

DEFAULT_API_URL = os.environ.get("PALINDEX_API_URL", "http://localhost:8080")

def indexed_file_count():
    with DiskIndex(FORWARD_PATH) as index:
        return index.count

def print_info(verbose=False):
    start = time.perf_counter()
    count = indexed_file_count()
    elapsed = time.perf_counter() - start

    print(f"\n{count} total indexed files\n\nFolders Indexed:")
    with open(LIST_PATH, 'r', newline='') as idxfile:
        for line in idxfile:
            print(line.rstrip('\n'))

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
        else:
            args.append(arg)
        index += 1
    return verbose, use_cache, read_files, small_output, api_url, args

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
    with open(LIST_PATH, 'r', newline='') as idxfile:
        for line in idxfile:
            print(line.rstrip('\n'))

    if verbose:
        print()
        print(f"Files searched: {cache['forward_files']:,}")
        print("Binary comparisons: n/a")
        print(f"Total time: {elapsed:.3f}s")

def print_match(folder, filename, match_term):
    print(f"{folder}/", end='')
    starts = get_occurrences(filename.lower(), match_term)
    start = 0
    for index in starts:
        print(filename[start:index], end="")
        print("\033[91m" + filename[index:index + len(match_term)] + "\033[00m", end='')
        start = index + len(match_term)

    print(filename[start:])

def print_search_results(found_file, match_term):
    for file_data in found_file:
        print_match(file_data.folder_location, file_data.filename, match_term)

    print()
    if len(found_file) == 0:
        print("0 files found.")
    else:
        print(f"{len(found_file)} files found.")

def print_small_results(paths):
    if not paths:
        print("0 files found.")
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

def print_verbose_stats(files_searched, stats, elapsed):
    print()
    print(f"Files searched: {files_searched:,}")
    if stats.linear_scan:
        print(f"Binary comparisons: n/a (linear scan, {stats.comparisons:,} comparisons)")
    else:
        print(f"Binary comparisons: {stats.comparisons:,}")
    print(f"Total time: {elapsed:.3f}s")

def main():
    verbose, use_cache, read_files, small_output, api_url, args = parse_args(sys.argv)
    if read_files or small_output:
        verbose = False

    if len(args) < 1:
        print("Please provide a filename as a command-line argument.")
        return
    if len(args) > 1:
        # The shell probably expanded an unquoted pattern into several filenames.
        print("Search for one pattern at a time, and put it in quotes: '*.md'", file=sys.stderr)
        sys.exit(1)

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
    if search_result["contains_missing"]:
        print("No contains index, so this was a full scan. Rebuild the index to fix that.", file=sys.stderr)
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

