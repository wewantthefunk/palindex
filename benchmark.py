"""Time index loading and each search type against generated filenames.

Nothing on disk is scanned: the filenames are fake, the CSV indexes are written
to a temporary directory, and that directory is removed afterwards.
"""
import argparse
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time

from engine import (
    execute_search,
    load_indexes,
    search_contains,
    search_disk,
    write_indexes,
)
from find import FileData
from index import COLUMNS

WORDS = [
    "account", "backup", "budget", "client", "config", "data", "design",
    "draft", "export", "final", "image", "index", "invoice", "meeting",
    "module", "notes", "photo", "project", "readme", "report", "sample",
    "schema", "server", "summary", "test", "utils", "video", "widget",
]
EXTENSIONS = [
    "css", "csv", "html", "jpg", "js", "json", "log", "md", "pdf", "png",
    "py", "sh", "sql", "toml", "txt", "xml", "yaml", "zip",
]


def generate_files(count, seed):
    """Return (filename, folder) pairs. The same seed gives the same files."""
    rng = random.Random(seed)
    files = []
    for _ in range(count):
        first, second = rng.choices(WORDS, k=2)
        name = f"{first}_{second}_{rng.randrange(1_000_000):06d}.{rng.choice(EXTENSIONS)}"
        files.append((name, f"/home/you/{rng.choice(WORDS)}/{rng.choice(WORDS)}"))
    return files


def run_command(folder, pattern):
    """Run find.py as a user would, including starting Python."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "find.py")
    subprocess.run(
        [sys.executable, script, "--small", pattern],
        env={**os.environ, "PALINDEX_DATA_DIR": folder},
        stdout=subprocess.DEVNULL, check=True,
    )


def timed(function, *args):
    started_at = time.perf_counter()
    result = function(*args)
    return time.perf_counter() - started_at, result


def median_time(repeat, function, *args):
    runs = [timed(function, *args) for _ in range(repeat)]
    return statistics.median(elapsed for elapsed, _ in runs), runs[-1][1]


def scan_suffix(files, suffix):
    """What a suffix search costs without the reversed index."""
    return [f for f in files if f.search_file_name.endswith(suffix)]


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--files", type=positive_int, default=500_000)
    parser.add_argument("--repeat", type=positive_int, default=15,
                        help="runs per search; the median is reported")
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()

    print(f"Python {platform.python_version()}, {options.files:,} generated filenames")
    files = generate_files(options.files, options.seed)

    # Build patterns from a real entry so the narrow searches always match.
    name = files[len(files) // 2][0].lower()
    stem = name.rsplit(".", 1)[0]
    suffix = name[-9:]
    searches = [
        ("exact", name),
        ("prefix", f"{stem[:-2]}*"),
        ("suffix", f"*{suffix}"),
        ("suffix, many matches", "*.md"),
        ("contains", f"*{stem[-6:]}*"),
        ("contains, very common", "*e*"),
    ]

    with tempfile.TemporaryDirectory() as folder:
        forward_path = os.path.join(folder, "sorted_files.csv")
        reverse_path = os.path.join(folder, "rev_sorted_files.csv")
        contains_path = os.path.join(folder, "contains.idx")
        paths = (forward_path, reverse_path, contains_path)
        write_seconds, _ = timed(write_indexes, COLUMNS, files, *paths)
        sizes = [os.path.getsize(path) for path in paths]

        # Before loading anything, so a large heap can't slow these down.
        on_disk = {
            pattern: median_time(options.repeat, search_disk, pattern, *paths)[0]
            for _, pattern in searches
        }
        command = {
            pattern: median_time(options.repeat, run_command, folder, pattern)[0]
            for _, pattern in searches
        }
        load_seconds, (forward, reverse, contains) = timed(
            load_indexes, *paths, FileData._make
        )

    print(f"\nSorting and writing the index files took {write_seconds:.1f} s")
    for label, size in zip(("forward", "reversed", "contains"), sizes):
        print(f"  {label + ' index':<16}{size / 1e6:6.0f} MB")

    print(f"\nLoading the index took {load_seconds:.2f} s (API only, not included in memory times)")

    print(f"\nSearch time in ms (median of {options.repeat}, index files in the disk cache)")
    print("  in memory: index already loaded, as in the API")
    print("  on disk:   opening the index file and searching it")
    print("  command:   all of find.py, including starting Python")
    print(f"\n  {'search':<30}{'pattern':<28}{'matches':>8}{'in memory':>12}{'on disk':>12}{'command':>12}")
    for label, pattern in searches:
        elapsed, result = median_time(
            options.repeat, execute_search, pattern, forward, reverse, contains
        )
        times = "".join(f"{t * 1000:>12.4f}" for t in (elapsed, on_disk[pattern], command[pattern]))
        print(f"  {label:<30}{pattern:<28}{len(result['results']):>8,}{times}")

    elapsed, found = median_time(options.repeat, scan_suffix, forward, suffix)
    label = "suffix without reversed index"
    print(f"  {label:<30}{'*' + suffix:<28}{len(found):>8,}{elapsed * 1000:>12.4f}")

    term = stem[-6:]
    elapsed, found = median_time(options.repeat, search_contains, forward, term)
    label = "contains without its index"
    print(f"  {label:<30}{'*' + term + '*':<28}{len(found.files):>8,}{elapsed * 1000:>12.4f}")


if __name__ == "__main__":
    main()
