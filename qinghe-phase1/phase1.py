"""率定、独立检验和一期结果导出。运行 python phase1.py。"""

import argparse
import csv
from dataclasses import dataclass
import json
from math import fsum, isfinite, sqrt
from pathlib import Path
from random import Random
import re

from data_validator import load_event
from xaj_model import BALANCE_TOL, PARAMETERS, Basin, muskingum_coefficients, simulate


ROOT = Path(__file__).resolve().parent
TRAINING = ("event1", "event2", "event3")
HOLDOUT = "event4"
SEEDS = (421, 823, 1229)
STEPS = 220
POPULATION = 64
BALANCE_FIELDS = ("balance_soil_mm", "balance_sources_mm", "balance_linear_mm",
                  "balance_channel_mm", "balance_total_mm")


@dataclass(frozen=True)
class Event:
    name: str
    time: list
    p: list
    em: list
    observed: list
    state: dict
    rain_check: list


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def load_basin():
    data = {row["项目"]: row["取值"] for row in read_csv(ROOT / "basin_info.csv")}
    weights = {station: float(weight) for station, weight in
               re.findall(r"([^\s,\d]+)(\d+(?:\.\d+)?)", data["泰森权重"])}
    if len(weights) != 6 or abs(fsum(weights.values()) - 1) > 1e-9:
        raise ValueError("泰森权重必须包含六站且合计为 1")
    return Basin(float(data["流域面积 F"]), float(data["数据时段长 Δt"])), weights


def load_events(names, weights):
    index = {row["场次编号"]: row for row in read_csv(ROOT / "events_index.csv")}
    events = []
    for name in names:
        frame, _ = load_event(ROOT / "events" / f"{name}.csv", strict=True)
        if any(not isfinite(value) for column in frame.columns[1:] for value in frame[column]):
            raise ValueError(f"{name} 含非有限观测值")
        meta = index[name]
        time = frame["时间"].tolist()
        if (len(time), time[0], time[-1]) != (
            int(meta["时段数"]), meta["起始时间"], meta["结束时间"]
        ):
            raise ValueError(f"{name} 的时段数或时间边界与事件索引不符")
        state = {key: float(meta[f"初始{key}({'mm' if key in ('WU', 'WL', 'WD', 'S') else 'm³/s'})"])
                 for key in ("WU", "WL", "WD", "S", "QS", "QI", "QG")}
        rain_check = sum(frame[f"P_{station}(mm)"] * weight
                         for station, weight in weights.items()).tolist()
        events.append(Event(name, time, frame["面雨量P(mm)"].tolist(),
                            frame["蒸发皿EM(mm)"].tolist(), frame["实测流量Q(m3/s)"].tolist(),
                            state, rain_check))
    return events


def load_parameter_specs():
    specs = {row["参数"]: row for row in read_csv(ROOT / "params_initial.csv")}
    initial = {name: float(specs[name]["参数值"]) for name in PARAMETERS}
    ranges = {name: tuple(map(float, specs[name]["参考范围"].split("~"))) for name in PARAMETERS}
    return specs, initial, ranges


def denominator(observed):
    mean = fsum(observed) / len(observed)
    value = fsum((q - mean) ** 2 for q in observed)
    if value <= 0:
        raise ValueError("DC 要求实测流量存在方差")
    return value


def metrics(event, flows):
    obs = event.observed
    square_error = fsum((a - b) ** 2 for a, b in zip(obs, flows))
    obs_peak = max(range(len(obs)), key=obs.__getitem__)
    sim_peak = max(range(len(flows)), key=flows.__getitem__)
    return {
        "DC": 1 - square_error / denominator(obs),
        "RMSE_m3s": sqrt(square_error / len(obs)),
        "peak_obs_m3s": obs[obs_peak], "peak_sim_m3s": flows[sim_peak],
        "peak_error_pct": 100 * (flows[sim_peak] / obs[obs_peak] - 1),
        "peak_obs_time": event.time[obs_peak], "peak_sim_time": event.time[sim_peak],
        "peak_step_error": sim_peak - obs_peak,
        "volume_error_pct": 100 * (fsum(flows) / fsum(obs) - 1),
    }


def loss_function(training, basin):
    # 只把率定场传入目标函数，三场归一化平方误差等权。
    if tuple(event.name for event in training) != TRAINING:
        raise ValueError("率定只接受 event1、event2、event3")
    scaled = [(event, 1 / denominator(event.observed)) for event in training]

    def loss(params):
        total = 0.0
        for event, weight in scaled:
            flows = simulate(event.p, event.em, params, event.state, basin, diagnostics=False)["Q"]
            total += weight * sum((a - b) ** 2 for a, b in zip(event.observed, flows))
        return total / len(scaled)

    return loss


def x_bounds(ke, bounds, basin):
    low, high = bounds["X"]
    return low, min(high, basin.hours / (2 * ke), 1 - basin.hours / (2 * ke))


def optimize(loss, initial, bounds, basin, seed):
    """基础差分进化，内部使用 [0, 1] 参数坐标。"""
    rng = Random(seed)
    count = len(PARAMETERS)

    def decode(vector):
        params = {}
        for i, name in enumerate(PARAMETERS):
            low, high = x_bounds(params["KE"], bounds, basin) if name == "X" else bounds[name]
            params[name] = low + (high - low) * vector[i]
        return params

    initial_vector = []
    for name in PARAMETERS:
        low, high = x_bounds(initial["KE"], bounds, basin) if name == "X" else bounds[name]
        initial_vector.append(min(1, max(0, (initial[name] - low) / (high - low))))
    pool = [initial_vector] + [[rng.random() for _ in PARAMETERS] for _ in range(POPULATION - 1)]
    values = [loss(decode(vector)) for vector in pool]
    for _ in range(STEPS):
        mutation = rng.uniform(0.45, 0.9)
        for i, target in enumerate(pool):
            a, b, c = rng.sample(range(POPULATION - 1), 3)
            a, b, c = (pool[j + (j >= i)] for j in (a, b, c))
            forced = rng.randrange(count)
            trial = target.copy()
            for j in range(count):
                if j == forced or rng.random() < 0.85:
                    value = a[j] + mutation * (b[j] - c[j])
                    trial[j] = value if 0 <= value <= 1 else rng.random()
            score = loss(decode(trial))
            if score < values[i]:
                pool[i], values[i] = trial, score
    best = min(range(POPULATION), key=values.__getitem__)
    return values[best], seed, decode(pool[best])


def sensitivity(loss, best, bounds, basin):
    rows = []
    baseline = loss(best)
    for name in PARAMETERS:
        low, high = bounds[name]
        results = []
        for sign in (-1, 1):
            candidate = dict(best)
            # 当 KE 单参数扰动时保持 X 固定，截到可行域。
            if name == "KE":
                x = best["X"]
                low = max(low, basin.hours / (2 * (1 - x)))
                if x > 0:
                    high = min(high, basin.hours / (2 * x))
            elif name == "X":
                low, high = x_bounds(best["KE"], bounds, basin)
            step = (bounds[name][1] - bounds[name][0]) * 0.10
            candidate[name] = max(low, min(high, best[name] + sign * step))
            results.extend((candidate[name], loss(candidate) - baseline))
        rows.append(dict(zip(("parameter", "value_down", "DC_drop_down",
                             "value_up", "DC_drop_up"), (name, *results))))
    return sorted(rows, key=lambda row: max(row["DC_drop_down"], row["DC_drop_up"]), reverse=True)


def assess(event, basin, params, initial, output):
    result = simulate(event.p, event.em, params, event.state, basin)
    base = simulate(event.p, event.em, initial, event.state, basin, diagnostics=False)["Q"]
    steps = result["steps"]
    stat = metrics(event, result["Q"])
    base_stat = metrics(event, base)
    summary = {"event": event.name, "role": "validation" if event.name == HOLDOUT else "calibration",
               "n": len(steps), "P_mm": fsum(event.p), "EM_mm": fsum(event.em),
               "rain_max_check_mm": max(abs(a - b) for a, b in zip(event.p, event.rain_check)),
               "DC_initial": base_stat["DC"], "RMSE_initial_m3s": base_stat["RMSE_m3s"],
               **stat, "peak_time_error_h": stat["peak_step_error"] * basin.hours,
               "volume_obs_m3": fsum(event.observed) * basin.hours * 3600,
               "volume_sim_m3": fsum(result["Q"]) * basin.hours * 3600,
               "peak_local_RMSE_m3s": sqrt(sum(
                   (a - b) ** 2 for a, b in zip(event.observed, result["Q"])
                   if a >= 0.5 * stat["peak_obs_m3s"]) /
                   sum(a >= 0.5 * stat["peak_obs_m3s"] for a in event.observed))}
    balance = {"event": event.name, "P_mm": summary["P_mm"]}
    for key in ("E_mm", "Q_depth_mm", "dW_mm", "dS_mm", "dLinear_mm",
                "dChannel_mm", "channel_boundary_mm", *BALANCE_FIELDS):
        balance[key] = fsum(row[key] for row in steps)
    for key in BALANCE_FIELDS:
        balance[f"max_abs_{key}"] = max(abs(row[key]) for row in steps)
    checked = max(abs(balance[key]) for key in BALANCE_FIELDS)
    checked = max(checked, *(balance[f"max_abs_{key}"] for key in BALANCE_FIELDS))
    balance["passed"] = checked <= BALANCE_TOL
    if not balance["passed"]:
        raise ArithmeticError(f"{event.name} 水量平衡校验失败：{checked} mm")
    write_csv(output / f"{event.name}_process.csv",
              [{"time": t, "P_mm": p, "P_recomputed_mm": checked_p, "EM_mm": em,
                "Q_observed_m3s": obs, "Q_initial_m3s": start_q, **row}
               for t, p, checked_p, em, obs, start_q, row in
               zip(event.time, event.p, event.rain_check, event.em, event.observed, base, steps)])
    return summary, balance


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    basin, weights = load_basin()
    specs, initial, bounds = load_parameter_specs()
    training = load_events(TRAINING, weights)
    loss = loss_function(training, basin)
    candidates = []
    for seed in SEEDS:
        candidate = optimize(loss, initial, bounds, basin, seed)
        candidates.append(candidate)
        print(f"seed={seed}: mean calibration DC={1 - candidate[0]:.8f}", flush=True)
    candidates.sort(key=lambda item: item[0])
    score, selected_seed, best = candidates[0]
    write_csv(output / "params_calibrated.csv",
              [{**specs[name], "初值": initial[name], "参数值": best[name]} for name in PARAMETERS])
    write_csv(output / "parameter_candidates.csv",
              [{"seed": seed, "mean_calibration_DC": 1 - value, **params}
               for value, seed, params in candidates])
    write_csv(output / "sensitivity.csv", sensitivity(loss, best, bounds, basin))
    metadata = {
        "training": TRAINING, "holdout": HOLDOUT, "population": POPULATION,
        "generations": STEPS, "seeds": SEEDS, "selected_seed": selected_seed,
        "mean_calibration_DC": 1 - score, "muskingum_coefficients":
        muskingum_coefficients(best["KE"], best["X"], basin.hours),
        "water_balance_tol_mm": BALANCE_TOL,
        "area_km2": basin.area, "step_hours": basin.hours, "conversion": basin.conversion,
    }
    # 参数选定并落盘后才打开检验场文件。
    validation = load_events((HOLDOUT,), weights)
    stats, balances = zip(*(assess(event, basin, best, initial, output)
                            for event in [*training, *validation]))
    write_csv(output / "metrics.csv", stats)
    write_csv(output / "water_balance.csv", balances)
    (output / "run_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    for row in stats:
        print(f"{row['event']}: DC={row['DC']:.6f}  RMSE={row['RMSE_m3s']:.4f} m3/s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results", help="结果输出目录")
    run(parser.parse_args().output)
