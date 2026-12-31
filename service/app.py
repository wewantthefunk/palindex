import os
import time

from flask import Flask, jsonify, request

from service.broker import search_broker
from service.cache import index_cache

def create_app():
    app = Flask(__name__)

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

    @app.get("/search")
    @app.post("/search")
    def search():
        if not index_cache.is_loaded:
            return jsonify({"error": "Index not loaded"}), 503

        if not search_broker.started:
            return jsonify({"error": "Search workers not started"}), 503

        if request.method == "POST":
            payload = request.get_json(silent=True) or {}
            pattern = payload.get("pattern")
            verbose = bool(payload.get("verbose", False))
        else:
            pattern = request.args.get("pattern") or request.args.get("q")
            verbose = request.args.get("verbose", "").lower() in ("1", "true", "yes")

        if not pattern:
            return jsonify({
                "error": "Missing search pattern",
                "usage": "GET /search?pattern=*2d2.png or POST /search {\"pattern\": \"*2d2.png\"}",
            }), 400

        started_at = time.perf_counter()
        response, error = search_broker.submit(pattern, verbose=verbose)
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
