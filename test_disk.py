import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

from find import (
    DiskIndex,
    FileData,
    IndexFileError,
    execute_search,
    load_contains_index,
    load_index,
    search_disk,
)
from index import write_index, write_indexes

REPO = os.path.dirname(os.path.abspath(__file__))


class DiskTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = os.path.realpath(temp.name)
        self.forward_path = os.path.join(self.folder, "sorted_files.csv")
        self.reverse_path = os.path.join(self.folder, "rev_sorted_files.csv")
        self.contains_path = os.path.join(self.folder, "contains.idx")

    def write(self, entries):
        """Write both indexes and return them as sorted in-memory lists."""
        forward = [FileData(n.lower(), n, d) for n, d in entries]
        reverse = [FileData(n.lower()[::-1], n, d) for n, d in entries]
        for records in (forward, reverse):
            records.sort(key=lambda f: f.search_file_name)
        write_indexes(forward, reverse, self.forward_path, self.reverse_path, self.contains_path)
        return forward, reverse

    def search(self, pattern):
        return search_disk(pattern, self.forward_path, self.reverse_path, self.contains_path)

    def names(self, pattern):
        return [f.filename for f in self.search(pattern)["results"]]


class TestSearchDisk(DiskTestCase):
    def test_matches_in_memory_search(self):
        """Random awkward names must give the same results as the API's search."""
        rng = random.Random(7)
        pieces = ["a", "B", "ab", ".md", ",", '"', "\\", "\n", "\r", "\\n", " ", "é", "İ", "文", "\udcff", "\udcc3"]
        for size in (0, 1, 2, 3, 50, 400):
            entries = [
                ("".join(rng.choices(pieces, k=rng.randint(1, 6))), "/" + rng.choice(pieces))
                for _ in range(size)
            ]
            forward, reverse = self.write(entries)
            self.assertEqual(load_index(self.forward_path), forward)
            self.assertEqual(load_index(self.reverse_path), reverse)
            contains = load_contains_index(self.contains_path, self.forward_path)

            texts = pieces + [n for n, _ in entries[:60]] + [n[1:4] for n, _ in entries[:60]] + ["", "zzz", "a.md"]
            for text in texts:
                for pattern in (text, text + "*", "*" + text, f"*{text}*"):
                    with self.subTest(size=size, pattern=pattern):
                        expected = execute_search(pattern, forward, reverse)
                        actual = self.search(pattern)
                        self.assertEqual(actual["results"], expected["results"])
                        self.assertEqual(actual["match_term"], expected["match_term"])
                        self.assertEqual(actual["files_searched"], size)
                        indexed = execute_search(pattern, forward, reverse, contains)
                        self.assertEqual(indexed["results"], expected["results"])

    def test_finds_first_and_last_and_all_duplicates(self):
        self.write([("a.md", "/1"), ("m.md", "/1"), ("m.md", "/2"), ("m.md", "/3"), ("z.md", "/1")])
        self.assertEqual(self.names("a.md"), ["a.md"])
        self.assertEqual(self.names("z.md"), ["z.md"])
        folders = [f.folder_location for f in self.search("M.md")["results"]]
        self.assertEqual(folders, ["/1", "/2", "/3"])

    def test_contains_ignores_matches_in_the_folder(self):
        self.write([("notes.txt", "/readme"), ("readme.md", "/docs")])
        self.assertEqual(self.names("*readme*"), ["readme.md"])

    def test_binary_search_reads_few_lines(self):
        self.write([(f"file{n:05d}.txt", "/docs") for n in range(10_000)])
        for pattern in ("file07321.txt", "file07321*", "*07321.txt"):
            self.assertLess(self.search(pattern)["stats"].comparisons, 40)


class TestContainsIndex(DiskTestCase):
    def setUp(self):
        super().setUp()
        self.entries = [(f"file{n:05d}.txt", "/docs") for n in range(10_000)]
        self.entries += [("Test_a_test.md", "/1"), ("test_a_test.md", "/2")]
        self.forward, self.reverse = self.write(self.entries)

    def check(self, pattern, linear_scan, memory_scan=None):
        contains = load_contains_index(self.contains_path, self.forward_path)
        plain = execute_search(pattern, self.forward, self.reverse)["results"]
        memory_scan = linear_scan if memory_scan is None else memory_scan
        for result, linear_scan in (
            (self.search(pattern), linear_scan),
            (execute_search(pattern, self.forward, self.reverse, contains), memory_scan),
        ):
            self.assertEqual(result["results"], plain)
            self.assertEqual(result["stats"].linear_scan, linear_scan)
            if not linear_scan:
                self.assertLess(result["stats"].comparisons, 50)

    def test_narrow_search_is_not_a_scan(self):
        self.check("*e0732*", linear_scan=False)
        self.check("*missing*", linear_scan=False)

    def test_term_found_twice_in_a_name_is_reported_once(self):
        self.check("*test*", linear_scan=False)
        self.assertEqual(len(self.search("*test*")["results"]), 2)

    def test_one_letter_term(self):
        self.check("*_*", linear_scan=False)

    def test_very_common_term_is_scanned_in_memory_only(self):
        self.check("*file*", linear_scan=False, memory_scan=True)

    def test_empty_term_matches_everything(self):
        self.check("*", linear_scan=True)

    def test_missing_or_mismatched_index_falls_back_to_a_scan(self):
        old = self.contains_path + ".old"
        shutil.copy(self.contains_path, old)
        self.write(self.entries[5:])
        self.assertFalse(self.search("*e0732*")["contains_missing"])

        shutil.copy(old, self.contains_path)  # from a different build
        self.assertIsNone(load_contains_index(self.contains_path, self.forward_path))
        self.assertTrue(self.search("*e0732*")["contains_missing"])
        self.check("*e0732*", linear_scan=True)

        os.remove(self.contains_path)
        self.check("*e0732*", linear_scan=True)


class TestIndexFile(DiskTestCase):
    def test_every_file_is_one_line(self):
        self.write([("two\nlines.txt", "/a\r\nb"), ("plain.txt", "/a")])
        with open(self.forward_path, "rb") as handle:
            self.assertEqual(handle.read().count(b"\n"), 3)
        with DiskIndex(self.forward_path) as index:
            self.assertEqual(index.count, 2)
        self.assertEqual(
            sorted(os.listdir(self.folder)),
            ["contains.idx", "rev_sorted_files.csv", "sorted_files.csv"],
        )

    def test_old_format_still_loads_but_is_refused_on_disk(self):
        with open(self.forward_path, "w", newline="") as handle:
            handle.write("Search,Filename,Folder Location\r\na\\n.md,a\\n.md,/docs\r\n")
        self.assertEqual(load_index(self.forward_path), [FileData("a\\n.md", "a\\n.md", "/docs")])
        with self.assertRaisesRegex(IndexFileError, "older format"):
            self.search("a*")

    def test_missing_or_empty_index_is_a_clear_error(self):
        with self.assertRaisesRegex(IndexFileError, "No index found"):
            self.search("a*")
        with open(self.forward_path, "w"):
            pass
        with self.assertRaisesRegex(IndexFileError, "is empty"):
            self.search("a*")

    def test_command_reports_a_missing_index_without_a_traceback(self):
        result = subprocess.run(
            [sys.executable, os.path.join(REPO, "find.py"), "a*"],
            env={**os.environ, "PALINDEX_DATA_DIR": self.folder},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("No index found", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    @unittest.skipUnless(sys.platform == "linux", "needs filenames that are not valid UTF-8")
    def test_non_utf8_filename_end_to_end(self):
        docs = os.path.join(self.folder, "docs")
        os.mkdir(docs)
        path = os.path.join(os.fsencode(docs), b"caf\xe9.md")
        with open(path, "wb"):
            pass
        with open(os.path.join(self.folder, "list.idx"), "w") as handle:
            handle.write(docs + "\n")
        env = {**os.environ, "PALINDEX_DATA_DIR": self.folder}
        subprocess.run([sys.executable, os.path.join(REPO, "index.py")], env=env, check=True, timeout=30)
        result = subprocess.run(
            [sys.executable, os.path.join(REPO, "find.py"), "--small", "*.md"],
            env=env, capture_output=True, timeout=30,
        )
        self.assertEqual(result.stdout, path + b"\n")


if __name__ == "__main__":
    unittest.main()
