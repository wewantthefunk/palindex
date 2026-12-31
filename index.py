#!/usr/bin/env python3
import os

from engine import write_indexes
from find import BASE_DIR, CONTAINS_PATH, FORWARD_PATH, LIST_PATH, REVERSE_PATH

# In Docker, host folders are mounted under this prefix. It is left out of the index.
SCAN_ROOT = os.environ.get('PALINDEX_SCAN_ROOT', '')
COLUMNS = ('Filename', 'Folder Location')

def main():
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

if __name__ == "__main__":
    main()
