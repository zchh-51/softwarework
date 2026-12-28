"""SQLite 持久化、版本管理与预报服务。"""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .domain import INITIAL_PARAMS, PHASE1, EVENT_INDEX, Problem, forecast, inspect_csv
from .domain import snapshot, validate_parameters


SCHEMA = """
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, digest TEXT NOT NULL,
    raw_csv TEXT NOT NULL, quality TEXT NOT NULL, ready INTEGER NOT NULL,
    created_at TEXT NOT NULL, UNIQUE(event_id, digest)
);
CREATE TABLE IF NOT EXISTS schemes (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL, parameters TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, UNIQUE(name, version)
);
CREATE TABLE IF NOT EXISTS active_scheme (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1), scheme_id INTEGER NOT NULL REFERENCES schemes(id)
);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY, import_id INTEGER NOT NULL REFERENCES imports(id),
    scheme_id INTEGER NOT NULL REFERENCES schemes(id), due_at TEXT NOT NULL,
    status TEXT NOT NULL, run_id INTEGER REFERENCES runs(id), error TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, import_id INTEGER NOT NULL REFERENCES imports(id),
    scheme_id INTEGER NOT NULL REFERENCES schemes(id), event_id TEXT NOT NULL,
    mode TEXT NOT NULL, replay_of INTEGER REFERENCES runs(id), matches_original INTEGER,
    snapshot TEXT NOT NULL, output TEXT NOT NULL, created_at TEXT NOT NULL, published_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, action TEXT NOT NULL, entity TEXT NOT NULL,
    entity_id INTEGER NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS schedule_due ON schedules(status, due_at);
CREATE INDEX IF NOT EXISTS audit_entity ON audit(entity, entity_id, id);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def render(row, json_fields=(), bool_fields=()):
    result = dict(row)
    for field in json_fields:
        result[field] = json.loads(result[field])
    for field in bool_fields:
        if result[field] is not None:
            result[field] = bool(result[field])
    return result


def require(db, table, identity):
    row = db.execute(f"SELECT * FROM {table} WHERE id = ?", (identity,)).fetchone()
    if row is None:
        raise Problem(404, "指定记录不存在")
    return row


def audit(db, action, entity, identity, **details):
    db.execute("INSERT INTO audit(action,entity,entity_id,details,created_at) VALUES (?,?,?,?,?)",
               (action, entity, identity, encode(details), now()))


def import_view(row, include_raw=False):
    view = render(row, ("quality",), ("ready",))
    if not include_raw:
        view.pop("raw_csv")
    return view


def run_view(row, detail=False):
    view = render(row, ("snapshot", "output"), ("matches_original",))
    if not detail:
        view.pop("snapshot")
        output = view.pop("output")
        view["metrics"] = output["metrics"]
    return view


class Store:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.connection(write=True) as db:
            if db.execute("SELECT 1 FROM active_scheme").fetchone() is None:
                self._insert_scheme(db, "参考初值", INITIAL_PARAMS)
                baseline = json.loads(Path(__file__).with_name("baseline_params.json").read_text(encoding="utf-8"))
                scheme_id = self._insert_scheme(db, "一期率定", validate_parameters(baseline))
                db.execute("INSERT INTO active_scheme VALUES (1, ?)", (scheme_id,))
                audit(db, "activate", "scheme", scheme_id)

    def health(self):
        with self.connection() as db:
            db.execute("SELECT 1 FROM active_scheme").fetchone()

    def add_import(self, event_id, source):
        quality = inspect_csv(event_id, source)
        ready = not any(flag["blocking"] for flag in quality["flags"])
        digest = sha256(source.encode()).hexdigest()
        with self.connection(write=True) as db:
            existing = db.execute("SELECT * FROM imports WHERE event_id=? AND digest=?",
                                  (event_id, digest)).fetchone()
            if existing:
                return import_view(existing)
            cursor = db.execute(
                "INSERT INTO imports(event_id,digest,raw_csv,quality,ready,created_at) VALUES (?,?,?,?,?,?)",
                (event_id, digest, source, encode(quality), ready, now()))
            audit(db, "import", "import", cursor.lastrowid, event_id=event_id,
                  ready=ready, flag_count=len(quality["flags"]))
            return import_view(require(db, "imports", cursor.lastrowid))

    def import_demo(self):
        return [self.add_import(name, (PHASE1 / "events" / f"{name}.csv").read_text(encoding="utf-8-sig"))
                for name in EVENT_INDEX]

    def list_imports(self, event_id=None):
        sql = "SELECT id,event_id,digest,ready,created_at FROM imports"
        parameters = ()
        if event_id is not None:
            sql += " WHERE event_id=?"
            parameters = (event_id,)
        with self.connection() as db:
            return [render(row, bool_fields=("ready",))
                    for row in db.execute(sql + " ORDER BY id DESC", parameters)]

    def get_import(self, identity):
        with self.connection() as db:
            return import_view(require(db, "imports", identity), include_raw=True)

    @staticmethod
    def _insert_scheme(db, name, params):
        version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM schemes WHERE name=?", (name,)).fetchone()[0]
        cursor = db.execute("INSERT INTO schemes(name,version,parameters,created_at) VALUES (?,?,?,?)",
                            (name, version, encode(params), now()))
        audit(db, "create_version", "scheme", cursor.lastrowid, name=name, version=version)
        return cursor.lastrowid

    def create_scheme(self, name, params, previous=None):
        params = validate_parameters(params)
        with self.connection(write=True) as db:
            if previous is not None:
                name = require(db, "schemes", previous)["name"]
            identity = self._insert_scheme(db, name, params)
            return render(require(db, "schemes", identity), ("parameters",), ("archived",))

    def list_schemes(self):
        with self.connection() as db:
            active = db.execute("SELECT scheme_id FROM active_scheme").fetchone()[0]
            return {"active_scheme_id": active,
                    "schemes": [render(row, ("parameters",), ("archived",))
                                for row in db.execute("SELECT * FROM schemes ORDER BY id")]}

    def activate(self, identity):
        with self.connection(write=True) as db:
            scheme = require(db, "schemes", identity)
            if scheme["archived"]:
                raise Problem(409, "已归档方案不能启用")
            db.execute("UPDATE active_scheme SET scheme_id=? WHERE singleton=1", (identity,))
            audit(db, "activate", "scheme", identity)
        return {"active_scheme_id": identity}

    def archive(self, identity):
        with self.connection(write=True) as db:
            scheme = require(db, "schemes", identity)
            if db.execute("SELECT scheme_id FROM active_scheme").fetchone()[0] == identity:
                raise Problem(409, "请先切换默认方案")
            if not scheme["archived"]:
                db.execute("UPDATE schemes SET archived=1 WHERE id=?", (identity,))
                audit(db, "archive", "scheme", identity)
            return render(require(db, "schemes", identity), ("parameters",), ("archived",))

    @staticmethod
    def _resolve(db, import_id, scheme_id):
        source = require(db, "imports", import_id)
        if not source["ready"]:
            raise Problem(409, "输入数据有阻断质控项")
        if scheme_id is None:
            scheme_id = db.execute("SELECT scheme_id FROM active_scheme").fetchone()[0]
        scheme = require(db, "schemes", scheme_id)
        if scheme["archived"]:
            raise Problem(409, "已归档方案不能用于新起报")
        return source, scheme

    @staticmethod
    def _run(db, source, scheme, mode, original=None):
        prior = run_view(original, detail=True) if original else None
        inputs = (prior["snapshot"] if prior else
                  snapshot(source["event_id"], json.loads(source["quality"])["points"], json.loads(scheme["parameters"])))
        output = forecast(source["event_id"], inputs)
        matches = output == prior["output"] if prior else None
        cursor = db.execute(
            """INSERT INTO runs(import_id,scheme_id,event_id,mode,replay_of,matches_original,snapshot,output,created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (source["id"], scheme["id"], source["event_id"], mode, original["id"] if original else None,
             matches, encode(inputs), encode(output), now()))
        audit(db, mode, "run", cursor.lastrowid, import_id=source["id"], scheme_id=scheme["id"],
              scheme_version=scheme["version"], input_digest=source["digest"], engine=inputs["engine_version"],
              replay_of=original["id"] if original else None)
        return run_view(require(db, "runs", cursor.lastrowid), detail=True)

    def start(self, import_id, scheme_id):
        with self.connection(write=True) as db:
            source, scheme = self._resolve(db, import_id, scheme_id)
            return self._run(db, source, scheme, "manual")

    def replay(self, identity):
        with self.connection(write=True) as db:
            original = require(db, "runs", identity)
            source = require(db, "imports", original["import_id"])
            scheme = require(db, "schemes", original["scheme_id"])
            return self._run(db, source, scheme, "replay", original)

    def publish(self, identity):
        with self.connection(write=True) as db:
            row = require(db, "runs", identity)
            if not row["published_at"]:
                db.execute("UPDATE runs SET published_at=? WHERE id=?", (now(), identity))
                audit(db, "publish", "run", identity)
            return run_view(require(db, "runs", identity))

    def get_run(self, identity):
        with self.connection() as db:
            return run_view(require(db, "runs", identity), detail=True)

    def list_runs(self, event_id=None, limit=50):
        with self.connection() as db:
            if event_id is None:
                rows = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))
            else:
                rows = db.execute("SELECT * FROM runs WHERE event_id=? ORDER BY id DESC LIMIT ?",
                                  (event_id, limit))
            return [run_view(row) for row in rows]

    def schedule(self, import_id, scheme_id, due_at):
        when = due_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
        with self.connection(write=True) as db:
            source, scheme = self._resolve(db, import_id, scheme_id)
            cursor = db.execute(
                "INSERT INTO schedules(import_id,scheme_id,due_at,status,created_at) VALUES (?,?,?,'pending',?)",
                (source["id"], scheme["id"], when, now()))
            audit(db, "schedule", "schedule", cursor.lastrowid, due_at=when, scheme_id=scheme["id"])
            return dict(require(db, "schedules", cursor.lastrowid))

    def tick(self):
        with self.connection(write=True) as db:
            job = db.execute("SELECT * FROM schedules WHERE status='pending' AND due_at<=? ORDER BY due_at,id LIMIT 1",
                             (now(),)).fetchone()
            if not job:
                return False
            try:
                source = require(db, "imports", job["import_id"])
                scheme = require(db, "schemes", job["scheme_id"])
                result = self._run(db, source, scheme, "scheduled")
            except Problem as exc:
                db.execute("UPDATE schedules SET status='failed',error=? WHERE id=?", (exc.message, job["id"]))
                audit(db, "failed", "schedule", job["id"], error=exc.message)
            else:
                db.execute("UPDATE schedules SET status='completed',run_id=? WHERE id=?", (result["id"], job["id"]))
                audit(db, "completed", "schedule", job["id"], run_id=result["id"])
            return True

    def get_schedule(self, identity):
        with self.connection() as db:
            return dict(require(db, "schedules", identity))

    def list_schedules(self, limit):
        with self.connection() as db:
            rows = db.execute(
                """SELECT schedules.*, imports.event_id, schemes.name AS scheme_name,
                          schemes.version AS scheme_version
                   FROM schedules JOIN imports ON imports.id=schedules.import_id
                   JOIN schemes ON schemes.id=schedules.scheme_id
                   ORDER BY schedules.id DESC LIMIT ?""", (limit,))
            return [dict(row) for row in rows]

    def list_audit(self, entity=None, identity=None, limit=100):
        clauses, parameters = [], []
        for field, value in (("entity", entity), ("entity_id", identity)):
            if value is not None:
                clauses.append(f"{field}=?")
                parameters.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connection() as db:
            return [render(row, ("details",)) for row in db.execute(
                "SELECT * FROM audit" + where + " ORDER BY id DESC LIMIT ?", (*parameters, limit))]
