# 青河流域洪水预报系统 · 一期

一期实现三水源新安江模型、历史洪水率定、独立检验和水量平衡校核。数据为虚拟教学数据，流域面积 2,000 km²，时段长 6 h。实践报告位于 `output/pdf/青河流域洪水预报系统-一期实践报告.pdf`

## 复现

在本目录运行以下命令，需要 Python 3.10 或更新版本。

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python phase1.py
```

已有 `results/` 可直接用于复核。若要重新生成 PDF，安装 `reportlab`，再运行 `python make_report.py`。用 `--members "姓名1、姓名2"` 填写首页成员。脚本默认使用 Windows 自带的微软雅黑，也可用 `--font`、`--bold-font` 传入其他支持中文的 TrueType 字体。

## 模型和输出

- `data_validator.py` 使用课程包的质控逻辑检查缺测、负值和 6 h 时间顺序。`phase1.py` 还检查有限数值、时间边界及六站泰森加权雨量。模型使用 CSV 中公布的面雨量，六站重算差值逐时段导出。
- 按课程 7.4 第 54 页，时间戳为 UTC+8 的时段末时刻，P、EM 是 6 h 累计水深，Q 是 6 h 平均流量。六站加权雨量与公布值的逐时段差值按第 61 页的 0.2 mm 容差核对。
- `xaj_model.py` 完成三层蒸散、蓄满产流、自由水划分、线性水库汇流、马斯京根演算及水量账。自由水采用教学 v2 的透水区平均口径，透水区水深乘以 `1 - IM` 后才与不透水径流合并。
- 课程 7.1 第 41、47 页用时段单位线演示地表汇流。随作业发布的 v2 数据包把地表汇流改为线性水库（参数 CS），壤中流、地下径流分别沿用 CI、CG，三路合并后演算至青河水文站。本工程使用数据包 v2 的汇流与分源约定。
- `phase1.py` 仅用 event1–event3 的实测流量优化参数，选定并保存参数后才加载 event4。马斯京根演算系数在搜索范围内保持非负，初始分量出流按索引，初始河道入流和出流均取分量初值之和。
- `results/event*_process.csv` 有对比流量、降雨、三水源及各级水量平衡残差。流量列 `Q`、`Q_in`、`QS`、`QI`、`QG` 均为 m³/s。`dChannel_mm` 为河槽物理蓄量变化，`channel_boundary_mm` 用于统一坡面矩形积分与河段梯形积分的边界口径。
- `results/metrics.csv` 有率定前后 DC/RMSE、洪峰、峰现时间及洪量。`water_balance.csv` 有分模块与全流域校核。`params_calibrated.csv`、`parameter_candidates.csv`、`sensitivity.csv` 和 `run_metadata.json` 提供完整参数和实验设置。

## 资料

- 河海大学《软件工程》课程配套《青河流域数据包（学生版）》与正向模拟程序 v2（用户提供）。
- 赵人俊，*The Xinanjiang model applied in China*，Journal of Hydrology，135，371–381，1992。[原论文](https://doi.org/10.1016/0022-1694(92)90096-E)
- 河海大学水文水资源学院。[新安江模型简介](https://shxy.hhu.edu.cn/26510/list.htm)
- 贵仁模型技术手册。[新安江三水源模型计算流程](https://cloud.keepsoft.net/portal/technical/hydrology/XAJmodel.html)
- 美国陆军工程兵团 HEC-HMS 技术参考手册。[Muskingum Model](https://www.hec.usace.army.mil/confluence/hmsdocs/hmstrm/channel-flow/muskingum-model)
