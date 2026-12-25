# 双数据库运维：备份、容量预测与独立监控

## 配置及上线边界

本功能不自动迁移正式数据、不启用定时任务、不增加付费服务。先在隔离环境通过迁移 0037、测试与恢复演练，之后由运维确认双库切换、凭证及挂载盘。Cloud Run 和 CX23 不同时运行定时器；由 CX23 独立运行，即使网页不可用仍可检查。

- 业务库 DB01：迁移账号创建 ops_capacity_samples。应用账号只需 SELECT 该表；监控专用账号只需 CONNECT、schema USAGE 和该表 SELECT、INSERT（不要授予业务表写权限）。
- 原始库 DB02：监控账号仅需 CONNECT 以查询当前数据库大小。两数据库独立凭证，TLS，使用 direct/session 连接。
- 容量按配置的 500 MB（十进制）预算；70/80/90% 分级，实际平台配额以控制台为准。容量历史每天 UTC 首次有效测量入库，近 30 天至少 4 个样本且跨度不少于 7 天、最近样本不超过 48 小时才估算。非增长、失效、数据不足不提供满库日期。换项目不复用旧曲线。
- 原始库停用（`RAW_DB_ENABLED=false`）时不测量、不预测：即使环境里仍残留 `RAW_DATABASE_URL`，应用与监控都不再连接该库，状态显示为「尚未配置」而非「测量失败」。停用库不是故障，不得因此产生常驻误报。
- 每 15 分钟检查两个入口、两库、预测 14 天以内、备份是否超过 60 分钟、磁盘空间；异常首次、升级或 6 小时复发才通知，恢复时另发；发送失败不标为已通知。未配置 webhook 仅写本地日志，不代表外部告警已启用。
- 每小时备份 DB01、DB02、R2 原件；独立备份角色只读，文件以 SHA-256 和大小验证，已验证不可变文件可硬链接复用；每次保留新的数据库快照和完整原件索引。第二份备份在不同挂载文件系统上校验后完成。不同挂载不等于异地，必须实际配置独立、加密的异地存储。不得在备份过程中删除原件；不是跨三存储的原子快照。
- 不自动删除旧备份或不完整目录；定期检查备份磁盘并制定留存策略。RPO 60 分钟为目标而非保证，遇到超时或镜像中断必须告警；RTO 4 小时需实测恢复。manifest 完成仅代表已捕获，非已恢复。

## CX23 部署（尚未启用）

先备妥 /opt/work-os/backend、对应 .venv、与服务端 PostgreSQL 版本兼容的 pg_dump、专用 workos-ops 用户、root 0600 的 /etc/work-os/ops.env（参照 deploy/systemd/ops.env.example）。准备可写主备份目录 /srv/workos-backup 和真实独立远程挂载 /mnt/workos-disaster-backup，监控账户及明确获准的 webhook 接收地址。仅在迁移与权限检查、测试、备份恢复及切换批准后设置 OPS_MONITOR_ENABLED=true。

安装 deploy/systemd 两组 service/timer 到 /etc/systemd/system；systemctl daemon-reload 后先单独启动 service，检查日志、manifest、独立副本及告警接收，再 systemctl enable --now workos-backup.timer workos-monitor.timer。没有正式执行这些命令时不得声称定时器正在运行。
