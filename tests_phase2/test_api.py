"""二期验收测试，SQLite 实际读写和 FastAPI HTTP 请求均参与。"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

from fastapi.testclient import TestClient

from qinghe_phase2.api import make_app
from qinghe_phase2.domain import PHASE1


GOLDEN = json.loads(Path(__file__).with_name("golden.json").read_text(encoding="utf-8"))


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "forecast.db"
        self.client = TestClient(make_app(self.db))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def send(self, method, path, payload=None, status=200):
        kwargs = {"json": payload} if payload is not None else {}
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def demo(self):
        return {row["event_id"]: row for row in self.send("POST", "/imports/demo")}

    def start(self, batch, scheme_id=None, status=201):
        return self.send("POST", "/forecasts", {"import_id": batch["id"], "scheme_id": scheme_id}, status)

    def test_workbench_and_assets_are_served(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("起报工作台", page.text)
        self.assertIn("历史与回放", page.text)
        for path in ["/workbench/app.js", "/workbench/style.css", "/docs"]:
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_four_golden_events_and_publication(self):
        batches = self.demo()
        self.assertEqual(len(batches), 4)
        self.assertEqual([x["id"] for x in self.demo().values()], [x["id"] for x in batches.values()])
        for name, reference in GOLDEN.items():
            self.assertTrue(batches[name]["ready"])
            run = self.start(batches[name])
            self.assertEqual(len(run["output"]["series"]), reference["steps"])
            metrics = run["output"]["metrics"]
            self.assertAlmostEqual(metrics["DC"], reference["DC"], delta=0.000005)
            self.assertAlmostEqual(metrics["RMSE_m3s"], reference["RMSE_m3s"], delta=0.005)
            self.assertLessEqual(run["output"]["max_water_balance_residual_mm"], 1e-8)
        identity = run["id"]
        self.assertEqual(len(self.send("GET", "/forecasts?event_id=event4")), 1)
        self.assertEqual(self.send("GET", f"/forecasts/{identity}")["snapshot"], run["snapshot"])
        with_overlay = self.client.get(f"/forecasts/{identity}/chart.svg")
        without = self.client.get(f"/forecasts/{identity}/chart.svg?overlay=false")
        self.assertEqual(with_overlay.status_code, 200)
        self.assertIn("image/svg+xml", with_overlay.headers["content-type"])
        self.assertIn("实测流量", with_overlay.text)
        self.assertNotIn("实测流量", without.text)
        published = self.send("POST", f"/forecasts/{identity}/publish")
        self.assertTrue(published["published_at"])
        self.assertEqual(self.send("POST", f"/forecasts/{identity}/publish"), published)
        audit = self.send("GET", f"/audit?entity=run&entity_id={identity}")
        self.assertEqual([row["action"] for row in audit], ["publish", "manual"])

    def test_bad_batches_saved_but_cannot_start(self):
        samples = {"缺测": "missing", "负值": "negative", "乱序": "out_of_order"}
        for sample, flag in samples.items():
            with self.subTest(sample=sample):
                csv = (PHASE1 / "tests" / "data" / f"event1_{sample}.csv").read_text(encoding="utf-8-sig")
                batch = self.send("POST", "/imports", {"event_id": "event1", "csv_text": csv}, 201)
                self.assertFalse(batch["ready"])
                self.assertIn(flag, {item["code"] for item in batch["quality"]["flags"]})
                self.assertEqual(self.send("GET", f"/imports/{batch['id']}")["raw_csv"], csv)
                self.start(batch, status=409)

    def test_version_archive_and_replay_across_restarts(self):
        batch = self.demo()["event4"]
        original = self.start(batch)
        old_scheme = original["scheme_id"]
        new = self.send("POST", f"/schemes/{old_scheme}/versions",
                        {"parameters": {**original["snapshot"]["parameters"], "K": 1.0}}, 201)
        self.assertEqual(new["version"], 2)
        self.send("DELETE", f"/schemes/{old_scheme}", status=409)
        self.send("POST", f"/schemes/{new['id']}/activate")
        self.send("DELETE", f"/schemes/{old_scheme}")
        self.assertEqual(self.start(batch)["scheme_id"], new["id"])
        self.start(batch, old_scheme, status=409)
        with TestClient(make_app(self.db, enable_scheduler=False)) as after:
            replay = after.post(f"/forecasts/{original['id']}/replay")
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json()["snapshot"], original["snapshot"])
        self.assertTrue(replay.json()["matches_original"])

    def test_scheduler_pins_scheme_and_runs_once(self):
        batch = self.demo()["event4"]
        schemes = self.send("GET", "/schemes")
        active = schemes["active_scheme_id"]
        due_at = datetime.now(timezone.utc) + timedelta(seconds=2)
        job = self.send("POST", "/schedules", {"import_id": batch["id"], "due_at": due_at.isoformat()}, 201)
        self.assertEqual(job["status"], "pending")
        self.assertEqual(job["scheme_id"], active)
        other = next(row["id"] for row in schemes["schemes"] if row["id"] != active)
        self.send("POST", f"/schemes/{other}/activate")
        deadline = monotonic() + 10
        while job["status"] == "pending" and monotonic() < deadline:
            sleep(0.15)
            job = self.send("GET", f"/schedules/{job['id']}")
        self.assertEqual(job["status"], "completed", job)
        run = self.send("GET", f"/forecasts/{job['run_id']}")
        self.assertEqual(run["scheme_id"], active)
        self.assertEqual(run["mode"], "scheduled")
        self.assertEqual(len(self.send("GET", "/forecasts")), 1)
        schedules = self.send("GET", "/schedules")
        self.assertEqual(schedules[0]["status"], "completed")
        self.assertEqual(schedules[0]["event_id"], "event4")
        self.assertEqual(schedules[0]["scheme_id"], active)

    def test_bad_scheme_and_naive_schedule_are_rejected(self):
        batch = self.demo()["event4"]
        self.send("POST", "/schemes", {"name": "空方案", "parameters": {}}, 422)
        self.send("POST", "/schedules", {"import_id": batch["id"], "due_at": "2030-01-02T03:04:05"}, 422)
