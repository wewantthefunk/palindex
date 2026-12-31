import os
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine import IndexFileError, search_keys, write_indexes

REPO = os.path.dirname(os.path.abspath(__file__))
BOOKS = os.path.join(REPO, "examples", "books.csv")


class CsvTestCase(unittest.TestCase):
    """Runs the real scripts with a temporary data folder."""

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


class TestCsvCollections(CsvTestCase):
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


class TestSeveralKeys(CsvTestCase):
    def index_books(self, key="title,author"):
        self.run_script("index.py", "--csv", BOOKS, "--key", key)

    def search(self, *patterns):
        return self.run_script("find.py", "--in", "books", "--small", *patterns).splitlines()

    def test_plain_pattern_matches_either_key(self):
        self.index_books()
        self.assertEqual(self.search("*wells"), ["The Time Machine", "The War of the Worlds"])
        self.assertEqual(self.search("dune"), ["Dune"])
        self.assertEqual(self.search("jane*"), ["Emma", "Jane Eyre", "Pride and Prejudice"])

    def test_every_condition_must_match(self):
        self.index_books()
        self.assertEqual(self.search("title=*world*", "Author=*wells*"), ["The War of the Worlds"])
        self.assertEqual(self.search("*wells*", "*machine*"), ["The Time Machine"])
        self.assertEqual(self.search("author=jane*"), ["Emma", "Pride and Prejudice"])
        self.assertEqual(self.search("title=*world*", "author=*austen*"), ["0 records found."])

    def test_only_matching_keys_are_highlighted(self):
        self.index_books()
        output = self.run_script("find.py", "--in", "books", "jane*")
        self.assertIn("Emma\n  author: \033[91mJane\033[00m Austen\n", output)
        self.assertIn("\033[91mJane\033[00m Eyre\n  author: Charlotte Brontë\n", output)

    def test_unknown_key_is_a_clear_error(self):
        self.index_books()
        error = self.run_script("find.py", "--in", "books", "year=1965", status=1)
        self.assertIn("Keys: title, author", error)

    def test_text_with_an_equals_sign_can_be_found(self):
        path = self.write_csv("name,note\nE=mc2,x\n")
        self.run_script("index.py", "--csv", path, "--key", "name,note")
        self.assertEqual(self.keys("things", "name=e=mc2"), ["E=mc2"])
        self.assertEqual(self.keys("things", "*=mc*"), ["E=mc2"])

    def test_empty_second_key_and_awkward_column_names(self):
        path = self.write_csv('"Last, First",Search\nb,\na,\n')
        self.run_script("index.py", "--csv", path, "--key", "last, first")
        self.assertEqual(self.keys("things", "a"), ["a"])
        self.run_script("index.py", "--csv", path, "--key", '"Last, First",Search')
        self.assertEqual(self.keys("things", "*b*"), ["b"])
        self.assertEqual(self.keys("things", "search=*b"), ["0 records found."])

    def test_fewer_keys_removes_the_old_files(self):
        self.index_books("title,author,year")
        self.assertEqual(self.search("year=1965"), ["Dune"])
        self.index_books("title")
        self.assertEqual(
            sorted(os.listdir(os.path.join(self.data, "books"))),
            ["contains.idx", "rev_sorted_files.csv", "sorted_files.csv"],
        )
        self.assertEqual(self.search("*herbert"), ["0 records found."])

    def test_repeated_key_is_refused(self):
        error = self.run_script("index.py", "--csv", BOOKS, "--key", "title,Title", status=1)
        self.assertIn("listed twice", error)


class TestSearchKeys(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name

    def key_paths(self, number):
        return [os.path.join(self.folder, f"{number}.{kind}") for kind in ("fwd", "rev", "sub")]

    def write(self, rows):
        write_indexes(
            ("Search", "b", "c", "id"), rows, *self.key_paths(0),
            extra_paths=[self.key_paths(1), self.key_paths(2)],
        )

    def test_matches_brute_force_search(self):
        rng = random.Random(7)

        def word():
            return "".join(rng.choices('aAbé",\\\n', k=rng.randrange(1, 6)))

        rows = [(word(), word() if rng.random() < 0.9 else "", word(), str(i)) for i in range(400)]
        self.write(rows)
        shapes = {
            "{}": str.__eq__, "{}*": str.startswith, "*{}": str.endswith, "*{}*": str.__contains__,
        }
        for _ in range(400):
            texts, checks = [], []
            for _ in range(rng.randrange(1, 4)):
                term = word()[:2].lower()
                shape = rng.choice(list(shapes))
                key = rng.choice([None, 0, 1, 2])
                texts.append(("" if key is None else ("Search", "b", "c")[key] + "=") + shape.format(term))
                checks.append((key, shapes[shape], term))
            expected = {
                row[3] for row in rows
                if all(
                    any(row[k] and test(row[k].lower(), term) for k in (range(3) if key is None else [key]))
                    for key, test, term in checks
                )
            }
            found = [record[4] for record in search_keys(texts, self.key_paths)["results"]]
            self.assertEqual(len(found), len(set(found)))
            self.assertEqual(set(found), expected, texts)

    def test_key_files_from_another_build_are_refused(self):
        self.write([("a", "b", "c", "1")])
        for path in self.key_paths(1):
            os.rename(path, path + ".old")
        self.write([("z", "b", "c", "1"), ("a", "b", "c", "2")])
        for path in self.key_paths(1):
            os.replace(path + ".old", path)
        with patch("engine.time.sleep"), self.assertRaisesRegex(IndexFileError, "different builds"):
            search_keys(["b=b"], self.key_paths)


if __name__ == "__main__":
    unittest.main()
