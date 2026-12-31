"""Time index loading and each search type against generated filenames.

Nothing on disk is scanned: the filenames are fake, the CSV indexes are written
to a temporary directory, and that directory is removed afterwards.
"""
import argparse
import csv
import os
import platform
import random
import statistics
import tempfile
import time

from find import execute_search, load_index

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


def write_index(path, files, reverse):
    """Write a sorted index in the same format as index.py."""
    rows = []
    for name, folder in files:
        key = name.lower()
        rows.append((key[::-1] if reverse else key, name, folder))
    rows.sort()
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Search", "Filename", "Folder Location"])
        writer.writerows(rows)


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

    with tempfile.TemporaryDirectory() as folder:
        forward_path = os.path.join(folder, "sorted_files.csv")
        reverse_path = os.path.join(folder, "rev_sorted_files.csv")
        write_index(forward_path, files, reverse=False)
        write_index(reverse_path, files, reverse=True)

        forward_seconds, forward = timed(load_index, forward_path)
        reverse_seconds, reverse = timed(load_index, reverse_path)

    print("\nIndex load time (not included in the search times below)")
    print(f"  forward index   {forward_seconds:8.3f} s")
    print(f"  reversed index  {reverse_seconds:8.3f} s")

    # Build patterns from a real entry so the narrow searches always match.
    name = files[len(files) // 2][0].lower()
    stem = name.rsplit(".", 1)[0]
    suffix = name[-9:]
    searches = [
        ("exact", name),
        ("prefix", f"{stem[:-2]}*"),
        ("suffix", f"*{suffix}"),
        ("suffix, many matches", "*.md"),
        ("contains (full scan)", f"*{stem[-6:]}*"),
    ]

    print(f"\nSearch time, index already in memory (median of {options.repeat})")
    print(f"  {'search':<30}{'pattern':<28}{'matches':>8}{'time':>14}")
    for label, pattern in searches:
        elapsed, result = median_time(
            options.repeat, execute_search, pattern, forward, reverse
        )
        matches = len(result["results"])
        print(f"  {label:<30}{pattern:<28}{matches:>8,}{elapsed * 1000:>11.4f} ms")

    elapsed, found = median_time(options.repeat, scan_suffix, forward, suffix)
    label = "suffix without reversed index"
    print(f"  {label:<30}{'*' + suffix:<28}{len(found):>8,}{elapsed * 1000:>11.4f} ms")


if __name__ == "__main__":
    main()
