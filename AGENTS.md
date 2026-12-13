# WORK-OS 开发规范

所有后续开发必须遵守 [系统架构冻结规范 §5：双 Supabase 数据库架构](docs/01-ARCHITECTURE.md#5-双-supabase-数据库架构2026-12-13-冻结后续开发强制遵守)、[数据库设计](docs/02-DATABASE-DESIGN.md) 和 [业务与财务核心规则](docs/03-BUSINESS-RULES.md)。

- 正式项目绑定必须按架构规范 §5 的项目 ID 校验：Business = `moltgkfigzzpnpcbhmxt`（WORK-OS-Production-Business）；Originals = `zkklsljbsnxxdjaydbxt`（WORK-OS-Production-Originals）。禁止混用或使用此前绑定的 Supabase 项目；不得擅自删除旧库。
- 统一数据流向：R2 原件 → Originals 完整原始解析行 → Business 标准化及核算结果 → WORK-OS 界面。由后端服务按需访问，日常业务查询不串行读取三层；原始明细核验/重算读取 Originals，原件查看/下载读取 R2。分别监控两库容量，保持 R2 配置，不迁移附件到 Supabase Storage，不提交任何连接凭证。
- 两个东京 Supabase 项目必须分别承担业务加工（01）与完整原始解析行（02）；R2 只承担完整原文件及附件等对象存储，Neon 暂停使用，不是目标运行依赖，旧库暂不删除。
- 日常业务只优先查询业务库；原始凭证核验与重建按需读取原始库。原始文件、原始行不可覆盖或随业务删除；保留 ID、来源、批次、校验信息。
- 禁止跨库 SQL JOIN 或外键；通过后端稳定引用、幂等处理和一致性校验关联。业务与财务记账在业务库内维持原子事务。
- 先本地隔离开发与测试，正式迁移须备份、核验、可恢复，并确认切换条件；不得因改造擅自清除正式业务或原始数据。
- 双库设计是已确认的目标，不是当前线上状态。不得把未完成的连接、迁移、部署或测试描述为已完成。涉及目标架构与历史单库规范不一致时，以系统架构规范 §5、§6 为准。

- 正式基础设施遵循 [系统架构规范 §6](docs/01-ARCHITECTURE.md#6-正式基础设施组合2026-12-14-确认)：Google Cloud Run 运行 WORK-OS 前后端及 API（东京区域优先，须实测）；Supabase 东京双库 + R2 为数据层。Windows 本机开发测试优先，GitHub 负责版本与规范，群晖 NAS 用于备份及可选恢复，CX23 优先运行 ALSVID，不默认部署 WORK-OS。不得擅自新增服务、切换正式配置或删除旧库。
- 系统「系统架构」页面须同步展示上述运行拓扑、数据流及容量预警规划，明确区分目标架构和已实测状态。
