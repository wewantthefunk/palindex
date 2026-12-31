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
                filename = filename.strip().replace('\u202f', '')
                rows.append((filename, location))

    write_indexes(COLUMNS, rows, FORWARD_PATH, REVERSE_PATH, CONTAINS_PATH)

def read_csv(path, key):
    """Read a CSV file with a header line, moving the key column to the front.

    Returns (columns, rows, number of rows skipped because their key is empty).
    """
    with open(path, 'r', newline='', encoding='utf-8-sig') as csvfile:
        reader = csv.reader(csvfile)
        columns = [column.strip() for column in next(reader, [])]
        matches = [i for i, column in enumerate(columns) if column.lower() == key.strip().lower()]
        if len(matches) != 1:
            problem = "More than one column is" if matches else "No column is"
            raise ValueError(f"{problem} called {key!r}. Columns: {', '.join(columns)}")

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
            value = row.pop(matches[0]).strip()
            if value:
                rows.append((value, *row))
            else:
                skipped += 1

    if not rows:
        raise ValueError("There are no rows to index.")
    columns.insert(0, columns.pop(matches[0]))
    return columns, rows, skipped

def index_csv(path, key, name=None):
    """Index a CSV file as a collection, separate from the file index."""
    name = name or os.path.splitext(os.path.basename(path))[0]
    try:
        paths = collection_paths(name)
    except ValueError as exc:
        raise ValueError(f"{exc} Choose one with --name, or COLLECTION= with make.") from None
    try:
        columns, rows, skipped = read_csv(path, key)
    except UnicodeDecodeError:
        raise ValueError("The file isn't UTF-8. Save it as UTF-8 and try again.") from None
    os.makedirs(os.path.dirname(paths[0]), exist_ok=True)
    write_indexes(columns, rows, *paths)

    print(f"Indexed {len(rows):,} records by {columns[0]}. Search them with: --in {name}")
    if skipped:
        print(f"Skipped {skipped:,} rows with an empty {columns[0]}.")

def main():
    parser = argparse.ArgumentParser(
        description="Index the folders in data/list.idx, or a CSV file with --csv."
    )
    parser.add_argument('--csv', metavar='FILE', help="index this CSV file instead of folders")
    parser.add_argument('--key', metavar='COLUMN', help="the CSV column to search by")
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
