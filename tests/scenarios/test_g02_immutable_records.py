from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from .harness import ScenarioCase, expect_ok, expect_refusal, new_id


class Contract(ScenarioCase):
    def test_four_writers_one_id(self):
        uid = new_id()
        start = Barrier(4, timeout=30)

        def attempt(_):
            start.wait()
            return expect_ok(self.send(self.a, uid=uid))

        before = len(self.snapshot()[0])
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt, range(4)))
        self.assertCountEqual([r["duplicate"] for r in results], [False, True, True, True])
        for result in results:
            self.assertEqual(result["record"], results[0]["record"])
        self.assertEqual(len(self.snapshot()[0]), before + 1)
        self.assertEqual(self.query("SELECT id FROM records"), [(uid,)])

    def test_conflicting_writers_leave_one_winner(self):
        uid = new_id()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda body: self.send(self.a, uid=uid, body=body), ["one", "two"])
            )
        self.assertCountEqual([r.status for r in results], [0, 2])
        for body, result in zip(["one", "two"], results, strict=True):
            if result.status == 0:
                self.assertEqual(self.read(self.b, uid)["record"]["body"], body)
            else:
                expect_refusal(result, "id_conflict")
        self.assertEqual(self.query("SELECT id FROM records"), [(uid,)])
