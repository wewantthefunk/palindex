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

        # Uploads are indexed in another process, which finds the folder here.
        environment = patch.dict("os.environ", {"PALINDEX_DATA_DIR": self.data})
        environment.start()
        self.addCleanup(environment.stop)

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
        for path in ("/static/style.css", "/static/search.js", "/static/collections.js"):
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

    def test_collections_work_without_a_file_index(self):
        from service import app

        empty = app.index_cache.__class__()
        empty.forward_path = os.path.join(self.data, "missing")
        empty.load_if_present()
        with patch("service.app.index_cache", empty):
            self.assertIsNone(self.get("/collections")["files"])
            self.assertEqual(self.titles(pattern="dune"), ["Dune"])
            self.assertIn("make index", self.get("/search", 503, pattern="a.md")["error"])
            response = self.client.post("/cache/refresh")
            self.assertEqual(response.status_code, 503)
            self.assertIn("No index found", response.json["error"])
            self.assertFalse(self.get("/health")["index_loaded"])

    def test_file_index_with_no_files_is_not_an_error(self):
        from service import app

        cache = app.index_cache
        write_indexes(COLUMNS, [], cache.forward_path, cache.reverse_path, cache.contains_path)
        self.assertEqual(self.client.post("/cache/refresh").status_code, 200)
        self.assertEqual(self.get("/search", pattern="*.md")["count"], 0)
        self.assertEqual(self.get("/collections")["files"], 0)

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
        listed = self.get("/collections")
        self.assertEqual(listed["files"], 3)
        self.assertEqual(listed["max_upload_bytes"], 100 * 1024 * 1024)
        self.assertEqual(listed["collections"], [{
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

    def put(self, name, content, status=201, headers=None, **params):
        response = self.client.put(
            f"/collections/{name}", data=content, query_string=params, headers=headers
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json

    def test_upload_search_download_and_delete(self):
        content = b'\xef\xbb\xbfid,"Last, First",note\r\n1,"Wells, H. G.","two\r\nlines"\r\n2,,x\r\n'
        added = self.put("people", content, key=["Last, First", "id"])
        self.assertEqual(added["skipped"], 1)
        self.assertEqual((added["records"], added["keys"]), (1, ["Last, First", "id"]))
        found = self.get("/search", **{"in": "people", "pattern": ["*wells*", "id=1"]})
        self.assertEqual(found["results"], [{"Last, First": "Wells, H. G.", "id": "1", "note": "two\r\nlines"}])

        response = self.client.get("/collections/people/csv")
        self.assertEqual(response.data, b'"Last, First",id,note\r\n"Wells, H. G.",1,"two\r\nlines"\r\n')
        self.assertIn("people.csv", response.headers["Content-Disposition"])

        self.assertEqual(self.client.delete("/collections/people").status_code, 200)
        self.assertEqual(self.client.delete("/collections/people").status_code, 404)
        self.assertFalse(os.path.exists(os.path.join(self.data, "people")))
        self.assertEqual([c["name"] for c in self.get("/collections")["collections"]], ["books"])

    def test_replacing_has_to_be_asked_for(self):
        self.assertIn("already", self.put("books", b"id\n1\n", 409, key="id")["error"])
        self.assertEqual(self.titles(pattern="dune"), ["Dune"])
        self.assertEqual(self.put("books", b"id\n1\n", key="id", replace="1")["records"], 1)

    def test_bad_uploads_change_nothing(self):
        for content, key, message in (
            (b"id\n1\n", "", "at least one key"),
            (b"id\n1\n", "name", "No column is called"),
            (b"id\n1,2\n", "id", "2 values"),
            (b"id\ncaf\xe9\n", "id", "UTF-8"),
            (b"", "id", "No column"),
        ):
            with self.subTest(content=content, key=key):
                error = self.put("books", content, 400, key=key, replace="1")["error"]
                self.assertIn(message, error)
        self.assertEqual(self.titles(pattern="dune"), ["Dune"])
        self.assertIn("can't be used", self.put("..", b"id\n1\n", 400, key="id")["error"])
        self.assertIn("palindex itself", self.put("contains", b"id\n1\n", 409, key="id")["error"])

    def test_upload_size_limit(self):
        self.client.application.config["MAX_CONTENT_LENGTH"] = 10
        self.assertIn("larger", self.put("big", b"id\n" + b"1\n" * 10, 413, key="id")["error"])

    def test_delete_keeps_files_palindex_did_not_make(self):
        extra = os.path.join(self.data, "books", "notes.md")
        with open(extra, "w"):
            pass
        self.client.delete("/collections/books")
        self.assertEqual(os.listdir(os.path.join(self.data, "books")), ["notes.md"])

    def test_preview(self):
        def preview(content, status=200, **params):
            response = self.client.post("/preview", data=content, query_string=params)
            self.assertEqual(response.status_code, status, response.text)
            return response.json

        found = preview(b"a, b\n" + b"1,2\n" * 9)
        self.assertEqual(found, {"columns": ["a", "b"], "rows": [["1", "2"]] * 5})
        # Cut in the middle of a quoted value and of the character \u00e9.
        self.assertEqual(preview(b'a\nx\n"caf\xc3', partial="1")["rows"], [["x"]])
        self.assertIn("UTF-8", preview(b"a\ncaf\xe9 x\n", 400, partial="1")["error"])
        self.assertIn("empty", preview(b"", 400)["error"])

    def test_other_websites_are_kept_out(self):
        for origin in ("https://evil.example", "http://localhost:9999", "null"):
            headers = {"Origin": origin}
            self.put("x", b"id\n1\n", 403, headers=headers, key="id")
            self.assertEqual(self.client.delete("/collections/books", headers=headers).status_code, 403)
            self.assertEqual(self.client.post("/cache/refresh", headers=headers).status_code, 403)
        # A site whose own name points at this computer is its own origin.
        renamed = {"Host": "evil.example", "Origin": "http://evil.example"}
        self.put("x", b"id\n1\n", 403, headers=renamed, key="id")
        self.assertEqual(self.client.get("/collections", headers=renamed).status_code, 403)

        for host in ("localhost:8080", "127.0.0.1:8080", "[::1]:8080"):
            headers = {"Host": host, "Origin": f"http://{host}"}
            self.put("ours", b"id\n1\n", headers=headers, key="id", replace="1")
        self.assertEqual(self.client.post("/cache/refresh").status_code, 200)  # no browser


if __name__ == "__main__":
    unittest.main()
