#!/usr/bin/env python3
import csv
import json
import mmap
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

from contains_index import ContainsIndex

FileData = namedtuple('FileData', ['search_file_name', 'filename', 'folder_location'])
SearchStats = namedtuple('SearchStats', ['files', 'comparisons', 'linear_scan'])

# Resolve symlinks so the index is found from any working directory.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.environ.get('PALINDEX_DATA_DIR', os.path.join(BASE_DIR, 'data'))
LIST_PATH = os.path.join(DATA_DIR, 'list.idx')
FORWARD_PATH = os.path.join(DATA_DIR, 'sorted_files.csv')
REVERSE_PATH = os.path.join(DATA_DIR, 'rev_sorted_files.csv')
CONTAINS_PATH = os.path.join(DATA_DIR, 'contains.idx')

# In memory, a full scan beats the contains index once there is more than about
# one hit for every four files. On disk, that takes more hits than files.
SCAN_RATIO = 4

DEFAULT_API_URL = os.environ.get("PALINDEX_API_URL", "http://localhost:8080")

# Index files start with a header row: three column names, the format version, the
# number of files and an ID that the contains index must match. Each file is then exactly one line, sorted by search key.
INDEX_FORMAT = "v2"
INDEX_ENCODING = {"encoding": "utf-8", "errors": "surrogateescape"}

ESCAPES = {"\\": "\\\\", "\n": "\\n", "\r": "\\r"}
UNESCAPES = {escaped: char for char, escaped in ESCAPES.items()}

class IndexFileError(Exception):
    pass

def escape_field(text):
    """Escape line breaks, so that every record stays on one line."""
    return re.sub(r"[\\\n\r]", lambda m: ESCAPES[m[0]], text)

def unescape_field(text):
    if "\\" not in text:
        return text
    return re.sub(r"\\[\\nr]", lambda m: UNESCAPES[m[0]], text)

def encode_field(text):
    """Return text as the bytes stored in the contains index."""
    return escape_field(text).encode(**INDEX_ENCODING)

def load_index(path):
    records = []
    with open(path, 'r', newline='', **INDEX_ENCODING) as csvfile:
        reader = csv.reader(csvfile)
        escaped = INDEX_FORMAT in next(reader)[3:]
        for search, filename, folder in reader:
            if escaped and ("\\" in filename or "\\" in folder):
                search, filename, folder = map(unescape_field, (search, filename, folder))
            records.append(FileData(search, filename, folder))
    records.sort(key=lambda f: f.search_file_name.lower())
    return records

def load_contains_index(contains_path, forward_path):
    """Load the contains index into memory, or return None if it doesn't match."""
    with open(forward_path, 'r', newline='', **INDEX_ENCODING) as csvfile:
        header = next(csv.reader(csvfile))
    if len(header) < 6:
        return None
    return ContainsIndex.open(contains_path, header[5], in_memory=True)

def find_containing(contains_index, term, limit=None):
    """Return (entries, comparisons). entries is None if a full scan is needed."""
    if not term or contains_index is None:
        return None, 0
    try:
        term.encode("utf-8")
    except UnicodeEncodeError:  # part of a character: windows only start at whole ones
        return None, 0
    return contains_index.find(encode_field(term), limit)

class DiskIndex:
    """Search a sorted index file in place, reading only the lines it needs."""

    def __init__(self, path):
        try:
            with open(path, 'rb') as handle:
                self.data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        except FileNotFoundError:
            raise IndexFileError("No index found. Build it with index.py or make index.") from None
        except ValueError:  # an empty file can't be mapped
            raise IndexFileError(f"{path} is empty. Rebuild it with index.py or make index.") from None

        self.end = len(self.data)
        self.start = self.line_end(0)
        header = self.data[:self.start].decode(**INDEX_ENCODING).rstrip("\r\n").split(",")
        if len(header) not in (5, 6) or header[3] != INDEX_FORMAT:
            self.data.close()
            raise IndexFileError(
                "The index is in an older format. Rebuild it with index.py, "
                "or with make build and then make index."
            )
        self.count = int(header[4])
        self.build_id = header[5] if len(header) == 6 else ""

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.data.close()

    def line_end(self, position):
        """Return where the line after the one at position starts."""
        newline = self.data.find(b"\n", position)
        return len(self.data) if newline == -1 else newline + 1

    def record(self, line_start):
        line = self.data[line_start:self.line_end(line_start)].decode(**INDEX_ENCODING)
        return FileData(*map(unescape_field, next(csv.reader([line]))))

    def first_at_least(self, target):
        """Binary search for the first line whose key is not below target."""
        comparisons = 0
        low, high = self.start, self.end
        while low < high:
            comparisons += 1
            middle = (low + high) // 2
            # middle is usually partway through a line, so back up to its start.
            line_start = max(low, self.data.rfind(b"\n", low, middle) + 1)
            if self.record(line_start).search_file_name < target:
                low = self.line_end(line_start)
            else:
                high = line_start
        return low, comparisons

    def search_sorted(self, target, prefix):
        """Find keys equal to target, or starting with it if prefix is true."""
        position, comparisons = self.first_at_least(target)
        found_files = []
        while position < self.end:
            comparisons += 1
            record = self.record(position)
            key = record.search_file_name
            if not (key.startswith(target) if prefix else key == target):
                break
            found_files.append(record)
            position = self.line_end(position)
        return SearchStats(found_files, comparisons, False)

    def search_contains_index(self, contains_index, target):
        """Search with the contains index. Return None if a full scan is needed."""
        entries, comparisons = find_containing(contains_index, target, limit=self.count)
        if entries is None:
            return None
        found_files = []
        for position, _, count in entries:
            for _ in range(count):
                found_files.append(self.record(position))
                position = self.line_end(position)
        return SearchStats(found_files, comparisons, False)

    def search_contains(self, target):
        """Scan the whole file for target, then check each hit is in the key."""
        # Match how index.py writes the text: escaped, with CSV quotes doubled.
        needle = escape_field(target).replace('"', '""').encode(**INDEX_ENCODING)
        found_files = []
        position = self.start
        while position < self.end:
            hit = self.data.find(needle, position)
            if hit == -1:
                break
            line_start = max(position, self.data.rfind(b"\n", position, hit) + 1)
            record = self.record(line_start)
            if target in record.search_file_name:
                found_files.append(record)
            position = self.line_end(line_start)
        return SearchStats(found_files, self.count, True)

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

def parse_pattern(pattern):
    """Return the kind of search and the text to look for."""
    text = str(pattern).lower()
    if text.startswith("*") and text.endswith("*"):
        return "contains", text[1:-1]
    if text.startswith("*"):
        return "suffix", text[1:]
    if text.endswith("*"):
        return "prefix", text[:-1]
    return "exact", text

def build_search_result(pattern, match_term, stats, files_searched):
    return {
        "pattern": pattern,
        "match_term": match_term,
        "results": [f for f in stats.files if f is not None],
        "stats": stats,
        "files_searched": files_searched,
    }

def execute_search(pattern, file_list, rev_file_list, contains_index=None):
    """Search indexes that are already in memory. Used by the API."""
    kind, term = parse_pattern(pattern)
    files = rev_file_list if kind == "suffix" else file_list

    if kind == "suffix":
        stats = binary_search_startswith(files, term[::-1])
    elif kind == "contains":
        entries, comparisons = find_containing(
            contains_index, term, limit=len(files) // SCAN_RATIO
        )
        if entries is None:
            stats = search_contains(files, term)
        else:
            found_files = [f for _, row, count in entries for f in files[row:row + count]]
            stats = SearchStats(found_files, comparisons, False)
    elif kind == "prefix":
        stats = binary_search_startswith(files, term)
    else:
        stats = binary_search(files, term)

    return build_search_result(pattern, term, stats, len(files))

def search_disk(pattern, forward_path=FORWARD_PATH, reverse_path=REVERSE_PATH, contains_path=CONTAINS_PATH):
    """Search the index files without loading them. Used by the command line."""
    kind, term = parse_pattern(pattern)
    contains_missing = False
    with DiskIndex(reverse_path if kind == "suffix" else forward_path) as index:
        if kind == "suffix":
            stats = index.search_sorted(term[::-1], prefix=True)
        elif kind == "contains":
            contains_index = ContainsIndex.open(contains_path, index.build_id)
            stats = None
            if contains_index is None:
                contains_missing = True
            else:
                stats = index.search_contains_index(contains_index, term)
                contains_index.close()
            if stats is None:
                stats = index.search_contains(term)
        else:
            stats = index.search_sorted(term, prefix=kind == "prefix")
        result = build_search_result(pattern, term, stats, index.count)
        result["contains_missing"] = contains_missing
        return result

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

    search_result = search_disk(args[0])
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

