import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.abspath(__file__))
BOOKS = os.path.join(REPO, "examples", "books.csv")


class TestCsvCollections(unittest.TestCase):
    """Index CSV files and search them, running the real scripts."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.data = os.path.join(self.folder, "data")
        os.mkdir(self.data)

    def run_script(self, script, *args, status=0):
        result = subprocess.run(
            [sys.executable, os.path.join(REPO, script), *args],
            env={**os.environ, "PALINDEX_DATA_DIR": self.data, "PYTHONUTF8": "1"},
            capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr if status else result.stdout

    def write_csv(self, content, name="things.csv"):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as handle:
            handle.write(content if isinstance(content, bytes) else content.encode())
        return path

    def keys(self, collection, pattern):
        return self.run_script("find.py", "--in", collection, "--small", pattern).splitlines()

    def test_book_example_every_search_type(self):
        self.run_script("index.py", "--csv", BOOKS, "--key", "title")
        self.assertEqual(self.keys("books", "DUNE"), ["Dune"])
        self.assertEqual(self.keys("books", "dr*"), ["Dracula"])
        self.assertEqual(self.keys("books", "*machine"), ["The Time Machine"])
        self.assertEqual(
            self.keys("books", "*world*"),
            ["Around the World in Eighty Days", "The War of the Worlds"],
        )
        self.assertEqual(self.keys("books", "*herbert*"), ["0 records found."])

    def test_match_is_printed_with_its_other_values(self):
        self.run_script("index.py", "--csv", BOOKS, "--key", "title")
        output = self.run_script("find.py", "--in", "books", "dune")
        self.assertIn("\033[91mDune\033[00m\n  author: Frank Herbert\n  year: 1965\n", output)
        self.assertIn("1 record found.", output)

    def test_any_column_can_be_the_key(self):
        self.run_script("index.py", "--csv", BOOKS, "--key", "Author", "--name", "authors")
        self.assertEqual(self.keys("authors", "*austen"), ["Jane Austen", "Jane Austen"])
        self.assertIn("  title: Emma\n", self.run_script("find.py", "--in", "authors", "*austen"))

    def test_file_index_is_left_alone(self):
        docs = os.path.join(self.folder, "docs")
        os.mkdir(docs)
        self.write_csv("", os.path.join("docs", "dune.md"))
        with open(os.path.join(self.data, "list.idx"), "w") as handle:
            handle.write(docs + "\n")
        self.run_script("index.py")
        self.run_script("index.py", "--csv", BOOKS, "--key", "title")
        output = self.run_script("find.py", "--small", "dune*")
        self.assertEqual(output, os.path.join(docs, "dune.md") + "\n")

    def test_awkward_values_survive(self):
        long_text = "x" * 200_000
        path = self.write_csv(
            '\ufeffname,note\r\n"a, ""b""","one\r\ntwo \\n"\r\n\r\nlong,' + long_text + "\r\n"
        )
        self.run_script("index.py", "--csv", path, "--key", "name")
        output = self.run_script("find.py", "--in", "things", '*"b"*')
        self.assertIn("  note: one\n    two \\n\n", output)
        self.assertIn(long_text, self.run_script("find.py", "--in", "things", "long"))

    def test_rows_without_a_key_are_skipped_and_reported(self):
        path = self.write_csv("name,note\na,1\n ,2\n")
        output = self.run_script("index.py", "--csv", path, "--key", "name")
        self.assertIn("Indexed 1 records", output)
        self.assertIn("Skipped 1 rows", output)

    def test_bad_csv_is_a_clear_error_and_keeps_the_old_index(self):
        path = self.write_csv("name,note\na,1\n")
        self.run_script("index.py", "--csv", path, "--key", "name")
        for content, message in (
            ("name,note\na,1,2\n", "line 2 has 3 values"),
            ("title,note\na,1\n", "No column is called 'name'"),
            ("name,name\na,1\n", "More than one column"),
            ("name,note\n", "no rows"),
            ("", "No column"),
            (b"name,note\ncaf\xe9,1\n", "isn't UTF-8"),
        ):
            with self.subTest(content=content):
                self.write_csv(content)
                error = self.run_script("index.py", "--csv", path, "--key", "name", status=1)
                self.assertIn(message, error)
                self.assertEqual(self.keys("things", "a"), ["a"])

    def test_collection_name_cannot_leave_the_data_folder(self):
        for name in ("../books", "/tmp/books", ".."):
            error = self.run_script("index.py", "--csv", BOOKS, "--key", "title", "--name", name, status=1)
            self.assertIn("can't be used", error)
        self.assertEqual(os.listdir(self.data), [])

    def test_unknown_collection_lists_the_known_ones(self):
        self.run_script("index.py", "--csv", BOOKS, "--key", "title")
        error = self.run_script("find.py", "--in", "boks", "dune", status=1)
        self.assertIn("Collections: books", error)

    def test_info(self):
        self.run_script("index.py", "--csv", BOOKS, "--key", "title")
        output = self.run_script("find.py", "--in", "books", "--info")
        self.assertIn("12 records in books", output)
        self.assertIn("Searched by: title", output)

    def test_read_is_refused(self):
        self.run_script("index.py", "--csv", BOOKS, "--key", "title")
        self.assertIn("--read", self.run_script("find.py", "--in", "books", "--read", "dune", status=1))


if __name__ == "__main__":
    unittest.main()
