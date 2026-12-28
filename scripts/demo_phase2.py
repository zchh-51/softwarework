"""通过 HTTP 演示二期五项必做功能。仅需 Python 标准库。"""

import argparse
from datetime import datetime, timedelta, timezone
import json
from time import monotonic, sleep
from urllib.request import Request, urlopen


def run(base):
    def request(path, method="GET", body=None):
        data = json.dumps(body).encode() if body is not None else None
        with urlopen(Request(base + path, data=data, method=method,
                             headers={"Content-Type": "application/json"}), timeout=15) as response:
            raw = response.read()
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw

    assert request("/health")["status"] == "ok"
    imported = request("/imports/demo", "POST")
    assert len(imported) == 4 and all(row["ready"] for row in imported)
    batch = next(row for row in imported if row["event_id"] == "event4")
    schemes = request("/schemes")
    baseline = next(row for row in schemes["schemes"] if row["name"] == "一期率定" and row["version"] == 1)
    initial = next(row for row in schemes["schemes"] if row["name"] == "参考初值" and row["version"] == 1)
    demo_scheme = request("/schemes", "POST", {"name": "验收演示方案", "parameters": baseline["parameters"]})
    demo_version = request(f"/schemes/{demo_scheme['id']}/versions", "POST",
                           {"parameters": demo_scheme["parameters"]})
    request(f"/schemes/{demo_version['id']}/activate", "POST")
    request(f"/schemes/{demo_scheme['id']}", "DELETE")
    manual = request("/forecasts", "POST", {"import_id": batch["id"]})
    assert manual["scheme_id"] == demo_version["id"]
    assert manual["output"]["metrics"]["DC"] >= 0.85
    assert len(manual["output"]["series"]) == 40
    run_id = manual["id"]
    assert request(f"/forecasts/{run_id}/chart.svg").startswith(b"<svg")
    assert request(f"/forecasts/{run_id}/publish", "POST")["published_at"]
    assert any(row["id"] == run_id for row in request("/forecasts?event_id=event4"))
    replay = request(f"/forecasts/{run_id}/replay", "POST")
    assert replay["matches_original"]
    assert request(f"/audit?entity=run&entity_id={run_id}")
    due = datetime.now(timezone.utc) + timedelta(seconds=2)
    job = request("/schedules", "POST", {"import_id": batch["id"], "due_at": due.isoformat()})
    request(f"/schemes/{initial['id']}/activate", "POST")
    deadline = monotonic() + 20
    while job["status"] == "pending" and monotonic() < deadline:
        sleep(0.3)
        job = request(f"/schedules/{job['id']}")
    assert job["status"] == "completed", job
    automated = request(f"/forecasts/{job['run_id']}")
    assert automated["scheme_id"] == demo_version["id"]
    request(f"/schemes/{baseline['id']}/activate", "POST")
    print(json.dumps({"imports": len(imported), "forecast_id": run_id, "replay_id": replay["id"],
                      "scheduled_run": automated["id"], "metrics": manual["output"]["metrics"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    run(parser.parse_args().base.rstrip("/"))
