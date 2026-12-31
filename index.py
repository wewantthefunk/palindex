#!/usr/bin/env python3
import os
import csv

# Resolve symlinks so the index is found from any working directory.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.environ.get('PALINDEX_DATA_DIR', os.path.join(BASE_DIR, 'data'))
LIST_PATH = os.path.join(DATA_DIR, 'list.idx')
FORWARD_PATH = os.path.join(DATA_DIR, 'sorted_files.csv')
REVERSE_PATH = os.path.join(DATA_DIR, 'rev_sorted_files.csv')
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

    with open(FORWARD_PATH, 'w', newline='') as csvfile:
        fieldnames = ['Search', 'Filename', 'Folder Location']
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)

        writer.writeheader()
        for file in sorted_files:
            writer.writerow({'Search': file.search_file_name, 'Filename': file.filename, 'Folder Location': file.folder_location})

    with open(REVERSE_PATH, 'w', newline='') as csvfile:
        fieldnames = ['Search', 'Filename', 'Folder Location']
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)

        writer.writeheader()
        for file in rev_sorted_files:
            writer.writerow({'Search': file.search_file_name, 'Filename': file.filename, 'Folder Location': file.folder_location})

if __name__ == "__main__":
    main()
