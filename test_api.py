import importlib.util
import os
import tempfile
import unittest
from unittest.mock import patch

from engine import write_indexes
from find import collection_paths
from index import COLUMNS, index_csv

REPO = os.path.dirname(os.path.abspath(__file__))
BOOKS = os.path.join(REPO, "examples", "books.csv")


@unittest.skipUnless(importlib.util.find_spec("flask"), "needs Flask")
class TestApi(unittest.TestCase):
    def setUp(self):
        from service import app

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = temp.name
        for target, name, value in (
            ("find", "DATA_DIR", self.data),
            ("builtins", "print", lambda *args, **kwargs: None),  # index_csv reports its result
        ):
            patcher = patch(f"{target}.{name}", value)
            patcher.start()
            self.addCleanup(patcher.stop)

        paths = [os.path.join(self.data, name) for name in ("files", "reversed", "contains")]
        write_indexes(COLUMNS, [("a.md", "/docs"), ("b.md", "/docs"), ("c.txt", "/docs")], *paths)
        cache = app.index_cache
        cache.forward_path, cache.reverse_path, cache.contains_path = paths
        cache.load()
        app.search_broker.start()
        index_csv(BOOKS, "title,author", "books")
        self.client = app.create_app().test_client()

    def get(self, url, status=200, **params):
        response = self.client.get(url, query_string=params)
        self.assertEqual(response.status_code, status, response.text)
        return response.json

    def post(self, body, status=200):
        response = self.client.post("/search", json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json

    def titles(self, **params):
        return [r["title"] for r in self.get("/search", **{"in": "books"}, **params)["results"]]

    def test_page_and_its_files_are_served(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("script-src 'self'", page.headers["Content-Security-Policy"])
        for path in ("/static/style.css", "/static/search.js"):
            self.assertIn(path, page.text)
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            response.close()
        page.close()

    def test_file_search_is_unchanged(self):
        found = self.get("/search", pattern="*.md", verbose="true")
        self.assertEqual(
            set(found),
            {"request_id", "pattern", "match_term", "count", "queue_wait_seconds", "results", "stats"},
        )
        self.assertEqual(found["count"], 2)
        self.assertEqual(
            found["results"][0], {"filename": "a.md", "folder": "/docs", "path": "/docs/a.md"}
        )
        self.assertEqual(self.post({"pattern": "c.txt"})["count"], 1)
        self.assertEqual(self.get("/search", q="c.txt")["count"], 1)

    def test_search_a_collection(self):
        found = self.get("/search", **{"in": "books", "pattern": "dune"})
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["keys"], ["title", "author"])
        self.assertEqual(found["results"][0]["author"], "Frank Herbert")
        self.assertEqual(self.titles(pattern="*wells"), ["The Time Machine", "The War of the Worlds"])

    def test_several_patterns_must_all_match(self):
        both = ["title=*world*", "author=*wells*"]
        self.assertEqual(self.titles(pattern=both), ["The War of the Worlds"])
        self.assertEqual(self.post({"in": "books", "pattern": both})["count"], 1)

    def test_limit_keeps_the_full_count(self):
        for params in ({"pattern": "*.md"}, {"in": "books", "pattern": "*"}):
            for limit in (0, 1):
                found = self.get("/search", **params, limit=limit)
                self.assertEqual(len(found["results"]), limit)
                self.assertEqual(found["count"], 12 if "in" in params else 2)

    def test_list_collections(self):
        self.assertEqual(self.get("/collections")["collections"], [{
            "name": "books", "records": 12, "keys": ["title", "author"],
            "columns": ["title", "author", "year", "description"],
        }])

    def test_new_collection_needs_no_refresh(self):
        self.get("/search", 404, **{"in": "authors", "pattern": "jane*"})
        index_csv(BOOKS, "author", "authors")
        self.assertEqual(self.get("/search", **{"in": "authors", "pattern": "jane*"})["count"], 2)

    def test_empty_and_repeated_column_names_keep_every_value(self):
        path = os.path.join(self.data, "odd.csv")
        with open(path, "w") as handle:
            handle.write("id,note,note,,\nx,1,2,3,4\n")
        index_csv(path, "id")
        record = self.get("/search", **{"in": "odd", "pattern": "x"})["results"][0]
        self.assertEqual(sorted(record.values()), ["1", "2", "3", "4", "x"])

    def test_broken_collection_is_reported_and_the_rest_still_work(self):
        with open(collection_paths("books")[0], "w") as handle:
            handle.write("not an index\n")
        self.assertIn("error", self.get("/collections")["collections"][0])
        self.get("/search", 503, **{"in": "books", "pattern": "x"})
        self.assertEqual(self.get("/search", pattern="a.md")["count"], 1)

    def test_bad_requests_are_clear_errors(self):
        self.assertIn("Missing", self.get("/search", 400)["error"])
        self.assertIn("Missing", self.get("/search", 400, pattern="")["error"])
        self.assertIn("Keys: title", self.get("/search", 400, **{"in": "books", "pattern": "year=1"})["error"])
        self.assertIn("limit", self.get("/search", 400, pattern="a", limit="-1")["error"])
        self.assertIn("one pattern", self.get("/search", 400, pattern=["a", "b"])["error"])
        for name in ("../data", "", "."):
            self.get("/search", 404, **{"in": name, "pattern": "a"})
        for body in ([], {"pattern": 5}, {"pattern": ["a", 5]}, {"pattern": "a", "limit": 1.5}):
            self.post(body, 400)
        self.post({"in": ["books"], "pattern": "a"}, 404)


if __name__ == "__main__":
    unittest.main()
