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

## 业务修复（采购入库、银行流水）
- ERP 采购入库预览不写入；正式导入先归档原始文件并以专用批次写入原始解析行（启用双库时 DB02），每张新入库单保留原件关联；同文件重试复用原始批次。业务记录、主库凭证引用和库存确认共享本次 DB01 事务，失败不得留下半完成的业务数据。已存原件及 DB02 孤立分块保留待对账，不自动删除。
- 银行新导入采用秒级交易时间、金额、流水号、本方账户、收支方向及币种组合计算版本化来源键，主体间隔离；原样保留来源行及原流水号。缺少完整字段提示人工核验；不完整记录发生旧流水号碰撞时阻止自动去重，要求补齐映射。历史未具备完整字段的同流水号提示人工核对，不自动改写历史记账记录。
- 银行同步串行化并尊重去重标记。历史流水来源键保持不变；已存在历史重复或错误数据需要单独预览、对账，不默认删除或重建。

## 原始凭证一致性巡检
- 系统所有者在“业务数据重建”页按批次检查。GET /api/v1/evidence/consistency/batches 使用递增批次 ID 分页，每次最多 5 批，检查文件哈希和大小、行数和顺序、源批次令牌、分块内容以及加工行与原始行的关联；发票专用双表以真实解析行比较，不把发票单据数误作原始行数。
- 单批超过 10,000 行或 30,000,000 字节时返回未确认或已发现异常，不标记通过。无法访问原件或原始库也不标记通过。巡检不写业务数据，不代替财务对账或全量生产验收。
- GET /api/v1/evidence/consistency/unreferenced-chunks 以分块 SHA-256 分页核对同批次引用，仅返回候选；DB02 先于 DB01 提交，正在进行的导入也可能产生暂时未引用分块。禁止把候选直接当作垃圾删除，未建立跨库原子快照。
- 原始行批量读取每组最多 8 个分块，保持内容校验与行号校验，减少跨区域 SQL 往返；原始凭证分类统计改为一次聚合查询。

## P0 部署与恢复保障（测试分支）
- Cloud Run 生产发布仍默认 Neon；未经显式切换核准不允许使用 Supabase。双库发布设置 DB_PROVIDER=supabase、RAW_DB_ENABLED=true、DUAL_DB_CUTOVER_APPROVED=true，以及两套不同的 SUPABASE_BUSINESS_PROJECT_REF、SUPABASE_RAW_PROJECT_REF。应用连接为 DATABASE_URL、RAW_DATABASE_URL；迁移连接为 DATABASE_MIGRATION_URL、RAW_MIGRATION_DATABASE_URL。应用与对应迁移 URL 必须指向同一项目、不同项目必须独立、必须要求 TLS，使用直连或 session pooler 5432；禁止连接参数覆盖目标。先验证全部目标，再迁移 DB02 和 DB01。切换前必须完成正式数据核验、备份恢复及停写窗口。CX23 采用相同项目引用及应用连接，部署前在受控发布环境使用 `python -m app.core.deployment_targets` 检查；迁移凭证不放在长期运行的容器中。现有 compose 已从 .env 读取两库应用连接，无须更换 compose 文件。
- CI 独立恢复演练在隔离 PostgreSQL 18 双库及本地对象目录生成银行、发票、ERP 入库样本；先备份 DB01，再备份 DB02 与原件，校验备份文件哈希，恢复到新建库，核对全部表记录指纹和原始批次的完整性。原模拟数据库与正式业务数据不互通。
- 正式备份命令从 backend 运行 `python -m app.ops.backup_dual --destination /path/to/existing/secure-backups`，须预先配置专用只读 BACKUP_DB01_URL、BACKUP_DB02_URL，以及 R2_BACKUP_ACCESS_KEY_ID、R2_BACKUP_SECRET_ACCESS_KEY、BACKUP_EXPECTED_R2_BUCKET、BACKUP_EXPECTED_R2_ENDPOINT 和上述生产目标信息。需要匹配 PostgreSQL 版本的 pg_dump。仅备份应用 public schema 及原始库 workos_evidence schema，R2 对象按内容哈希逐一校验。写入新目录，失败保留未完成目录，不覆盖或删除旧备份。只在原始库/R2 不可变、无删除窗口内运行；先备份 DB01 后原始库和原件，不等同跨库原子快照。恢复必须另在隔离环境验证；manifest 不会声称正式恢复通过。
- 实际正式备份、定时任务、加密离机备份与 RPO 60 分钟/RTO 4 小时验收尚未执行；备份目录存储须限制权限并采用加密磁盘。供应商账户、全局角色、授权及非应用 schema 的单独恢复预案仍需确认。未验证正式源数据前不允许启用正式双库写入。
- 双库发布在迁移后、部署前，从实际应用连接执行权限预检：DB01 关键业务表需要读写权限；DB02 私有 schema 需要 USAGE、原始分块表需要 SELECT/INSERT，并禁止 UPDATE/DELETE/TRUNCATE 及 schema CREATE。使用迁移管理员作原始库应用账号会被拒绝；应提前建立专用 append-only 角色并授权。正式账号权限及实际连接尚未验证。
