"""The search engine: sorted indexes over records that each have a searchable key.

Nothing here knows about files. A record is a row of text values, and searches
look only at the first one. The rest is carried along and returned with it.

There are three index files:

    forward   every record, sorted by its key, which is the first value in lowercase
    reversed  every distinct key spelled backwards, sorted, pointing to its records
    contains  every part of every distinct key, sorted (see contains_index.py)

Only the forward index holds the records. The other two hold pointers: the byte
offset of a key's first record, its row number, and how many records share the key.

Records can have more than one key. Each extra key gets three files of its own,
built the same way, except that its forward index holds only the key and the byte
offset of the record in the main one.
"""
import csv
import mmap
import os
import re
import time
import uuid
from collections import namedtuple
from itertools import groupby
from operator import itemgetter

from contains_index import ContainsIndex, write_contains_index

SearchStats = namedtuple('SearchStats', ['files', 'comparisons', 'linear_scan'])

# In memory, a full scan beats the contains index once there is more than about
# one hit for every four records. On disk, that takes more hits than records.
SCAN_RATIO = 4

# The forward and reversed files start with two header lines: the format version,
# number of lines and build ID, then the column names. Every record after that is
# exactly one line. Pointers only make sense between files with the same build ID.
# If the records have more than one key, the first line ends with how many.
INDEX_MAGIC = ["palindex", "v3"]
EXTRA_KEY_COLUMNS = ["Key", "Offset"]
INDEX_ENCODING = {"encoding": "utf-8", "errors": "surrogateescape"}

# Python's csv module refuses values over 128 KB by default. Allow long ones.
csv.field_size_limit(2**31 - 1)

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

def make_pointer(fields):
    key, offset, row, count = fields
    return key, int(offset), int(row), int(count)

def parse_header(fields):
    """Return (line count, build ID) from the first line of an index file."""
    if fields[:2] != INDEX_MAGIC or len(fields) not in (4, 5):
        raise IndexFileError(
            "The index is in an older format. Rebuild it with index.py, "
            "or with make build and then make index."
        )
    return int(fields[2]), fields[3]

# --- Writing ---------------------------------------------------------------

def write_rows(path, columns, rows, build_id, key_count=1):
    """Write sorted rows in the format that load_index and DiskIndex read."""
    with open(path, 'w', newline='', **INDEX_ENCODING) as csvfile:
        writer = csv.writer(csvfile)
        header = [*INDEX_MAGIC, len(rows), build_id]
        writer.writerow(header if key_count == 1 else [*header, key_count])
        writer.writerow(map(escape_field, columns))
        for row in rows:
            writer.writerow([escape_field(str(value)) for value in row])

def find_pointers(forward_path, records):
    """Return (key, byte offset, row number, row count) for each distinct key."""
    pointers = []
    with open(forward_path, 'rb') as handle:
        offset = len(handle.readline()) + len(handle.readline())
        row = 0
        for key, group in groupby(records, key=itemgetter(0)):
            count = size = 0
            for _ in group:
                count += 1
                size += len(handle.readline())
            pointers.append((key, offset, row, count))
            offset += size
            row += count
    return pointers

def find_offsets(forward_path):
    """Return the byte offset of every record."""
    with open(forward_path, 'rb') as handle:
        offset = len(handle.readline()) + len(handle.readline())
        offsets = []
        for line in handle:
            offsets.append(offset)
            offset += len(line)
    return offsets

def write_key(columns, records, paths, build_id, key_count=1):
    """Write the three files for one key, from records sorted by it."""
    forward_path, reverse_path, contains_path = paths
    write_rows(forward_path, columns, records, build_id, key_count)
    pointers = find_pointers(forward_path, records)
    write_contains_index(contains_path, build_id, pointers, encode_field)
    reverse = sorted(((key[::-1], *pointer) for key, *pointer in pointers), key=itemgetter(0))
    write_rows(reverse_path, ['Reversed', 'Offset', 'Row', 'Count'], reverse, build_id)

def write_indexes(columns, rows, forward_path, reverse_path, contains_path, extra_paths=()):
    """Build the index files. Searches will look at the first column.

    For each three paths in extra_paths, one more column becomes a key too.
    """
    build_id = uuid.uuid4().hex
    records = sorted(((row[0].lower(), *row) for row in rows), key=itemgetter(0))

    # Replace the old files only once all the new ones are complete, so a search
    # running at the same time never sees half an index.
    paths = [(forward_path, reverse_path, contains_path), *extra_paths]
    temps = [[path + '.tmp' for path in key_paths] for key_paths in paths]

    write_key(['Search', *columns], records, temps[0], build_id, key_count=len(paths))
    offsets = find_offsets(temps[0][0]) if extra_paths else []
    for number, key_temps in enumerate(temps[1:], start=1):
        entries = sorted(
            (record[number + 1].lower(), offset)
            for record, offset in zip(records, offsets) if record[number + 1]
        )
        write_key(EXTRA_KEY_COLUMNS, entries, key_temps, build_id)

    for key_paths in paths:
        for path in key_paths:
            os.replace(path + '.tmp', path)

# --- Reading ---------------------------------------------------------------

def load_index(path, make=tuple):
    """Load an index file. Returns (build ID, rows), with make applied to each row."""
    try:
        with open(path, 'r', newline='', **INDEX_ENCODING) as csvfile:
            reader = csv.reader(csvfile)
            _, build_id = parse_header(next(reader, []))
            next(reader)
            rows = []
            for row in reader:
                if "\\" in "".join(row):
                    row = map(unescape_field, row)
                rows.append(make(row))
    except FileNotFoundError:
        raise IndexFileError("No index found. Build it with index.py or make index.") from None
    return build_id, rows

def until_matching(open_files):
    """Call open_files until it returns a result: None means the builds differ.

    They can differ for a moment while a new index replaces the old one.
    """
    for attempt in range(5):
        if attempt:
            time.sleep(0.2)
        result = open_files()
        if result is not None:
            return result
    raise IndexFileError("The index files are from different builds. Rebuild the index.")

def load_indexes(forward_path, reverse_path, contains_path, make=tuple):
    """Load everything into memory. Returns (records, reversed pointers, contains index)."""
    def load_pair():
        forward_id, records = load_index(forward_path, make)
        reverse_id, reverse = load_index(reverse_path, make_pointer)
        if forward_id != reverse_id:
            return None
        return records, reverse, ContainsIndex.open(contains_path, forward_id, in_memory=True)

    return until_matching(load_pair)

class DiskIndex:
    """Search a sorted index file in place, reading only the lines it needs."""

    def __init__(self, path, make=tuple):
        self.make = make
        try:
            with open(path, 'rb') as handle:
                self.data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        except FileNotFoundError:
            raise IndexFileError("No index found. Build it with index.py or make index.") from None
        except ValueError:  # an empty file can't be mapped
            raise IndexFileError(f"{path} is empty. Rebuild it with index.py or make index.") from None

        self.end = len(self.data)
        columns = self.line_end(0)
        self.start = self.line_end(columns)
        header = self.data[:columns].decode(**INDEX_ENCODING).rstrip("\r\n").split(",")
        try:
            self.count, self.build_id = parse_header(header)
        except IndexFileError:
            self.data.close()
            raise
        self.key_count = int(header[4]) if len(header) == 5 else 1
        self.columns = self.fields(columns)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.data.close()

    def line_end(self, position):
        """Return where the line after the one at position starts."""
        newline = self.data.find(b"\n", position)
        return len(self.data) if newline == -1 else newline + 1

    def fields(self, line_start):
        line = self.data[line_start:self.line_end(line_start)].decode(**INDEX_ENCODING)
        return list(map(unescape_field, next(csv.reader([line]))))

    def record(self, line_start):
        return self.make(self.fields(line_start))

    def records_at(self, pointers):
        """Follow (byte offset, row number, row count) pointers to their records."""
        records = []
        for position, _, count in pointers:
            for _ in range(count):
                records.append(self.record(position))
                position = self.line_end(position)
        return records

    def first_at_least(self, target):
        """Binary search for the first line whose key is not below target."""
        comparisons = 0
        low, high = self.start, self.end
        while low < high:
            comparisons += 1
            middle = (low + high) // 2
            # middle is usually partway through a line, so back up to its start.
            line_start = max(low, self.data.rfind(b"\n", low, middle) + 1)
            if self.record(line_start)[0] < target:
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
            key = record[0]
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
        return SearchStats(self.records_at(entries), comparisons, False)

    def search_contains(self, target):
        """Scan the whole file for target, then check each hit is in the key."""
        # Match how write_rows stores the text: escaped, with CSV quotes doubled.
        needle = escape_field(target).replace('"', '""').encode(**INDEX_ENCODING)
        found_files = []
        position = self.start
        while position < self.end:
            hit = self.data.find(needle, position)
            if hit == -1:
                break
            line_start = max(position, self.data.rfind(b"\n", position, hit) + 1)
            record = self.record(line_start)
            if target in record[0]:
                found_files.append(record)
            position = self.line_end(line_start)
        return SearchStats(found_files, self.count, True)

class OffsetIndex(DiskIndex):
    """A forward index whose records end with their byte offset in the main one."""

    def record(self, line_start):
        fields = self.fields(line_start)
        # An extra key's records already do. The main index's own are found here.
        return fields if self.columns == EXTRA_KEY_COLUMNS else [fields[0], line_start]

# --- Searching -------------------------------------------------------------

def find_containing(contains_index, term, limit=None):
    """Return (entries, comparisons). entries is None if a full scan is needed."""
    if not term or contains_index is None:
        return None, 0
    try:
        term.encode("utf-8")
    except UnicodeEncodeError:  # part of a character: windows only start at whole ones
        return None, 0
    return contains_index.find(encode_field(term), limit)

def binary_search(files, target):
    comparisons = 0
    low = 0
    high = len(files) - 1
    found_index = None

    while low <= high:
        comparisons += 1
        mid = (low + high) // 2
        if files[mid][0] == target:
            found_index = mid
            break
        elif files[mid][0] < target:
            low = mid + 1
        else:
            high = mid - 1

    if found_index is None:
        return SearchStats([None], comparisons, False)

    found_files = []
    mid = found_index - 1
    while mid >= 0:
        comparisons += 1
        if files[mid][0] == target:
            mid -= 1
        else:
            break

    mid += 1
    while mid < len(files):
        comparisons += 1
        if files[mid][0] == target:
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
        if search_prefix(files[mid][0], target) == target:
            found_one = True
            mid = mid - 1

            while found_one and mid >= 0:
                comparisons += 1
                if search_prefix(files[mid][0], target) == target:
                    mid = mid - 1
                else:
                    found_one = False

            found_one = True
            mid = mid + 1

            while found_one and mid < len(files):
                comparisons += 1
                if search_prefix(files[mid][0], target) == target:
                    found_files.append(files[mid])
                    mid = mid + 1
                else:
                    found_one = False
            break

        elif search_prefix(files[mid][0], target) < target:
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
        if target in file_data[0]:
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

def follow(records, pointers):
    """Follow (byte offset, row number, row count) pointers into loaded records."""
    return [record for _, row, count in pointers for record in records[row:row + count]]

def execute_search(pattern, records, reverse, contains_index=None):
    """Search indexes that are already in memory. Used by the API."""
    kind, term = parse_pattern(pattern)

    if kind == "suffix":
        found = binary_search_startswith(reverse, term[::-1])
        pointers = [pointer[1:] for pointer in found.files if pointer is not None]
        stats = SearchStats(follow(records, pointers), found.comparisons, False)
    elif kind == "contains":
        pointers, comparisons = find_containing(
            contains_index, term, limit=len(records) // SCAN_RATIO
        )
        if pointers is None:
            stats = search_contains(records, term)
        else:
            stats = SearchStats(follow(records, pointers), comparisons, False)
    elif kind == "prefix":
        stats = binary_search_startswith(records, term)
    else:
        stats = binary_search(records, term)

    return build_search_result(pattern, term, stats, len(records))

def search_key(pattern, forward, reverse_path, contains_path):
    """Search one key, given its open forward index and the paths of the other two.

    Returns (stats, whether the contains index is missing), or None if the
    reversed file is from a different build.
    """
    kind, term = parse_pattern(pattern)

    if kind == "suffix":
        with DiskIndex(reverse_path, make_pointer) as reverse:
            if forward.build_id != reverse.build_id:
                return None
            found = reverse.search_sorted(term[::-1], prefix=True)
        records = forward.records_at(pointer[1:] for pointer in found.files)
        return SearchStats(records, found.comparisons, False), False

    if kind == "contains":
        contains_index = ContainsIndex.open(contains_path, forward.build_id)
        if contains_index is None:
            return forward.search_contains(term), True
        stats = forward.search_contains_index(contains_index, term)
        contains_index.close()
        return stats or forward.search_contains(term), False

    return forward.search_sorted(term, prefix=kind == "prefix"), False

def search_disk(pattern, forward_path, reverse_path, contains_path, make=tuple):
    """Search the index files without loading them. Used by the command line."""
    def search():
        with DiskIndex(forward_path, make) as forward:
            found = search_key(pattern, forward, reverse_path, contains_path)
            return found and (*found, forward.count)

    stats, contains_missing, count = until_matching(search)
    result = build_search_result(pattern, parse_pattern(pattern)[1], stats, count)
    result["contains_missing"] = contains_missing
    return result

def matches(pattern, value):
    """Check a single value against a pattern, without an index."""
    kind, term = parse_pattern(pattern)
    value = value.lower()
    return {
        "contains": term in value,
        "suffix": value.endswith(term),
        "prefix": value.startswith(term),
        "exact": value == term,
    }[kind]

def parse_condition(text, keys):
    """Split "author=*wells*" into (key number, pattern).

    The key number is None for a plain pattern, which can match any key.
    """
    for number, key in enumerate(keys):
        if text.lower().startswith(key.lower() + "="):
            return number, text[len(key) + 1:]
    name, equals, _ = text.partition("=")
    if equals and "*" not in name:
        raise ValueError(
            f"{name!r} is not a key. Keys: {', '.join(keys)}. "
            f"To look for text with = in it, name the key: '{keys[0]}={text}'"
        )
    return None, text

def search_keys(texts, key_paths, limit=None):
    """Find the records that meet every condition, such as "*wells*" or "title=dune".

    key_paths(number) returns the three index paths of a key, the first being 0.
    Every match is turned into its record's byte offset in the forward index, so
    matches from different keys can be combined before any record is read. With a
    limit, only that many records are read, but all matches are still counted.
    """
    def search():
        with DiskIndex(key_paths(0)[0]) as forward:
            keys = forward.columns[1:forward.key_count + 1]
            conditions = [parse_condition(text, keys) for text in texts]
            wanted = None
            comparisons = 0
            linear_scan = contains_missing = False

            for only_key, pattern in conditions:
                offsets = set()
                for number in range(len(keys)) if only_key is None else [only_key]:
                    path, *other_paths = key_paths(number)
                    if not os.path.exists(path):
                        return None
                    with OffsetIndex(path) as index:
                        found = index.build_id == forward.build_id and search_key(
                            pattern, index, *other_paths
                        )
                    if not found:
                        return None
                    stats, missing = found
                    offsets.update(int(record[-1]) for record in stats.files)
                    comparisons += stats.comparisons
                    linear_scan |= stats.linear_scan
                    contains_missing |= missing
                wanted = offsets if wanted is None else wanted & offsets

            records = [forward.record(offset) for offset in sorted(wanted)[:limit]]
            return {
                "keys": keys,
                "columns": forward.columns,
                "conditions": conditions,
                "count": len(wanted),
                "results": records,
                "stats": SearchStats(records, comparisons, linear_scan),
                "files_searched": forward.count,
                "contains_missing": contains_missing,
            }

    return until_matching(search)
