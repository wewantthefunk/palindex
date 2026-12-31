import threading
import time
import unittest
from unittest.mock import patch

from find import FileData
from service.broker import SearchBroker
from service.cache import IndexCache
from service.rwlock import ReadWriteLock


class TestReadWriteLock(unittest.TestCase):
    def test_blocks_write_until_reads_finish(self):
        lock = ReadWriteLock()
        state = {"reads": 0, "write_started": False, "write_done": False}

        def reader():
            with lock.read_lock():
                state["reads"] += 1
                time.sleep(0.05)
                state["reads"] -= 1

        def writer():
            with lock.write_lock():
                state["write_started"] = True
                self.assertEqual(state["reads"], 0)
                state["write_done"] = True

        reader_thread = threading.Thread(target=reader)
        writer_thread = threading.Thread(target=writer)
        reader_thread.start()
        time.sleep(0.01)
        writer_thread.start()
        reader_thread.join()
        writer_thread.join()
        self.assertTrue(state["write_done"])


class TestSearchBroker(unittest.TestCase):
    def setUp(self):
        self.cache = IndexCache()
        self.cache.forward_index = [
            FileData("alpha.txt", "alpha.txt", "/tmp/a"),
            FileData("beta.txt", "Beta.txt", "/tmp/b"),
        ]
        self.cache.reverse_index = [
            FileData("atla.txt", "alpha.txt", "/tmp/a"),
            FileData("atib.txt", "Beta.txt", "/tmp/b"),
        ]
        self.cache.loaded_at = time.time()
        self.broker = SearchBroker(self.cache, worker_count=2, search_timeout=5)

    def test_fifo_processing(self):
        self.broker.start()
        first = self.broker.submit("alpha.txt")
        second = self.broker.submit("beta.txt")

        self.assertIsNone(first[1])
        self.assertIsNone(second[1])
        self.assertEqual(first[0]["count"], 1)
        self.assertEqual(second[0]["count"], 1)
        self.assertNotEqual(first[0]["request_id"], second[0]["request_id"])

    def test_refresh_blocks_workers_until_swap_completes(self):
        self.broker.start()
        refresh_started = threading.Event()
        search_finished = threading.Event()

        def slow_load():
            refresh_started.set()
            time.sleep(0.1)

        def run_search():
            response, error = self.broker.submit("alpha.txt")
            self.assertIsNone(error)
            self.assertEqual(response["count"], 1)
            search_finished.set()

        with patch.object(self.cache, "_load_unlocked", side_effect=slow_load):
            refresh_thread = threading.Thread(target=self.cache.refresh)
            search_thread = threading.Thread(target=run_search)
            refresh_thread.start()
            refresh_started.wait(timeout=1)
            search_thread.start()
            refresh_thread.join()
            search_thread.join()

        self.assertTrue(search_finished.is_set())


if __name__ == "__main__":
    unittest.main()
