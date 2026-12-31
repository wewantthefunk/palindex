import os
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from engine import execute_search
from find import file_to_dict
from service.cache import index_cache


@dataclass
class SearchRequest:
    request_id: str
    pattern: str
    verbose: bool
    limit: int | None = None
    event: threading.Event = field(default_factory=threading.Event)


def build_search_response(pattern, verbose, search_result, elapsed, limit=None):
    stats = search_result["stats"]
    found = search_result["results"]
    results = [file_to_dict(file_data) for file_data in found[:limit]]

    response = {
        "pattern": search_result["pattern"],
        "match_term": search_result["match_term"],
        "count": len(found),
        "results": results,
    }

    if verbose:
        response["stats"] = {
            "files_searched": search_result["files_searched"],
            "comparisons": stats.comparisons,
            "linear_scan": stats.linear_scan,
            "elapsed_seconds": round(elapsed, 6),
        }

    return response


class SearchBroker:
    def __init__(self, cache, worker_count=None, search_timeout=None):
        self.cache = cache
        self.worker_count = worker_count or int(os.environ.get("SEARCH_WORKERS", "4"))
        self.search_timeout = search_timeout or float(
            os.environ.get("SEARCH_TIMEOUT", "120")
        )
        self.input_queue = deque()
        self.output_queue = deque()
        self.queue_lock = threading.Lock()
        self.queue_not_empty = threading.Condition(self.queue_lock)
        self.output_lock = threading.Lock()
        self.output_not_empty = threading.Condition(self.output_lock)
        self.pending = {}
        self.workers = []
        self.started = False
        self._start_lock = threading.Lock()

    def start(self):
        with self._start_lock:
            if self.started:
                return

            for worker_id in range(self.worker_count):
                worker = threading.Thread(
                    target=self._worker_loop,
                    args=(worker_id,),
                    name=f"search-worker-{worker_id}",
                    daemon=True,
                )
                worker.start()
                self.workers.append(worker)

            self.started = True

    def submit(self, pattern, verbose=False, limit=None):
        request_id = str(uuid.uuid4())
        request = SearchRequest(
            request_id=request_id,
            pattern=pattern,
            verbose=verbose,
            limit=limit,
        )

        with self.queue_lock:
            self.pending[request_id] = request
            self.input_queue.append(request)
            self.queue_not_empty.notify()

        if not request.event.wait(timeout=self.search_timeout):
            with self.queue_lock:
                self.pending.pop(request_id, None)
            return None, "Search timed out waiting for a worker"

        return self._collect_response(request_id)

    def _collect_response(self, request_id):
        deadline = time.time() + self.search_timeout
        with self.output_lock:
            while True:
                for index, item in enumerate(self.output_queue):
                    if item["request_id"] == request_id:
                        self.output_queue.remove(item)
                        if item.get("error"):
                            return None, item["error"]
                        return item["response"], None

                remaining = deadline - time.time()
                if remaining <= 0:
                    return None, "Search timed out waiting for results"

                self.output_not_empty.wait(timeout=remaining)

    def _worker_loop(self, worker_id):
        while True:
            with self.queue_lock:
                while not self.input_queue:
                    self.queue_not_empty.wait()
                request = self.input_queue.popleft()

            response, error = self._process_request(request)

            with self.queue_lock:
                still_pending = request.request_id in self.pending
                if still_pending:
                    self.pending.pop(request.request_id, None)

            if still_pending:
                output_item = {
                    "request_id": request.request_id,
                    "response": response,
                    "error": error,
                }
                with self.output_lock:
                    self.output_queue.append(output_item)
                    self.output_not_empty.notify_all()
                request.event.set()

    def _process_request(self, request):
        if not self.cache.is_loaded:
            return None, "Index not loaded"

        started_at = time.perf_counter()
        try:
            with self.cache.read_lock():
                search_result = execute_search(
                    request.pattern,
                    self.cache.forward_index,
                    self.cache.reverse_index,
                    self.cache.contains_index,
                )
        except Exception as exc:
            return None, str(exc)

        elapsed = time.perf_counter() - started_at
        response = build_search_response(
            request.pattern,
            request.verbose,
            search_result,
            elapsed,
            request.limit,
        )
        response["request_id"] = request.request_id
        return response, None

    def stats(self):
        with self.queue_lock:
            pending_requests = len(self.pending)
            queued_requests = len(self.input_queue)

        with self.output_lock:
            queued_responses = len(self.output_queue)

        return {
            "started": self.started,
            "worker_count": self.worker_count,
            "search_timeout": self.search_timeout,
            "pending_requests": pending_requests,
            "queued_requests": queued_requests,
            "queued_responses": queued_responses,
        }


search_broker = SearchBroker(index_cache)
