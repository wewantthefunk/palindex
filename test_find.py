import re
import tempfile
import unittest
from io import StringIO
from unittest.mock import patch

from engine import (
    binary_search,
    binary_search_startswith,
    execute_search,
    search_contains,
    search_prefix,
)
from find import (
    FileData,
    parse_args,
    print_match,
    print_read_results,
    print_small_results,
)


def make_forward_index(entries):
    records = [
        FileData(name.lower(), name, folder)
        for name, folder in entries
    ]
    return sorted(records, key=lambda f: f.search_file_name)


def make_reverse_index(entries):
    records = [
        FileData(name.lower()[::-1], name, folder)
        for name, folder in entries
    ]
    return sorted(records, key=lambda f: f.search_file_name)


def suffix_search(rev_index, pattern):
    suffix = pattern[1:].lower()
    return binary_search_startswith(rev_index, suffix[::-1])


class TestSearchPrefix(unittest.TestCase):
    def test_lowercases_mixed_case_names(self):
        self.assertEqual(search_prefix("gnP.2D2r", "gnp.2d"), "gnp.2d")


class TestBinarySearch(unittest.TestCase):
    def setUp(self):
        self.files = make_forward_index([
            ("alpha.txt", "/tmp/a"),
            ("Beta.txt", "/tmp/b"),
            ("gamma.txt", "/tmp/c"),
        ])

    def test_exact_match_is_case_insensitive(self):
        result = binary_search(self.files, "beta.txt")
        self.assertEqual(len(result.files), 1)
        self.assertEqual(result.files[0].filename, "Beta.txt")
        self.assertEqual(result.files[0].folder_location, "/tmp/b")

    def test_exact_match_returns_all_duplicates(self):
        files = make_forward_index([
            ("requirements.txt", "/tmp/a"),
            ("requirements.txt", "/tmp/b"),
            ("requirements.txt", "/tmp/c"),
            ("other.txt", "/tmp/d"),
        ])
        result = binary_search(files, "requirements.txt")
        folders = [f.folder_location for f in result.files]
        self.assertEqual(folders, ["/tmp/a", "/tmp/b", "/tmp/c"])

    def test_missing_file(self):
        result = binary_search(self.files, "missing.txt")
        self.assertEqual(result.files, [None])


class TestBinarySearchStartswith(unittest.TestCase):
    def setUp(self):
        self.files = make_forward_index([
            ("readme.md", "/tmp/a"),
            ("README-old.txt", "/tmp/b"),
            ("notes.txt", "/tmp/c"),
        ])

    def test_prefix_match_is_case_insensitive(self):
        result = binary_search_startswith(self.files, "readme")
        names = [f.filename for f in result.files if f is not None]
        self.assertEqual(names, ["README-old.txt", "readme.md"])


class TestSuffixSearch(unittest.TestCase):
    def setUp(self):
        self.rev_index = make_reverse_index([
            ("R2D2.png", "/home/you/Downloads"),
            ("thunderbird-old2.png", "/usr/share/icons"),
            ("dodgindiamond2.png", "/usr/share/app-install/icons"),
            ("other2d2.png", "/tmp"),
        ])

    def test_suffix_pattern_finds_r2d2(self):
        result = suffix_search(self.rev_index, "*2d2.png")
        names = [f.filename for f in result.files if f is not None]
        self.assertIn("R2D2.png", names)
        self.assertIn("other2d2.png", names)

    def test_suffix_pattern_does_not_match_shorter_suffix(self):
        result = suffix_search(self.rev_index, "*2d2.png")
        names = [f.filename for f in result.files if f is not None]
        self.assertNotIn("thunderbird-old2.png", names)
        self.assertNotIn("dodgindiamond2.png", names)

    def test_suffix_pattern_with_mixed_case_index_entry(self):
        legacy_rev_index = sorted([
            FileData("R2D2.png"[::-1], "R2D2.png", "/home/you/Downloads"),
            FileData("thunderbird-old2.png"[::-1], "thunderbird-old2.png", "/usr/share/icons"),
        ], key=lambda f: f.search_file_name)

        result = binary_search_startswith(legacy_rev_index, "2d2.png"[::-1])
        names = [f.filename for f in result.files if f is not None]
        self.assertEqual(names, ["R2D2.png"])


class TestSearchContains(unittest.TestCase):
    def setUp(self):
        self.files = make_forward_index([
            ("my-readme-notes.txt", "/tmp/a"),
            ("alpha.txt", "/tmp/b"),
        ])

    def test_contains_match(self):
        result = search_contains(self.files, "readme")
        names = [f.filename for f in result.files if f is not None]
        self.assertEqual(names, ["my-readme-notes.txt"])

    def test_contains_no_match(self):
        result = search_contains(self.files, "missing")
        self.assertEqual(result.files, [None])


class TestExecuteSearch(unittest.TestCase):
    def setUp(self):
        self.forward = make_forward_index([
            ("readme.md", "/tmp/a"),
            ("requirements.txt", "/tmp/a"),
            ("requirements.txt", "/tmp/b"),
            ("my-readme-notes.txt", "/tmp/b"),
            ("R2D2.png", "/home/you/Downloads"),
            ("thunderbird-old2.png", "/usr/share/icons"),
        ])
        # Each distinct name backwards, then its byte offset (only used on disk),
        # first row and row count.
        names = [f.search_file_name for f in self.forward]
        self.reverse = sorted(
            (name[::-1], 0, names.index(name), names.count(name)) for name in set(names)
        )

    def test_exact_search(self):
        result = execute_search("requirements.txt", self.forward, self.reverse)
        self.assertEqual(len(result["results"]), 2)
        folders = {f.folder_location for f in result["results"]}
        self.assertEqual(folders, {"/tmp/a", "/tmp/b"})

    def test_exact_search_single(self):
        result = execute_search("readme.md", self.forward, self.reverse)
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0].filename, "readme.md")

    def test_suffix_search(self):
        result = execute_search("*2d2.png", self.forward, self.reverse)
        names = [f.filename for f in result["results"]]
        self.assertEqual(names, ["R2D2.png"])

    def test_suffix_search_follows_pointers_to_every_duplicate(self):
        result = execute_search("*ments.txt", self.forward, self.reverse)
        folders = [f.folder_location for f in result["results"]]
        self.assertEqual(folders, ["/tmp/a", "/tmp/b"])
        self.assertEqual(result["files_searched"], len(self.forward))

    def test_contains_search(self):
        result = execute_search("*readme*", self.forward, self.reverse)
        names = [f.filename for f in result["results"]]
        self.assertEqual(sorted(names), ["my-readme-notes.txt", "readme.md"])


class TestParseArgs(unittest.TestCase):
    def test_verbose_flag(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "--verbose", "*2d2.png"])
        self.assertTrue(verbose)
        self.assertFalse(use_cache)
        self.assertFalse(read_files)
        self.assertFalse(small_output)
        self.assertEqual(api_url, "http://localhost:8080")
        self.assertEqual(args, ["*2d2.png"])

    def test_verbose_short_flag(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "-v", "readme.md"])
        self.assertTrue(verbose)
        self.assertFalse(use_cache)
        self.assertEqual(args, ["readme.md"])

    def test_cache_flag(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "--cache", "*2d2.png"])
        self.assertFalse(verbose)
        self.assertTrue(use_cache)
        self.assertEqual(args, ["*2d2.png"])

    def test_cache_and_verbose(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "--cache", "-v", "readme*"])
        self.assertTrue(verbose)
        self.assertTrue(use_cache)
        self.assertEqual(args, ["readme*"])

    def test_read_flag(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "--read", "readme.md"])
        self.assertFalse(verbose)
        self.assertFalse(use_cache)
        self.assertTrue(read_files)
        self.assertEqual(args, ["readme.md"])

    def test_small_flag(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "--small", "readme.md"])
        self.assertFalse(verbose)
        self.assertFalse(use_cache)
        self.assertFalse(read_files)
        self.assertTrue(small_output)
        self.assertEqual(args, ["readme.md"])

    def test_url_flag(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args([
            "find.py", "--cache", "--url", "http://api.example:9000", "readme.md"
        ])
        self.assertTrue(use_cache)
        self.assertEqual(api_url, "http://api.example:9000")
        self.assertEqual(args, ["readme.md"])

    def test_pattern_only(self):
        verbose, use_cache, read_files, small_output, api_url, collection, args = parse_args(["find.py", "readme.md"])
        self.assertFalse(verbose)
        self.assertFalse(use_cache)
        self.assertFalse(read_files)
        self.assertFalse(small_output)
        self.assertEqual(args, ["readme.md"])


class TestPrintMatch(unittest.TestCase):
    RED = "\033[91m"
    RESET = "\033[00m"

    def render(self, folder, filename, match_term):
        output = StringIO()
        with patch('sys.stdout', output):
            print_match(folder, filename, match_term)
        return output.getvalue()

    def strip_colors(self, text):
        return re.sub(r"\033\[\d+m", "", text)

    def test_output_without_colors_equals_original_path(self):
        cases = [
            ("test_a_test_b_test.txt", "test"),
            ("Test_a_TEST.txt", "test"),
            ("testtest.txt", "test"),
            ("readme.md", "readme.md"),
            ("notes.txt", "missing"),
            ("notes.txt", ""),
        ]
        for filename, term in cases:
            with self.subTest(filename=filename, term=term):
                output = self.render("/tmp/a", filename, term)
                self.assertEqual(self.strip_colors(output), f"/tmp/a/{filename}\n")

    def test_every_occurrence_is_highlighted(self):
        output = self.render("/tmp/a", "test_a_test_b_test.txt", "test")
        hit = f"{self.RED}test{self.RESET}"
        self.assertEqual(output, f"/tmp/a/{hit}_a_{hit}_b_{hit}.txt\n")


class TestReadResults(unittest.TestCase):
    def test_print_read_results(self):
        with tempfile.NamedTemporaryFile(mode='w', delete=False) as handle:
            handle.write("hello world\n")
            path = handle.name

        output = StringIO()
        with patch('sys.stdout', output):
            print_read_results([path])

        self.assertIn(f"=== {path} ===", output.getvalue())
        self.assertIn("hello world", output.getvalue())


class TestSmallResults(unittest.TestCase):
    def test_print_small_results(self):
        output = StringIO()
        with patch('sys.stdout', output):
            print_small_results(["/tmp/a/readme.md", "/tmp/b/readme.md"])

        self.assertEqual(
            output.getvalue(),
            "/tmp/a/readme.md\n/tmp/b/readme.md\n",
        )


if __name__ == "__main__":
    unittest.main()
