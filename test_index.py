"""index.read_all: order kept, failed transactions skipped, errors reach the caller. No network."""
import threading
import time
import unittest

import index


def fake_get(log, fail=None):
    def get(url):
        h = url.split("/transactions/")[1].split("/")[0]
        log.append(h)
        time.sleep(0.02 if h == "t0" else 0)  # the first answer comes last
        if h == fail:
            raise OSError("reset")
        return {"_embedded": {"records": [{"id": h}]}}
    return get


class ReadAll(unittest.TestCase):
    def setUp(self):
        self.real = index.horizon.payments_from_ops
        index.horizon.payments_from_ops = lambda network, tx, ops: [(network, tx, ops[0]["id"])]
        self.addCleanup(setattr, index.horizon, "payments_from_ops", self.real)

    def test_order_and_skipped(self):
        log, seen = [], []
        recs = [{"hash": f"t{i}", "successful": i != 2} for i in range(7)]
        rows, skipped = index.read_all(recs, "net", "http://h", fake_get(log), 0, lambda n, of: seen.append((n, of)))
        want = [f"t{i}" for i in range(7) if i != 2]
        self.assertEqual(rows, [("net", h, h) for h in want])
        self.assertEqual(skipped, 1)
        self.assertEqual(sorted(log), want)
        self.assertEqual(seen, [(n, 6) for n in range(1, 7)])

    def test_reads_in_parallel(self):
        gate = threading.Barrier(index.WORKERS, timeout=5)  # breaks unless WORKERS requests are open at once

        def get(url):
            gate.wait()
            return {"_embedded": {"records": [{"id": "x"}]}}
        rows, _ = index.read_all([{"hash": f"t{i}", "successful": True} for i in range(index.WORKERS)], "net", "b", get, 0)
        self.assertEqual(len(rows), index.WORKERS)

    def test_error_reaches_the_caller(self):
        with self.assertRaises(OSError):
            index.read_all([{"hash": "t0", "successful": True}, {"hash": "t1", "successful": True}],
                           "net", "b", fake_get([], "t1"), 0)

    def test_empty(self):
        self.assertEqual(index.read_all([], "net", "b", None, 0), ([], 0))


if __name__ == "__main__":
    unittest.main()
