# 双 Supabase 实施方案（阶段一，未上线）

目标架构以 01-ARCHITECTURE.md §5 为准。DB01 保持业务及财务原子事务；DB02 通过独立 PostgreSQL 连接池及私有 schema 保存完整原始行 JSONB 分块；R2 保留原始文件字节。此前仅 R2 保存原始解析行的试验分支不合并。

## 配置与迁移（先本地隔离）
- DB01: DATABASE_URL；DB02: RAW_DATABASE_URL；APP_ENV=test 时只使用 RAW_TEST_DATABASE_URL（必须为 workos_raw_test）。默认 RAW_DB_ENABLED=false；单库历史行仍可读取。
- 两个独立 Alembic 链：在 backend 内执行 `python -m alembic upgrade head` 和 `python -m alembic -c alembic-evidence.ini upgrade head`。后者只连接经过独立目标校验的 DB02，创建私有原始库 schema，不允许破坏性 downgrade。
- Supabase 两个项目相同区域；DB02 的应用账户在独立 schema 仅需 SELECT/INSERT，迁移账户另行管理。不得将 schema 暴露给公开 API 或泄露连接密钥。
- 原始文件仍写入 R2；DB02 按内容 SHA-256 幂等写入并回读验证，成功提交后 DB01 才能保存引用。若 DB01 提交失败，保留 DB02 已归档块，不自动删除。以批次码、原件哈希、批次 ID、行号及内容哈希校验。原始行和文件对不一致时阻止确认/重建。
- 业务库保留原 ID 与原有内部外键，不使用跨库 JOIN/FK。
- 历史批次默认不迁移。archive_admin 只进行指定批次的预览，备份和完整核验后才可显式 --apply。--restore --apply 恢复 DB01 内联行而不删除 DB02 归档。
- 发票专用导入及银行流水映射已保存业务库展示投影，归档历史批次时同时回填；未回填的单库历史记录保持兼容读取。投影仅为列表展示，不取代原始凭证。下一阶段：补齐全部历史记录投影覆盖和容量实测、跨库孤立引用对账、权限检查、备份一致性测试及线上性能测试。未完成前不得启用正式环境双库开关。

## 容量预警（开发测试分支）
- 01/02 各自设置 DB_CAPACITY_MB 和 RAW_DB_CAPACITY_MB（默认 500 十进制 MB），以 pg_database_size 的观测值衡量内部预算，非供应商账单。70% 提醒、80% 预警、90% 紧急告警，不自动删除或阻断业务。原始库未配置/测量失败必须显示未知而非 0%。
- 经营驾驶舱随现有 30 秒监控更新；owner 活跃页面每 5 分钟检测异常，并在顶部提醒。页面关闭不发送外部通知，服务器端定时预警/通知渠道待单独配置。
- 空间不足：先清理可重建缓存或优化重复字段、索引与历史投影（经备份与验收）；原始数据保留，确需分期归档或扩容必须先确认分库策略、稳定引用、恢复验证并遵循服务额度。
