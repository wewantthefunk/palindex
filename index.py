#!/usr/bin/env python3
import argparse
import csv
import os
import sys

from engine import write_indexes
from find import (
    BASE_DIR,
    CONTAINS_PATH,
    FORWARD_PATH,
    LIST_PATH,
    REVERSE_PATH,
    collection_paths,
)

# In Docker, host folders are mounted under this prefix. It is left out of the index.
SCAN_ROOT = os.environ.get('PALINDEX_SCAN_ROOT', '')
COLUMNS = ('Filename', 'Folder Location')

def index_folders():
    with open(LIST_PATH, 'r') as f:
        folders = [
            os.path.normpath(os.path.join(BASE_DIR, line.strip()))
            for line in f if line.strip()
        ]

    rows = []

    for folder in folders:
        for root, dirs, files in os.walk(SCAN_ROOT + folder):
            location = root[len(SCAN_ROOT):]
            for filename in files:
                rows.append((filename, location))

    write_indexes(COLUMNS, rows, FORWARD_PATH, REVERSE_PATH, CONTAINS_PATH)

def find_keys(columns, key):
    """Return the positions of the key columns, given as "title" or "title,author"."""
    names = [column.lower() for column in columns]
    wanted = [key.strip().lower()]
    if wanted[0] not in names:  # not a single column that has a comma in its name
        wanted = [name.strip().lower() for name in next(csv.reader([key], skipinitialspace=True))]
    for name in wanted:
        if names.count(name) != 1:
            problem = "More than one column is" if name in names else "No column is"
            raise ValueError(f"{problem} called {name!r}. Columns: {', '.join(columns)}")
        if wanted.count(name) > 1:
            raise ValueError(f"The key {name!r} is listed twice.")
    return [names.index(name) for name in wanted]

def read_csv(path, key):
    """Read a CSV file with a header line, moving the key columns to the front.

    Returns (columns, rows, number of keys, number of rows skipped because
    their first key is empty).
    """
    with open(path, 'r', newline='', encoding='utf-8-sig') as csvfile:
        reader = csv.reader(csvfile)
        columns = [column.strip() for column in next(reader, [])]
        keys = find_keys(columns, key)
        others = [i for i in range(len(columns)) if i not in keys]

        rows = []
        skipped = 0
        for row in reader:
            if not row:
                continue
            if len(row) != len(columns):
                raise ValueError(
                    f"The row ending on line {reader.line_num} has {len(row)} values, "
                    f"but there are {len(columns)} columns."
                )
            values = [row[i].strip() for i in keys]
            if values[0]:
                rows.append((*values, *(row[i] for i in others)))
            else:
                skipped += 1

    if not rows:
        raise ValueError("There are no rows to index.")
    return [columns[i] for i in keys + others], rows, len(keys), skipped

def index_csv(path, key, name=None):
    """Index a CSV file as a collection, separate from the file index.

    Returns the number of rows skipped because their first key is empty.
    """
    name = name or os.path.splitext(os.path.basename(path))[0]
    try:
        paths = collection_paths(name)
    except ValueError as exc:
        raise ValueError(f"{exc} Choose one with --name, or COLLECTION= with make.") from None
    try:
        columns, rows, key_count, skipped = read_csv(path, key)
    except UnicodeDecodeError:
        raise ValueError("The file isn't UTF-8. Save it as UTF-8 and try again.") from None
    os.makedirs(os.path.dirname(paths[0]), exist_ok=True)
    extra_paths = [collection_paths(name, number) for number in range(1, key_count)]
    write_indexes(columns, rows, *paths, extra_paths=extra_paths)

    # Remove what is left of an earlier index that had more keys.
    number = key_count
    while old_paths := [p for p in collection_paths(name, number) if os.path.exists(p)]:
        for old_path in old_paths:
            os.remove(old_path)
        number += 1

    print(f"Indexed {len(rows):,} records by {' and '.join(columns[:key_count])}. Search them with: --in {name}")
    if skipped:
        print(f"Skipped {skipped:,} rows with an empty {columns[0]}.")
    return skipped

def main():
    parser = argparse.ArgumentParser(
        description="Index the folders in data/list.idx, or a CSV file with --csv."
    )
    parser.add_argument('--csv', metavar='FILE', help="index this CSV file instead of folders")
    parser.add_argument('--key', metavar='COLUMN', help="the CSV column to search by, or several: title,author")
    parser.add_argument('--name', help="what to call the collection (default: the CSV's filename)")
    args = parser.parse_args()

    if args.csv is None:
        if args.key is not None or args.name is not None:
            parser.error("--key and --name need --csv")
        index_folders()
        return
    if not args.key:
        parser.error("--csv needs --key, the column to search by")
    try:
        index_csv(args.csv, args.key, args.name)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Could not index {args.csv}: {exc}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
