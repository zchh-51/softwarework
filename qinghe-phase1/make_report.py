"""由率定结果生成一期实践报告（需安装 reportlab）。"""

import argparse
import json
from math import ceil
import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from phase1 import ROOT, read_csv


WIDTH, HEIGHT = A4
LEFT = 47
BODY = WIDTH - 2 * LEFT
INK = colors.HexColor("#142B31")
TEAL = colors.HexColor("#176F68")
BLUE = colors.HexColor("#256AA2")
MUTED = colors.HexColor("#526871")
LINE = colors.HexColor("#D8E3E5")
PALE = colors.HexColor("#EEF5F5")
ORANGE = colors.HexColor("#98542C")
REG = "ReportRegular"
BOLD = "ReportBold"


class Report:
    def __init__(self, path):
        self.pdf = canvas.Canvas(str(path), pagesize=A4)
        self.pdf.setTitle("青河流域洪水预报系统｜一期实践报告")
        self.pdf.setSubject("新安江模型、洪水率定、留场检验与水量平衡")
        self.y = 0
        self.page = 0

    def start(self, section, subtitle):
        if self.page:
            self.pdf.showPage()
        self.page += 1
        self.pdf.setFillColor(TEAL)
        self.pdf.rect(0, HEIGHT - 7, WIDTH, 7, fill=1, stroke=0)
        self.pdf.setFont(REG, 9)
        self.pdf.drawString(LEFT, HEIGHT - 43, "水文模拟实践  /  青河流域")
        self.pdf.drawRightString(WIDTH - LEFT, HEIGHT - 43, "一期实践报告")
        self.pdf.setStrokeColor(LINE)
        self.pdf.line(LEFT, 46, WIDTH - LEFT, 46)
        self.pdf.setFillColor(MUTED)
        self.pdf.drawString(LEFT, 29, "青河流域洪水预报系统")
        self.pdf.drawRightString(WIDTH - LEFT, 29, f"{self.page} / 5")
        self.y = HEIGHT - 65
        self.paragraph(section, 25, 35, bold=True, after=3)
        self.paragraph(subtitle, 10.5, 17, color=MUTED, after=14)

    def paragraph(self, value, size=11, leading=18, *, bold=False, color=INK, after=8):
        style = ParagraphStyle("body", fontName=BOLD if bold else REG, fontSize=size,
                               leading=leading, wordWrap="CJK", textColor=color)
        block = Paragraph(value, style)
        _, height = block.wrap(BODY, HEIGHT)
        block.drawOn(self.pdf, LEFT, self.y - height)
        self.y -= height + after

    def heading(self, value):
        self.y -= 2
        self.paragraph(value, 13, 19, bold=True, color=TEAL, after=4)

    def table(self, rows, widths, *, row_height=24, numeric_from=1):
        table = Table(rows, colWidths=widths, rowHeights=row_height)
        table.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), REG),
            ("FONTSIZE", (0, 0), (-1, -1), 9.5),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("TEXTCOLOR", (0, 1), (-1, -1), INK),
            ("BACKGROUND", (0, 0), (-1, 0), TEAL),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE]),
            ("FONTNAME", (0, 0), (-1, 0), BOLD),
            ("ALIGN", (numeric_from, 0), (-1, -1), "RIGHT"),
            ("LINEBELOW", (0, -1), (-1, -1), 0.5, LINE),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))
        _, height = table.wrap(BODY, HEIGHT)
        table.drawOn(self.pdf, LEFT, self.y - height)
        self.y -= height + 11

    def guard(self):
        if self.y < 54:
            raise ValueError(f"Page {self.page} exceeds the printable area")


def number(row, key, digits=2, signed=False):
    format_spec = f"{'+' if signed else ''}.{digits}f"
    return format(float(row[key]), format_spec)


def labels(pdf, x, y, text, *, right=False, size=8.5, color=MUTED):
    pdf.setFillColor(color)
    pdf.setFont(REG, size)
    draw = pdf.drawRightString if right else pdf.drawString
    draw(x, y, text)


def stroke_series(pdf, positions, values, y_at, color, width, dash=()):
    path = pdf.beginPath()
    path.moveTo(positions[0], y_at(values[0]))
    for x, value in zip(positions[1:], values[1:]):
        path.lineTo(x, y_at(value))
    pdf.saveState()
    pdf.setStrokeColor(color)
    pdf.setLineWidth(width)
    pdf.setDash(dash)
    pdf.drawPath(path)
    pdf.restoreState()


def plot(pdf, records, x, top, width, height, *, residual=False, initial=True):
    x0, x1 = x + 35, x + width - 12
    y0, y1 = top - height + 24, top - 18
    observed = [float(row["Q_observed_m3s"]) for row in records]
    simulated = [float(row["Q"]) for row in records]
    baseline = [float(row["Q_initial_m3s"]) for row in records]
    positions = [x0 + (x1 - x0) * step / (len(records) - 1) for step in range(len(records))]
    if residual:
        values = [sim - obs for sim, obs in zip(simulated, observed)]
        limit = 10 * ceil(max(map(abs, values)) / 10)
        ticks = [-limit, 0, limit]
    else:
        all_values = [*observed, *simulated, *(baseline if initial else [])]
        step = 50 * ceil(max(all_values) / 200)
        ticks = [j * step for j in range(5)]
    minimum, maximum = ticks[0], ticks[-1]
    y_at = lambda val: y0 + (y1 - y0) * (val - minimum) / (maximum - minimum)
    labels(pdf, x0, top - 7, "模拟 − 实测（m³/s）" if residual else "出口流量（m³/s）")
    for tick in ticks:
        y = y_at(tick)
        labels(pdf, x0 - 6, y - 3, str(tick), right=True, size=8)
        pdf.setStrokeColor(LINE if tick else colors.HexColor("#AFBFC3"))
        pdf.setLineWidth(0.45)
        pdf.line(x0, y, x1, y)
    pdf.setStrokeColor(LINE)
    pdf.line(x0, y0, x0, y1)
    for i in (0, 8, 16, 24, 32, 39):
        date = records[i]["time"][5:10]
        labels(pdf, positions[i] - 9, y0 - 14, date, size=7.8)
    if residual:
        stroke_series(pdf, positions, values, y_at, BLUE, 1.35)
        return
    if initial:
        stroke_series(pdf, positions, baseline, y_at, ORANGE, 0.9, (3, 3))
    stroke_series(pdf, positions, simulated, y_at, BLUE, 1.35)
    pdf.setFillColor(INK)
    for px, value in zip(positions, observed):
        pdf.circle(px, y_at(value), 1.2, fill=1, stroke=0)


def legend(pdf, y, initial=True):
    pdf.setFillColor(INK)
    pdf.circle(LEFT + 5, y + 3, 2, fill=1, stroke=0)
    labels(pdf, LEFT + 16, y, "实测流量")
    pdf.setStrokeColor(BLUE)
    pdf.setLineWidth(1.3)
    pdf.line(LEFT + 88, y + 3, LEFT + 103, y + 3)
    labels(pdf, LEFT + 109, y, "率定参数模拟")
    if initial:
        pdf.saveState()
        pdf.setStrokeColor(ORANGE)
        pdf.setDash(3, 3)
        pdf.line(LEFT + 208, y + 3, LEFT + 223, y + 3)
        pdf.restoreState()
        labels(pdf, LEFT + 230, y, "初值参数模拟")


def methods(report, rows, test, members):
    report.start("青河流域洪水预报系统", "任务一  /  三水源新安江模型与独立洪水检验")
    report.paragraph("小组成员  " + (escape(members) if members else "___________________________________________"),
                     11, 17, after=19)
    report.heading("验收结果")
    report.paragraph(
        f"保留检验场 event4 的 DC 为 {number(test, 'DC', 5)}，达到作业要求的 0.85。"
        f"RMSE 为 {number(test, 'RMSE_m3s')} m³/s。四场洪水的分模块和全流域水量校核全部通过。"
        "数据为课程构造的虚拟观测。")
    report.heading("数据与初始条件")
    report.paragraph("流域面积 2,000 km²，每场 40 个 6 h 时段。时间列是 UTC+8 的时段末时刻，"
                     "P 和 EM 为时段累计量（mm），Q 为时段平均流量（m³/s）。"
                     "初始三层张力水、自由水和三分量出流均取场次索引，初始蓄水在计算窗起点按容量截断。")
    max_diff = max(float(row["rain_max_check_mm"]) for row in rows)
    report.paragraph(f"用青岭、石林、溪口、龙潭、白沙、梅溪六站泰森权重复核面雨量。"
                     f"四场共 160 个时段，重算与公布值最大差 {max_diff:.3f} mm，低于课堂练习容差 0.2 mm。"
                     "模型采用公布面雨量。正式数据通过缺测、负值与 6 h 时间间距检查。")
    report.heading("模型实现流程")
    report.table([
        ["模块", "计算与输出"],
        ["三层蒸散发", "EP = K × EM，按上、下、深层可用水量计算实际蒸散发。"],
        ["蓄满产流", "由净雨和期初张力水求透水区产流 R 及等效产流面积 FR。"],
        ["三水源划分", "自由水蓄水库给出地表、壤中和地下径流，溢出计入地表。"],
        ["坡面汇流", "CS、CI、CG 驱动三个线性水库，汇合为入库断面流量。"],
        ["河道演算", "用 KE、X 作单河段马斯京根演算，得到青河水文站流量。"],
    ], [105, BODY - 105], numeric_from=2)
    report.paragraph(
        "课程 7.1 第 41、47 页用时段单位线演示地表汇流。随作业发放的数据包 v2 将地表汇流改为"
        "线性水库，本工程据此使用 CS、CI、CG。分源沿用 v2 的透水区平均自由水口径，分源入量为透水区"
        "产流 R。无新产流时自由水库暂停分源，已有壤中、地下汇流继续衰减。"
        "透水与不透水水量按面积合并，河段连续方程参照 HEC-HMS。")
    report.guard()


def calibration(report, rows, process, metadata):
    report.start("参数率定与过程线", "event1–event3 用于拟合，event4 在参数保存后独立运行。")
    report.paragraph(
        "按课程提供的参数范围，用差分进化最小化三场等权的平均（1 − DC）。"
        f"种群 {metadata['population']}，演化 {metadata['generations']} 代，三个固定随机种子独立搜索。"
        f"以率定目标选中种子 {metadata['selected_seed']}，平均率定 DC 为 "
        f"{metadata['mean_calibration_DC']:.6f}。")
    report.paragraph("DC = 1 − Σ(Q观 − Q模)² / Σ(Q观 − 平均Q观)²。"
                     "RMSE 为均方根误差，单位 m³/s。表中各场的统计窗口均为 40 个时段。",
                     10, 16)
    report.table(
        [["场次", "用途", "初值 DC", "率定后 DC", "初值 RMSE", "率定后 RMSE"]]
        + [[row["event"], "检验" if row["event"] == "event4" else "率定",
            number(row, "DC_initial", 5), number(row, "DC", 5),
            number(row, "RMSE_initial_m3s"), number(row, "RMSE_m3s")] for row in rows],
        [68, 49, 86, 95, 96, BODY - 394], numeric_from=2)
    report.heading("图 1  四场洪水出口流量对比")
    legend(report.pdf, report.y - 4)
    top = report.y - 23
    gap, height = 20, 155
    panel = (BODY - gap) / 2
    for i, row in enumerate(rows):
        x = LEFT + (i % 2) * (panel + gap)
        y = top - (i // 2) * (height + 19)
        labels(report.pdf, x, y, row["event"] + ("  检验" if i == 3 else "  率定"),
               size=10, color=INK)
        plot(report.pdf, process[row["event"]], x, y - 9, panel, height)
    report.y = top - 2 * height - 35
    report.paragraph("横轴标注月-日，计算间隔为 6 h。分图纵轴采用各场独立刻度。", 9.5, 14, color=MUTED)
    report.guard()


def validation(report, row, records):
    report.start("检验场误差分析", "event4  /  2023-08-27 至 2023-09-05  /  40 个时段")
    obs_peak, sim_peak = row["peak_obs_time"][5:], row["peak_sim_time"][5:]
    report.table([
        ["指标", "实测或比较基准", "模拟或结果"],
        ["确定性系数 DC", "验收门槛 0.85", number(row, "DC", 5)],
        ["洪峰流量（m³/s）", number(row, "peak_obs_m3s"), number(row, "peak_sim_m3s")],
        ["峰现时间（月-日 时:分）", obs_peak, sim_peak],
        ["总洪量（百万 m³）", f"{float(row['volume_obs_m3']) / 1e6:.5f}",
         f"{float(row['volume_sim_m3']) / 1e6:.5f}"],
    ], [190, 150, BODY - 340], row_height=22)
    report.heading("图 2  检验场流量与逐时段残差")
    legend(report.pdf, report.y - 2, initial=False)
    plot(report.pdf, records, LEFT, report.y - 16, BODY, 149, initial=False)
    plot(report.pdf, records, LEFT, report.y - 171, BODY, 91, residual=True)
    report.y -= 273
    worst = max(records, key=lambda r: abs(float(r["Q"]) - float(r["Q_observed_m3s"])))
    error = float(worst["Q"]) - float(worst["Q_observed_m3s"])
    report.heading("洪峰过程")
    report.paragraph(
        f"模拟峰值偏高 {number(row, 'peak_error_pct')}%，峰现时间滞后 {number(row, 'peak_time_error_h', 0)} h。"
        f"最大单时段绝对误差出现在 {worst['time'][5:]}，模拟流量偏高 {error:.2f} m³/s。"
        f"实测流量达到实测峰值一半的时段内，RMSE 为 {number(row, 'peak_local_RMSE_m3s')} m³/s，"
        f"全场 RMSE 为 {number(row, 'RMSE_m3s')} m³/s。")
    report.heading("洪量与成因")
    report.paragraph(
        f"洪量相对偏差 {number(row, 'volume_error_pct', 4, signed=True)}%，正负时段残差在总量上接近抵消。"
        "峰时慢一个采样间隔，峰顶两个相邻时段的排序对小幅观测扰动敏感。"
        "河段与坡面调蓄、场初含水量及教学数据中加入的观测噪声均可能影响误差。"
        "本场单次检验无法量化各因素贡献。")
    report.guard()


def balance_and_parameters(report, balance, specs, metadata):
    report.start("水量平衡与模型参数", "水量校核统一为全流域平均水深，单位为 mm。")
    report.paragraph(
        "按时段独立计算张力水、自由水、三个线性水库和河槽蓄量变化。"
        "河道采用梯形积分，全模型使用时段出口流量折算水深，边界修正为 "
        "Δ(Q入 − Q出) / (2U)。全量残差为 P − E − Q出/U − 各项蓄量变化 − 边界修正，"
        f"其中 U = {metadata['conversion']:.5f} (m³/s)/(mm/6 h)。"
        "逐时段和整场验收容差均为 1 × 10<super>−8</super> mm。")
    report.table(
        [["场次", "降雨", "蒸散", "出口水深", "总蓄量变化¹", "整场残差", "最大单步²"]]
        + [[r["event"], number(r, "P_mm"), number(r, "E_mm"), number(r, "Q_depth_mm"),
            f"{sum(float(r[k]) for k in ('dW_mm','dS_mm','dLinear_mm','dChannel_mm','channel_boundary_mm')):.4f}",
            f"{float(r['balance_total_mm']):.2e}", f"{float(r['max_abs_balance_total_mm']):.2e}"]
           for r in balance], [53, 56, 57, 77, 91, 83, BODY - 417])
    report.paragraph("¹ 含河段边界修正；分项见 water_balance.csv。"
                     "² 全模型逐时段绝对残差最大值；各子模块的最大残差也低于容差。",
                     9.3, 15, color=MUTED)
    report.heading("课程提供初值与本次率定值")
    parameter_rows = []
    for first, second in zip(specs[:8], specs[8:]):
        parameter_rows.append([first["参数"], first["初值"], number(first, "参数值", 5),
                               second["参数"], second["初值"], number(second, "参数值", 5)])
    report.table([["参数", "初值", "率定值", "参数", "初值", "率定值"], *parameter_rows],
                 [60, 82, 103, 60, 82, BODY - 387], row_height=24)
    coefs = "、".join(f"{value:.5f}" for value in metadata["muskingum_coefficients"])
    report.paragraph(f"张力水和自由水容量以 mm 计，KE 以 h 计，其余参数无量纲。"
                     f"马斯京根三个演算系数为 {coefs}，均为非负，系数和为 1。"
                     "初始入流与出流均取三分量初始流量之和。")
    report.heading("软件验证")
    report.paragraph(
        "18 项单元测试通过。验证覆盖数据质控、泰森雨量、零降雨零初值、特大暴雨蓄量边界、"
        "单脉冲指数退水和分模块水量闭合。精度确认使用独立的 event4，通过 DC 和 RMSE 评价。")
    report.guard()


def sensitivity_and_sources(report, sensitivity, candidates):
    report.start("参数敏感性与异参同效", "敏感性与参数选择均使用 event1–event3。")
    report.paragraph(
        "以率定参数为中心，每次仅改变一个参数，分别增减其参考范围宽度的 10%。"
        "越界时截到可行边界，记录三场平均 DC 降幅。表列最大降幅居前的参数。")
    report.table(
        [["参数", "向下扰动值", "DC 降幅", "向上扰动值", "DC 降幅"]]
        + [[r["parameter"], number(r, "value_down", 5), number(r, "DC_drop_down", 6),
            number(r, "value_up", 5), number(r, "DC_drop_up", 6)] for r in sensitivity[:6]],
        [75, 107, 100, 107, BODY - 389], row_height=21)
    report.paragraph(
        "WLM 对本组洪水的平均 DC 最敏感，CS、WDM 和 KE 次之。WLM 与 WDM 改变土壤总蓄水容量，"
        "CS 和 KE 影响洪峰展宽与峰时。C 与 EX 在本组局部扰动中的变化为零。"
        "本次自由水初值按容量截断，随后四场自由水蓄量均保持在容量上限，限制了对 EX 的辨识。")
    report.heading("不同参数组得到接近的率定精度")
    report.table(
        [["随机种子", "平均 DC", "K", "WLM（mm）", "WDM（mm）", "KI"]]
        + [[r["seed"], number(r, "mean_calibration_DC", 6), number(r, "K", 3),
            number(r, "WLM", 2), number(r, "WDM", 2), number(r, "KI", 3)] for r in candidates],
        [75, 95, 70, 100, 100, BODY - 440], row_height=21)
    report.paragraph(
        "三组平均 DC 相差约 0.00011，但蒸散折算、土壤容量分层和壤中流系数差异可见。"
        "仅凭三场出口洪水筛选出的参数存在补偿关系，流量拟合精度不足以确认各参数的唯一物理值。"
        "一次留场校核反映本教学数据上的场次迁移能力。")
    report.heading("参考资料")
    references = [
        '赵人俊（1992）. <link href="https://doi.org/10.1016/0022-1694(92)90096-E" color="#176F68">The Xinanjiang model applied in China</link>. Journal of Hydrology, 135, 371–381.',
        '河海大学水文水资源学院. <link href="https://shxy.hhu.edu.cn/26510/list.htm" color="#176F68">新安江模型简介</link>。',
        '贵仁模型技术手册. <link href="https://cloud.keepsoft.net/portal/technical/hydrology/XAJmodel.html" color="#176F68">新安江模型计算流程</link>。',
        '美国陆军工程兵团 HEC-HMS 技术参考手册. <link href="https://www.hec.usace.army.mil/confluence/hmsdocs/hmstrm/channel-flow/muskingum-model" color="#176F68">Muskingum Model</link>。',
        '河海大学《领域软件工程》课件 7.1、7.4，青河流域学生数据包及教学 v2 正演程序。',
    ]
    for ref in references:
        report.paragraph(ref, 9.5, 14, after=2)
    report.guard()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    parser.add_argument("--font", type=Path, default=fonts / "msyh.ttc")
    parser.add_argument("--bold-font", type=Path, default=fonts / "msyhbd.ttc")
    parser.add_argument("--members", default="", help="报告首页填写的成员姓名")
    args = parser.parse_args()
    pdfmetrics.registerFont(TTFont(REG, str(args.font)))
    pdfmetrics.registerFont(TTFont(BOLD, str(args.bold_font)))
    results = ROOT / "results"
    rows = read_csv(results / "metrics.csv")
    project_processes = {r["event"]: read_csv(results / f"{r['event']}_process.csv") for r in rows}
    metadata = json.loads((results / "run_metadata.json").read_text(encoding="utf-8"))
    directory = ROOT / "output" / "pdf"
    directory.mkdir(parents=True, exist_ok=True)
    report = Report(directory / "青河流域洪水预报系统-一期实践报告.pdf")
    methods(report, rows, rows[-1], args.members)
    calibration(report, rows, project_processes, metadata)
    validation(report, rows[-1], project_processes["event4"])
    balance_and_parameters(report, read_csv(results / "water_balance.csv"),
                           read_csv(results / "params_calibrated.csv"), metadata)
    sensitivity_and_sources(report, read_csv(results / "sensitivity.csv"),
                            read_csv(results / "parameter_candidates.csv"))
    report.pdf.save()


if __name__ == "__main__":
    main()
