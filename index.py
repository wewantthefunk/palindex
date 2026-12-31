#!/usr/bin/env python3
import os
import csv
import uuid
from itertools import groupby

from contains_index import write_contains_index
from find import INDEX_ENCODING, INDEX_FORMAT, encode_field, escape_field

# Resolve symlinks so the index is found from any working directory.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.environ.get('PALINDEX_DATA_DIR', os.path.join(BASE_DIR, 'data'))
LIST_PATH = os.path.join(DATA_DIR, 'list.idx')
FORWARD_PATH = os.path.join(DATA_DIR, 'sorted_files.csv')
REVERSE_PATH = os.path.join(DATA_DIR, 'rev_sorted_files.csv')
CONTAINS_PATH = os.path.join(DATA_DIR, 'contains.idx')
# In Docker, host folders are mounted under this prefix. It is left out of the index.
SCAN_ROOT = os.environ.get('PALINDEX_SCAN_ROOT', '')

class FileData:
    def __init__(self, search_file_name, filename, folder_location):
        self.search_file_name = search_file_name
        self.filename = filename
        self.folder_location = folder_location

def quick_sort(files):
    if len(files) <= 1:
        return files
    else:
        pivot = files[len(files) // 2]
        left = [x for x in files if x.search_file_name < pivot.search_file_name]
        middle = [x for x in files if x.search_file_name == pivot.search_file_name]
        right = [x for x in files if x.search_file_name > pivot.search_file_name]
        return quick_sort(left) + middle + quick_sort(right)

def write_index(path, files, build_id=''):
    """Write files, already sorted by search key, in the format find.py reads."""
    # Replace the old index only once the new one is complete, so a search
    # running at the same time never sees half a file.
    temp_path = path + '.tmp'
    with open(temp_path, 'w', newline='', **INDEX_ENCODING) as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(['Search', 'Filename', 'Folder Location', INDEX_FORMAT, len(files), build_id])
        for file in files:
            writer.writerow(map(escape_field, (file.search_file_name, file.filename, file.folder_location)))
    os.replace(temp_path, path)

def distinct_names(forward_path, sorted_files):
    """Yield (name, byte offset, row number, row count) for write_contains_index."""
    with open(forward_path, 'rb') as handle:
        offset = len(handle.readline())
        row = 0
        for name, group in groupby(sorted_files, key=lambda f: f.search_file_name):
            count = size = 0
            for _ in group:
                count += 1
                size += len(handle.readline())
            yield name, offset, row, count
            offset += size
            row += count

def write_indexes(sorted_files, rev_sorted_files, forward_path=FORWARD_PATH,
                  reverse_path=REVERSE_PATH, contains_path=CONTAINS_PATH):
    build_id = uuid.uuid4().hex
    write_index(forward_path, sorted_files, build_id)
    write_index(reverse_path, rev_sorted_files, build_id)
    write_contains_index(
        contains_path, build_id, distinct_names(forward_path, sorted_files), encode_field
    )

def main():
    with open(LIST_PATH, 'r') as f:
        folders = [
            os.path.normpath(os.path.join(BASE_DIR, line.strip()))
            for line in f if line.strip()
        ]
        
    file_list = []
    rev_file_list = []

    for folder in folders:
        for root, dirs, files in os.walk(SCAN_ROOT + folder):
            location = root[len(SCAN_ROOT):]
            for filename in files:
                filename = filename.strip().replace('\u202f', '')
                file_data = FileData(filename.lower(), filename, location)
                file_list.append(file_data)
                rev_file_data = FileData(filename.lower()[::-1], filename, location)
                rev_file_list.append(rev_file_data)

    sorted_files = quick_sort(file_list)
    rev_sorted_files = quick_sort(rev_file_list)

    write_indexes(sorted_files, rev_sorted_files)

if __name__ == "__main__":
    main()
