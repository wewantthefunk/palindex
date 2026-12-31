import os
import time

from flask import Flask, jsonify, request

from engine import IndexFileError
from find import collection_names
from service.broker import search_broker
from service.cache import index_cache
from service.csv_collections import list_collections, search_collection

def create_app():
    app = Flask(__name__)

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
        stats = index_cache.refresh()
        return jsonify({
            "status": "refreshed",
            **stats,
        })

    @app.get("/collections")
    def collections():
        return jsonify({"collections": list_collections()})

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
                return jsonify({"error": f"There is no collection called {collection!r}"}), 404
            try:
                return jsonify(search_collection(collection, patterns, limit, verbose))
            except ValueError as exc:  # a key that doesn't exist
                return jsonify({"error": str(exc)}), 400
            except IndexFileError as exc:
                return jsonify({"error": str(exc)}), 503

        if len(patterns) > 1:
            return jsonify({"error": "File searches take one pattern at a time"}), 400

        if not index_cache.is_loaded:
            return jsonify({"error": "Index not loaded"}), 503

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
    index_cache.load()
    search_broker.start()
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8080")),
    )
