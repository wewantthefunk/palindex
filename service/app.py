import csv
import os
import shutil
import tempfile
import time
from concurrent.futures.process import BrokenProcessPool

from flask import Flask, jsonify, request

from engine import IndexFileError
from find import collection_names
from service.broker import search_broker
from service.cache import index_cache
from service.csv_collections import (
    NameTaken,
    add_collection,
    delete_collection,
    export_csv,
    list_collections,
    preview_csv,
    search_collection,
)
from service.guard import check_request

def create_app():
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MAX_UPLOAD_MB", "100")) * 1024 * 1024
    app.before_request(check_request)

    @app.errorhandler(413)
    def too_large(_):
        megabytes = app.config["MAX_CONTENT_LENGTH"] // 1024 // 1024
        return jsonify({"error": f"The file is larger than {megabytes} MB."}), 413

    @app.get("/")
    def page():
        response = app.send_static_file("index.html")
        # Filenames and CSV values are shown on the page. Never run them as code.
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src data:; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.get("/health")
    def health():
        return jsonify({
            "status": "ok",
            "index_loaded": index_cache.is_loaded,
            "search_workers": search_broker.worker_count,
            "workers_started": search_broker.started,
        })

    @app.get("/cache")
    def cache_info():
        return jsonify({
            **index_cache.stats(),
            "broker": search_broker.stats(),
        })

    @app.post("/cache/refresh")
    def cache_refresh():
        try:
            stats = index_cache.refresh()
        except IndexFileError as exc:
            return jsonify({"error": str(exc)}), 503
        return jsonify({
            "status": "refreshed",
            **stats,
        })

    @app.get("/collections")
    def collections():
        return jsonify({
            "collections": list_collections(),
            # None if there is no file index.
            "files": len(index_cache.forward_index) if index_cache.is_loaded else None,
            "max_upload_bytes": app.config["MAX_CONTENT_LENGTH"],
        })

    def no_such_collection(name):
        return jsonify({"error": f"There is no collection called {name!r}"}), 404

    @app.post("/preview")
    def preview():
        """Show the start of a CSV file, sent as the request body."""
        partial = request.args.get("partial", "").lower() in ("1", "true", "yes")
        try:
            return jsonify(preview_csv(request.get_data(), partial))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.put("/collections/<name>")
    def collection_put(name):
        """Index a CSV file, sent as the request body."""
        keys = [key for key in request.args.getlist("key") if key.strip()]
        if not keys:
            return jsonify({"error": "Choose at least one key column"}), 400
        replace = request.args.get("replace", "").lower() in ("1", "true", "yes")
        try:
            with tempfile.NamedTemporaryFile(suffix=".csv") as upload:
                shutil.copyfileobj(request.stream, upload)
                upload.flush()
                skipped = add_collection(name, upload.name, keys, replace)
        except NameTaken as exc:
            return jsonify({"error": str(exc)}), 409
        except (ValueError, csv.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        except BrokenProcessPool:
            return jsonify({"error": "Indexing stopped unexpectedly. The file may need too much memory."}), 500
        except OSError as exc:
            return jsonify({"error": f"Could not save the collection: {exc.strerror}"}), 500
        added = next(item for item in list_collections() if item["name"] == name)
        return jsonify({**added, "skipped": skipped}), 201

    @app.delete("/collections/<name>")
    def collection_delete(name):
        if name not in collection_names():
            return no_such_collection(name)
        try:
            delete_collection(name)
        except OSError as exc:
            return jsonify({"error": f"Could not delete the collection: {exc.strerror}"}), 500
        return jsonify({"deleted": name})

    @app.get("/collections/<name>/csv")
    def collection_csv(name):
        if name not in collection_names():
            return no_such_collection(name)
        lines = export_csv(name)
        try:
            first = next(lines)  # so a broken index is an error, not half a file
        except IndexFileError as exc:
            return jsonify({"error": str(exc)}), 503

        def content():
            yield first.encode("utf-8", "surrogateescape")
            for line in lines:
                yield line.encode("utf-8", "surrogateescape")

        response = app.response_class(content(), mimetype="text/csv")
        response.headers.set("Content-Disposition", "attachment", filename=f"{name}.csv")
        return response

    @app.get("/search")
    @app.post("/search")
    def search():
        if request.method == "POST":
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "Send a JSON object"}), 400
            patterns = payload.get("pattern") or []
            if isinstance(patterns, str):
                patterns = [patterns]
            collection = payload.get("in")
            limit = payload.get("limit")
            verbose = bool(payload.get("verbose", False))
        else:
            patterns = request.args.getlist("pattern") or request.args.getlist("q")
            collection = request.args.get("in")
            limit = request.args.get("limit")
            verbose = request.args.get("verbose", "").lower() in ("1", "true", "yes")

        if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
            return jsonify({"error": "pattern must be text, or a list of texts"}), 400
        if not any(patterns):
            return jsonify({
                "error": "Missing search pattern",
                "usage": "GET /search?pattern=*2d2.png or POST /search {\"pattern\": \"*2d2.png\"}",
            }), 400
        if limit is not None:
            if not str(limit).isdecimal():
                return jsonify({"error": "limit must be a whole number"}), 400
            limit = int(limit)

        if collection is not None:
            if collection not in collection_names():
                return no_such_collection(collection)
            try:
                return jsonify(search_collection(collection, patterns, limit, verbose))
            except ValueError as exc:  # a key that doesn't exist
                return jsonify({"error": str(exc)}), 400
            except IndexFileError as exc:
                return jsonify({"error": str(exc)}), 503

        if len(patterns) > 1:
            return jsonify({"error": "File searches take one pattern at a time"}), 400

        if not index_cache.is_loaded:
            return jsonify({"error": "No files are indexed yet. Run: make index"}), 503

        if not search_broker.started:
            return jsonify({"error": "Search workers not started"}), 503

        started_at = time.perf_counter()
        response, error = search_broker.submit(patterns[0], verbose=verbose, limit=limit)
        wait_seconds = time.perf_counter() - started_at

        if error:
            status = 504 if "timed out" in error.lower() else 500
            return jsonify({"error": error}), status

        response["queue_wait_seconds"] = round(wait_seconds, 6)
        return jsonify(response)

    return app

app = create_app()

if __name__ == "__main__":
    index_cache.load_if_present()
    search_broker.start()
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8080")),
    )
