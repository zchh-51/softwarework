# 二期运维手册

## 安装和启动

Windows 开发机启动 Docker Desktop 并确认 Linux 引擎可用。进入仓库根目录：

```powershell
docker compose version
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps
```

打开 [预报工作台](http://127.0.0.1:8000/) 开始操作，用 [健康接口](http://127.0.0.1:8000/health) 检查 SQLite 就绪。Swagger 位于 `/docs`，过程线也可单独打开 `/forecasts/{id}/chart.svg`。端口可通过环境变量 `QINGHE_PORT` 配置，默认 8000，仅绑定同机回环地址。

## 日志、重启和持久化

```powershell
docker compose logs --tail 100 forecast
docker compose restart forecast
docker compose down
```

记录存放在 Compose 的 `records` 命名卷，文件为 `/var/lib/qinghe/qinghe.db`。停止、重启和重建镜像均可沿用这个卷。授课演示保持 Compose 项目名一致，项目名改变会对应另一个卷。

在线备份使用 SQLite 自带的备份接口。下列 PowerShell 命令会先在容器临时目录生成一致性备份，再拷到本地仓库外的指定路径：

```powershell
docker compose exec forecast python -c "import sqlite3; a=sqlite3.connect('/var/lib/qinghe/qinghe.db'); b=sqlite3.connect('/tmp/qinghe-backup.db'); a.backup(b); b.close(); a.close()"
docker compose cp forecast:/tmp/qinghe-backup.db D:\qinghe-backup.db
```

本机开发模式可设置 `QINGHE_DB` 为单独的 SQLite 文件路径。该模式的数据库和容器里的命名卷各自独立。

## 排查

| 现象 | 定位与处理 |
|---|---|
| Docker 客户端连接失败 | 打开 Docker Desktop，等 Linux 引擎启动后查看 `docker version` 的 **Server**。当前终端找不到 Docker 时重新打开终端。 |
| 服务未通过健康检查 | 查看 `docker compose ps` 和容器日志。检查端口冲突、镜像构建及 SQLite 可写性。 |
| 导入成功但起报返回 409 | 查 `GET /imports/{id}` 的 `quality.flags`，修复阻断项并以新批次重新导入。 |
| 定时任务待执行或失败 | 查 `GET /schedules/{id}`，核对 `due_at` 与时区，查看 `/audit?entity=schedule&entity_id={id}`。 |
| 回放提示引擎版本不一致 | 用对应提交版本的项目构建镜像并访问同一测试卷中的备份，审计记录含原引擎版本标识。 |
