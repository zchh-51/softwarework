# 青河流域洪水预报系统

二期复用 [一期新安江引擎](qinghe-phase1/README.md)，在本机提供数据入库、质控、一键及定时起报、过程线、参数版本管理、签发和回放。数据来自课程的虚拟青河流域。

## 启动和演示

打开 Docker Desktop，在仓库根目录运行：

```powershell
docker compose up --build -d --wait
```

打开 [预报工作台](http://127.0.0.1:8000/)。在首页点 **导入四场示例数据**，选择 `event4` 和 **一期率定** 方案，再点 **开始预报**，即可查看模拟与实测过程线。数据质控、方案和预报历史也可在顶部标签页操作。调试 API 时可用 [Swagger](http://127.0.0.1:8000/docs)。如果端口 8000 被占用，在同一个 PowerShell 里设置 `$env:QINGHE_PORT = "8001"` 后再启动。

从仓库根目录用系统 Python（或项目虚拟环境）执行完整演示：

```powershell
.\qinghe-phase1\.venv\Scripts\python.exe scripts/demo_phase2.py
```

验收流程为导入四场数据、建立并切换方案版本、手动模拟 event4、查询并签发结果、回放，以及创建定时任务并验证它沿用排程时锁定的方案。脚本会在数据库中添加演示记录。端口变更时加 `--base http://127.0.0.1:8001`。

手动验收可依次使用以下接口。响应里的 `id` 用于后续调用，方案和数据批次编号按实际响应填写。

| 操作 | 接口 |
|---|---|
| 导入数据包 | `POST /imports/demo`，查看 `GET /imports/{id}` 内的质控标记 |
| 选择一期率定方案 | `GET /schemes`，需要切换时用 `POST /schemes/{id}/activate` |
| 一键起报 | `POST /forecasts`，提交 `{"import_id": 4}`，采用当前默认方案 |
| 查询和看图 | `GET /forecasts?event_id=event4` 和 `GET /forecasts/{id}/chart.svg` |
| 签发、回放 | `POST /forecasts/{id}/publish` 和 `POST /forecasts/{id}/replay` |
| 定时和留痕 | `POST /schedules`，填入 `import_id` 和带时区的 `due_at`，随后查询 `GET /schedules/{id}` 或 `GET /audit` |

## 本机 Python 开发

在根目录中选用自己的 Python 3.12 环境，例如已有的 `qinghe-phase1/.venv`：

```powershell
$py = ".\qinghe-phase1\.venv\Scripts\python.exe"
& $py -m pip install -r requirements-phase2.txt "httpx>=0.27,<1"
& $py -m unittest discover -s tests_phase2 -v
& $py -m uvicorn qinghe_phase2.api:app --host 127.0.0.1 --port 8000
```

本机 Python 默认写入 `.qinghe-data/qinghe.db`。容器用独立的 Docker 命名卷保存 SQLite。停止容器用 `docker compose down`。

## 交付材料

- [需求说明 SRS](docs/SRS.md)
- [OpenAPI 文件](docs/openapi.json) 和服务自身的 `/openapi.json`
- [运维手册](docs/operations.md)
- [测试报告](docs/test-report.md) 和 [黄金基线](tests_phase2/golden.json)
- [GitHub Actions CI](.github/workflows/phase2.yml)
