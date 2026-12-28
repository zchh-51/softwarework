"""青河数据契约、方案校验与一期引擎适配。"""

from csv import DictReader, Error as CSVError
from datetime import datetime
from hashlib import sha256
from html import escape
from io import StringIO
from math import isfinite, sqrt
from pathlib import Path
import sys


PROJECT = Path(__file__).resolve().parents[1]
PHASE1 = PROJECT / "qinghe-phase1"
sys.path.insert(0, str(PHASE1))
from data_validator import REQUIRED_COLUMNS
from phase1 import BALANCE_FIELDS, Event, load_basin, load_parameter_specs, metrics, read_csv
from xaj_model import BALANCE_TOL, PARAMETERS, Basin, simulate


BASIN, WEIGHTS = load_basin()
_, INITIAL_PARAMS, PARAM_RANGES = load_parameter_specs()
EVENT_INDEX = {row["场次编号"]: row for row in read_csv(PHASE1 / "events_index.csv")}
STATE_FIELDS = ("WU", "WL", "WD", "S", "QS", "QI", "QG")
TIME_FORMAT = "%Y-%m-%d %H:%M"
P_COL, EM_COL, Q_COL = REQUIRED_COLUMNS[-3:]
ENGINE_VERSION = sha256((PHASE1 / "xaj_model.py").read_text(encoding="utf-8").encode()).hexdigest()


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def validate_parameters(params):
    if set(params) != set(PARAMETERS):
        raise Problem(422, "方案必须提供数据包中的 16 个参数")
    for name, (low, high) in PARAM_RANGES.items():
        value = params[name]
        if not isfinite(value) or not low <= value <= high:
            raise Problem(422, f"{name} 必须在参考范围 {low} 到 {high} 内")
    try:
        simulate([0.0], [0.0], params, dict.fromkeys(STATE_FIELDS, 0.0),
                 BASIN, diagnostics=False)
    except ValueError as exc:
        raise Problem(422, str(exc)) from exc
    return {key: params[key] for key in PARAMETERS}


def inspect_csv(event_id, source):
    meta = EVENT_INDEX.get(event_id)
    if meta is None:
        raise Problem(404, "场次必须存在于青河场次索引")
    points, flags = [], []

    def flag(line, field, code, *, blocking=True):
        flags.append(dict(line=line, field=field, code=code, blocking=blocking))

    reader = DictReader(StringIO(source.removeprefix("\ufeff"), newline=""), strict=True)
    last = None
    try:
        fields = reader.fieldnames or []
        if fields != REQUIRED_COLUMNS:
            flag(1, "header", "schema")
            return {"points": points, "flags": flags}
        for row in reader:
            line = reader.line_num
            if None in row:
                flag(line, "row", "schema")
            timestamp = row["时间"]
            try:
                moment = datetime.strptime(timestamp or "", TIME_FORMAT)
                if moment.strftime(TIME_FORMAT) != timestamp:
                    raise ValueError("timestamp is not canonical")
            except ValueError:
                flag(line, "时间", "invalid_time")
                moment = None
            if last is not None and moment is not None:
                gap = (moment - last).total_seconds()
                if gap != BASIN.hours * 3600:
                    flag(line, "时间", "out_of_order" if gap <= 0 else "time_gap")
            last = moment
            numeric = {}
            for field in REQUIRED_COLUMNS[1:]:
                raw = row[field]
                blocking = field != Q_COL
                try:
                    value = float(raw) if raw and raw.strip() else -999.0
                except ValueError:
                    flag(line, field, "not_numeric", blocking=blocking)
                    numeric[field] = None
                    continue
                code = ("missing" if value == -999 else "non_finite" if not isfinite(value)
                        else "negative" if value < 0 else None)
                if code:
                    flag(line, field, code, blocking=blocking)
                numeric[field] = None if code else value
            stations = {station: numeric[f"P_{station}(mm)"] for station in WEIGHTS}
            if numeric[P_COL] is not None and all(value is not None for value in stations.values()):
                weighted = sum(stations[name] * WEIGHTS[name] for name in WEIGHTS)
                if abs(weighted - numeric[P_COL]) > 0.2:
                    flag(line, P_COL, "thiessen_mismatch")
            points.append(dict(time=timestamp, rain_mm=numeric[P_COL], evaporation_mm=numeric[EM_COL],
                               observed_m3s=numeric[Q_COL], station_rain_mm=stations))
    except CSVError:
        flag(reader.line_num, "row", "invalid_csv")

    if len(points) != int(meta["时段数"]):
        flag(None, "row_count", "index_mismatch")
    if not points or (points[0]["time"], points[-1]["time"]) != (meta["起始时间"], meta["结束时间"]):
        flag(None, "time_window", "index_mismatch")
    return {"points": points, "flags": flags}


def snapshot(event_id, points, params):
    meta = EVENT_INDEX[event_id]
    state = {
        name: float(meta[f"初始{name}({'mm' if name in STATE_FIELDS[:4] else 'm³/s'})"])
        for name in STATE_FIELDS
    }
    return dict(points=points, parameters=params, initial_state=state, area_km2=BASIN.area,
                step_hours=BASIN.hours, timezone="UTC+08:00", engine_version=ENGINE_VERSION)


def forecast(event_id, inputs):
    if inputs["engine_version"] != ENGINE_VERSION:
        raise Problem(409, "回放需要与输入快照一致的引擎版本")
    points = inputs["points"]
    times = [point["time"] for point in points]
    rain = [point["rain_mm"] for point in points]
    em = [point["evaporation_mm"] for point in points]
    observed = [point["observed_m3s"] for point in points]
    basin = Basin(inputs["area_km2"], inputs["step_hours"])
    try:
        result = simulate(rain, em, inputs["parameters"], inputs["initial_state"], basin)
    except (ArithmeticError, ValueError) as exc:
        raise Problem(422, f"模型演算失败：{exc}") from exc
    flows = result["Q"]
    residual = max(abs(step[key]) for step in result["steps"] for key in BALANCE_FIELDS)
    if not all(isfinite(value) for value in flows) or not isfinite(residual) or residual > BALANCE_TOL:
        raise Problem(422, "模型输出未通过有限值或水量平衡检查")
    paired = [(obs, flow) for obs, flow in zip(observed, flows) if obs is not None]
    scores = {"DC": None, "RMSE_m3s": None, "observation_count": len(paired)}
    if paired:
        scores["RMSE_m3s"] = sqrt(sum((obs - flow)**2 for obs, flow in paired) / len(paired))
    if len(paired) == len(points) and min(observed) != max(observed):
        scores.update(metrics(Event(event_id, times, rain, em, observed, inputs["initial_state"], []), flows))
    return {
        "series": [dict(time=t, simulated_m3s=flow, observed_m3s=obs)
                   for t, flow, obs in zip(times, flows, observed)],
        "metrics": scores,
        "max_water_balance_residual_mm": residual,
    }


def chart_svg(event_id, series, overlay):
    """矢量过程线，缺失实测时断开对应线段。"""
    width, height = 800, 360
    left, top, right, bottom = 72, 56, 772, 298
    simulated = [row["simulated_m3s"] for row in series]
    observed = [row["observed_m3s"] for row in series]
    ceiling = max(1, max(simulated), max((q for q in observed if q is not None), default=0) if overlay else 0)

    def x(i):
        return left + (right - left) * i / max(1, len(series) - 1)

    def y(value):
        return bottom - (bottom - top) * value / ceiling

    def curve(values, color, dashed=False):
        path, previous = [], False
        for i, value in enumerate(values):
            if value is not None:
                path.append(f"{'L' if previous else 'M'}{x(i):.1f},{y(value):.1f}")
            previous = value is not None
        style = ' stroke-dasharray="6 4"' if dashed else ""
        return f'<path fill="none" stroke="{color}" stroke-width="2.3"{style} d="{" ".join(path)}"/>'

    items = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<g font-family="sans-serif" fill="#19333a" font-size="13">',
             f'<text x="{left}" y="29" font-size="18">{escape(event_id)} 出口流量（m³/s）</text>']
    for step in range(5):
        value = ceiling * step / 4
        yy = y(value)
        items.extend((f'<line x1="{left}" x2="{right}" y1="{yy}" y2="{yy}" stroke="#d7e4e7"/>',
                      f'<text x="{left-8}" y="{yy+4}" text-anchor="end">{value:.1f}</text>'))
    for i in sorted({0, len(series)//3, 2*len(series)//3, len(series)-1}):
        anchor = "start" if i == 0 else "end" if i == len(series)-1 else "middle"
        items.append(f'<text x="{x(i):.1f}" y="321" text-anchor="{anchor}">{escape(series[i]["time"][5:])}</text>')
    items.extend((curve(simulated, "#156ba0"), '<text x="73" y="346" fill="#156ba0">模拟流量</text>'))
    if overlay:
        items.extend((curve(observed, "#9a4a19", dashed=True), '<text x="173" y="346" fill="#9a4a19">实测流量</text>'))
    return "".join([*items, "</g></svg>"])
