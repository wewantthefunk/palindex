#!/usr/bin/env python3
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

FileData = namedtuple('FileData', ['search_file_name', 'filename', 'folder_location'])
SearchStats = namedtuple('SearchStats', ['files', 'comparisons', 'linear_scan'])

# Resolve symlinks so the index is found from any working directory.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.environ.get('PALINDEX_DATA_DIR', os.path.join(BASE_DIR, 'data'))
LIST_PATH = os.path.join(DATA_DIR, 'list.idx')
FORWARD_PATH = os.path.join(DATA_DIR, 'sorted_files.csv')
REVERSE_PATH = os.path.join(DATA_DIR, 'rev_sorted_files.csv')

DEFAULT_API_URL = os.environ.get("PALINDEX_API_URL", "http://localhost:8080")

def load_index(path):
    records = []
    with open(path, 'r', newline='') as csvfile:
        reader = csv.reader(csvfile)
        next(reader)
        for search, filename, folder in reader:
            records.append(FileData(search, filename, folder))
    records.sort(key=lambda f: f.search_file_name.lower())
    return records

def indexed_file_count():
    with open(FORWARD_PATH, 'r') as csvfile:
        return sum(1 for _ in csvfile) - 1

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

def binary_search(files, target):
    comparisons = 0
    low = 0
    high = len(files) - 1
    found_index = None

    while low <= high:
        comparisons += 1
        mid = (low + high) // 2
        if files[mid].search_file_name == target:
            found_index = mid
            break
        elif files[mid].search_file_name < target:
            low = mid + 1
        else:
            high = mid - 1

    if found_index is None:
        return SearchStats([None], comparisons, False)

    found_files = []
    mid = found_index - 1
    while mid >= 0:
        comparisons += 1
        if files[mid].search_file_name == target:
            mid -= 1
        else:
            break

    mid += 1
    while mid < len(files):
        comparisons += 1
        if files[mid].search_file_name == target:
            found_files.append(files[mid])
            mid += 1
        else:
            break

    return SearchStats(found_files, comparisons, False)

def search_prefix(name, target):
    return name.lower()[0:len(target)]

def binary_search_startswith(files, target):
    comparisons = 0
    low = 0
    high = len(files) - 1
    found_files = []

    while low <= high:
        comparisons += 1
        mid = (low + high) // 2
        if search_prefix(files[mid].search_file_name, target) == target:
            found_one = True
            mid = mid - 1

            while found_one and mid >= 0:
                comparisons += 1
                if search_prefix(files[mid].search_file_name, target) == target:
                    mid = mid - 1
                else:
                    found_one = False

            found_one = True
            mid = mid + 1

            while found_one and mid < len(files):
                comparisons += 1
                if search_prefix(files[mid].search_file_name, target) == target:
                    found_files.append(files[mid])
                    mid = mid + 1
                else:
                    found_one = False
            break

        elif search_prefix(files[mid].search_file_name, target) < target:
            low = mid + 1
        else:
            high = mid - 1

    if len(found_files) == 0:
        found_files.append(None)

    return SearchStats(found_files, comparisons, False)

def search_contains(files, target):
    comparisons = 0
    found_files = []
    for file_data in files:
        comparisons += 1
        if target in file_data.search_file_name:
            found_files.append(file_data)

    if len(found_files) == 0:
        found_files.append(None)

    return SearchStats(found_files, comparisons, True)

def execute_search(pattern, file_list, rev_file_list):
    target_filename = str(pattern).lower()
    match_term = target_filename
    suffix_search = (
        target_filename.startswith("*") and not target_filename.endswith("*")
    )

    if suffix_search:
        target_filename = target_filename[1:]
        match_term = target_filename
        rev_target_filename = target_filename[::-1]
        stats = binary_search_startswith(rev_file_list, rev_target_filename)
        files_searched = len(rev_file_list)
    else:
        files_searched = len(file_list)
        if target_filename.startswith("*") and target_filename.endswith("*"):
            target_filename = target_filename[1:len(target_filename) - 1]
            match_term = target_filename
            stats = search_contains(file_list, target_filename)
        elif target_filename.endswith("*"):
            target_filename = target_filename[0:len(target_filename) - 1]
            match_term = target_filename
            stats = binary_search_startswith(file_list, target_filename)
        else:
            match_term = target_filename
            stats = binary_search(file_list, target_filename)

    results = [f for f in stats.files if f is not None]
    return {
        "pattern": pattern,
        "match_term": match_term,
        "results": results,
        "stats": stats,
        "files_searched": files_searched,
    }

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

    suffix_search = (
        target_filename.startswith("*") and not target_filename.endswith("*")
    )

    if suffix_search:
        rev_file_list = load_index(REVERSE_PATH)
        search_result = execute_search(args[0], [], rev_file_list)
    else:
        file_list = load_index(FORWARD_PATH)
        search_result = execute_search(args[0], file_list, [])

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
    main()

