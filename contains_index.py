"""Index for contains searches: a suffix array over the distinct filenames.

Slide a window along "readme.md" and you get "readme.md", "eadme.md", "adme.md"
and so on. Sort the windows of every filename, and all the names containing
"adme" sit together, because one of their windows starts with it. Binary search
then finds them, just as it does for a prefix.

The windows themselves aren't stored, only the position where each one starts.

File layout:
    header     HEADER_SIZE bytes of text, padded with spaces
    names      for each distinct name: the name, a line break, then an ENTRY
               saying where its rows are in the forward index
    positions  the start of every window, sorted by the text found there
"""
import mmap
import os
import struct
import sys
from array import array
from bisect import bisect_left, bisect_right
from collections import defaultdict

MAGIC = "palindex-contains-v1"
HEADER_SIZE = 128
ENTRY = struct.Struct("<QII")  # byte offset of the first row, its number, row count


def write_contains_index(path, build_id, names, encode):
    """Write the index.

    names yields (name, byte offset, row number, row count) in forward index
    order. encode turns text into the bytes to store, without line breaks.
    build_id ties this file to the forward index its entries point into.
    """
    buffer = bytearray(HEADER_SIZE)
    windows = defaultdict(lambda: array("Q"))
    for name, offset, row, count in names:
        encoded = encode(name)
        start = len(buffer)
        buffer += encoded + b"\n"

        if len(encoded) == len(name):
            starts = range(start, start + len(name))
        else:
            # Some characters take several bytes. Only start windows between them.
            starts = []
            for char in name:
                starts.append(start)
                start += len(encode(char))
        for position in starts:
            windows[bytes(buffer[position:position + 2])].append(position)
        buffer += ENTRY.pack(offset, row, count)

    data = bytes(buffer)
    del buffer
    typecode = "I" if len(data) < 2 ** 32 else "Q"
    header = f"{MAGIC} {build_id} {len(data)} {typecode} {sys.byteorder}"

    def window(position):
        return data[position:data.find(b"\n", position) + 1]

    temp_path = path + ".tmp"
    with open(temp_path, "wb") as handle:
        handle.write(header.encode("ascii").ljust(HEADER_SIZE))
        handle.write(memoryview(data)[HEADER_SIZE:])
        # Sorting one group of windows at a time keeps the memory use low.
        for group in sorted(windows):
            array(typecode, sorted(windows.pop(group), key=window)).tofile(handle)
    os.replace(temp_path, path)


class ContainsIndex:
    """Search an index held in data, which is either bytes or an open mmap."""

    def __init__(self, data, build_id):
        self.data = data
        fields = data[:HEADER_SIZE].decode("ascii", "replace").split()
        if len(fields) != 5 or fields[:2] != [MAGIC, build_id] or fields[4] != sys.byteorder:
            raise ValueError("not a contains index for this forward index")
        self.view = memoryview(data)
        self.positions = self.view[int(fields[2]):].cast(fields[3])

    @classmethod
    def open(cls, path, build_id, in_memory=False):
        """Return the index, or None if there isn't one matching build_id."""
        data = None
        try:
            with open(path, "rb") as handle:
                if in_memory:
                    data = handle.read()
                else:
                    data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
            return cls(data, build_id)
        except (FileNotFoundError, ValueError):
            if isinstance(data, mmap.mmap):
                data.close()
            return None

    def close(self):
        self.positions.release()
        self.view.release()
        if isinstance(self.data, mmap.mmap):
            self.data.close()

    def find(self, needle, limit=None):
        """Find the names containing needle, which must already be encoded.

        Returns (entries, comparisons), with entries in forward index order.
        entries is None if there are more than limit hits.
        """
        comparisons = 0

        def window(position):
            nonlocal comparisons
            comparisons += 1
            return self.data[position:position + len(needle)]

        first = bisect_left(self.positions, needle, key=window)
        last = bisect_right(self.positions, needle, lo=first, key=window)
        if limit is not None and last - first > limit:
            return None, comparisons

        # A name can contain needle twice, so collect each entry only once.
        entries = {self.data.find(b"\n", p) + 1 for p in self.positions[first:last]}
        return [
            ENTRY.unpack(self.data[start:start + ENTRY.size]) for start in sorted(entries)
        ], comparisons
