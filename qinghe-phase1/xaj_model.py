"""青河教学版三水源新安江模型。降雨、蒸发和蓄量使用 mm，流量使用 m³/s。"""

from dataclasses import dataclass
from math import isfinite


PARAMETERS = ("K", "WUM", "WLM", "WDM", "C", "B", "IM", "SM",
              "EX", "KI", "KG", "CS", "CI", "CG", "KE", "X")
BALANCE_TOL = 1e-8


@dataclass(frozen=True)
class Basin:
    area: float
    hours: float

    @property
    def conversion(self):
        return self.area / (3.6 * self.hours)


def evaporate(p, ep, wu, wl, wd, wlm, c):
    """三层蒸散发，返回总量和各层扣除蒸散后的张力水。"""
    eu = min(wu + p, ep)
    deficit = ep - eu
    if wl >= c * wlm:
        el = min(deficit * wl / wlm, wl)
        ed = 0.0
    else:
        el = min(wl, c * deficit)
        ed = min(wd, c * deficit - el)
    return eu + el + ed, wu + p - eu, wl - el, wd - ed


def saturation_runoff(pe, w, wm, b):
    """透水区蓄满产流。返回透水区径流深和等效产流面积比。"""
    if pe <= 0:
        return 0.0, 0.0
    wmm = wm * (1 + b)
    a = wmm * (1 - max(0, 1 - w / wm) ** (1 / (1 + b)))
    remaining = max(0, 1 - (a + pe) / wmm)
    runoff = pe - (wm - w) + wm * remaining ** (1 + b)
    runoff = min(pe, max(0, runoff))
    return runoff, runoff / pe


def split_sources(r, fr, s, sm, ex, ki, kg):
    """配套 v2 自由水蓄水库，采用透水区平均蓄水深口径。"""
    if r <= 0:
        return 0.0, 0.0, 0.0, s
    smm = sm * (1 + ex)
    a = smm * (1 - max(0, 1 - s / sm) ** (1 / (1 + ex)))
    remaining = max(0, 1 - (a + r) / smm)
    release = min(s + r, max(0, fr * (r - sm + s + sm * remaining ** (1 + ex))))
    interflow, groundwater = ki * s * fr, kg * s * fr
    if interflow + groundwater > release:
        fraction = release / (interflow + groundwater)
        interflow *= fraction
        groundwater *= fraction
    s_next = min(sm, s + r - release)
    surface = max(0, s + r - s_next - interflow - groundwater)
    return surface, interflow, groundwater, s_next


def muskingum_coefficients(ke, x, hours):
    if not 0 <= x <= 0.5 or not 0 < ke or not 0 < hours:
        raise ValueError("马斯京根参数必须满足 KE > 0、0 ≤ X ≤ 0.5、Δt > 0")
    weight = ke * x
    storage = ke - weight
    denominator = storage + hours / 2
    return ((hours / 2 - weight) / denominator,
            (hours / 2 + weight) / denominator,
            (storage - hours / 2) / denominator)


def route_linear(inflow, previous_outflow, recession):
    return recession * previous_outflow + (1 - recession) * inflow


def simulate(p, em, params, state0, basin, *, diagnostics=True):
    """按场次正演，初始河道入流和出流均取三个初始支流出流之和。"""
    if not len(p) or len(p) != len(em):
        raise ValueError("雨量和蒸发序列须等长且非空")
    k, wum, wlm, wdm, c, b, im, sm, ex, ki, kg, cs, ci, cg, ke, x = (
        params[name] for name in PARAMETERS
    )
    if any(not isfinite(params[name]) for name in PARAMETERS):
        raise ValueError("模型参数须为有限值")
    if not (k > 0 and min(wum, wlm, wdm, sm) > 0 and min(b, ex) > 0
            and 0 <= c <= 1 and 0 <= im < 1 and min(ki, kg) >= 0 and ki + kg <= 1
            and all(0 <= recession < 1 for recession in (cs, ci, cg))):
        raise ValueError("模型参数超出允许的物理范围")
    hours, u = basin.hours, basin.conversion
    c0, c1, c2 = muskingum_coefficients(ke, x, hours)
    if min(c0, c1, c2) < -1e-12:
        raise ValueError("马斯京根系数须非负，请检查 KE、X 与 Δt")
    wm, permeable = wum + wlm + wdm, 1 - im
    if any(not isfinite(v) or v < 0 for v in state0.values()):
        raise ValueError("初始状态须为非负有限值")
    wu = min(state0["WU"], wum)
    wl = min(state0["WL"], wlm)
    wd = min(state0["WD"], wdm)
    s = min(state0["S"], sm)
    qs, qi, qg = (state0[name] for name in ("QS", "QI", "QG"))
    previous_in = previous_out = qs + qi + qg
    flows, rows = [], []
    for rain, pan in zip(p, em):
        if not (isfinite(rain) and isfinite(pan) and min(rain, pan) >= 0):
            raise ValueError("雨量和蒸发皿读数须为非负有限值")
        w_old, s_old = wu + wl + wd, s
        ep = k * pan
        e, wu, wl, wd = evaporate(rain, ep, wu, wl, wd, wlm, c)
        pe = rain - e
        r, fr = saturation_runoff(pe, w_old, wm, b)
        # 保留教学版时段末按上、下、深层顺序分配张力水总量的约定。
        w = min(wm, max(0, w_old + pe - r))
        wu = min(w, wum)
        wl = min(w - wu, wlm)
        wd = w - wu - wl
        rs, ri, rg, s = split_sources(r, fr, s, sm, ex, ki, kg)
        # 透水区和不透水区均换算为全流域平均水深后汇流。
        e_im = min(rain, ep)
        rim = im * (rain - e_im)
        rs, ri, rg = permeable * rs + rim, permeable * ri, permeable * rg
        qs_next = route_linear(u * rs, qs, cs)
        qi_next = route_linear(u * ri, qi, ci)
        qg_next = route_linear(u * rg, qg, cg)
        q_in = qs_next + qi_next + qg_next
        q = c0 * q_in + c1 * previous_in + c2 * previous_out
        flows.append(q)
        if diagnostics:
            d_w = permeable * (w - w_old)
            d_s = permeable * (s - s_old)
            e_basin = permeable * e + im * e_im
            r_basin = permeable * r + rim
            d_linear = (cs / (1 - cs) * (qs_next - qs)
                        + ci / (1 - ci) * (qi_next - qi)
                        + cg / (1 - cg) * (qg_next - qg)) / u
            d_channel_physical = ke / (hours * u) * (
                x * (q_in - previous_in) + (1 - x) * (q - previous_out)
            )
            # 边界项使梯形积分的河段与按时段水深计量的坡面闭合在同一口径。
            correction = ((q_in - previous_in) - (q - previous_out)) / (2 * u)
            d_channel = d_channel_physical + correction
            rows.append({
                "Q": q, "Q_in": q_in, "QS": qs_next, "QI": qi_next, "QG": qg_next,
                "E_mm": e_basin, "W_pervious_mm": w, "S_pervious_mm": s,
                "R_mm": r_basin, "RIM_mm": rim, "RS_mm": rs, "RI_mm": ri, "RG_mm": rg,
                "dW_mm": d_w, "dS_mm": d_s, "dLinear_mm": d_linear,
                "dChannel_mm": d_channel_physical, "channel_boundary_mm": correction,
                "Q_depth_mm": q / u,
                "balance_soil_mm": rain - e_basin - r_basin - d_w,
                "balance_sources_mm": r_basin - rs - ri - rg - d_s,
                "balance_linear_mm": rs + ri + rg - q_in / u - d_linear,
                "balance_channel_mm": (previous_in + q_in - previous_out - q) / (2 * u)
                - d_channel_physical,
                "balance_total_mm": rain - e_basin - q / u - d_w - d_s - d_linear - d_channel,
            })
        qs, qi, qg = qs_next, qi_next, qg_next
        previous_in, previous_out = q_in, q
    return {"Q": flows, "steps": rows}
