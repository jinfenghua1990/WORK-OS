# work-os

本地测试环境使用 `work-os`、本地 PostgreSQL 和本地文件存储。历史正式部署配置为 Cloud Run `work-os-production` + Neon `WORK-OS-Production` + R2 `work-os-production`；此处仅记录旧配置，不代表最新运行状态已经核实。

全新构建的多业务经营与集团财务一体化平台（Clean-room Rebuild）。

**已确认的后续架构：** Google Cloud Run（正式程序运行，东京优先）+ Supabase 东京双库（Business / Originals）+ Cloudflare R2（原件）。Windows 本机开发测试优先，GitHub 管理版本及规范，群晖 NAS 用于备份；Neon 暂停使用。双库迁移、正式切换与全链路验收仍需实际验证。详见[双库冻结规范](docs/01-ARCHITECTURE.md#5-双-supabase-数据库架构2026-12-13-冻结后续开发强制遵守)及[正式基础设施组合](docs/01-ARCHITECTURE.md#6-正式基础设施组合2026-12-14-确认)。

## 关键文档
- [开发执行规则](AGENTS.md)
- [01-系统架构冻结规范](docs/01-ARCHITECTURE.md)
- [02-数据库设计冻结规范](docs/02-DATABASE-DESIGN.md)
- [03-业务与财务核心规则](docs/03-BUSINESS-RULES.md)
- [04-阶段开发与验收路线](docs/04-ROADMAP.md)
- [财务原始凭证与银行流水页面规范](docs/PATCH-03-10-IMPLEMENTATION.md#财务原始凭证与银行流水页面展示规范新增冻结要求)
- [原始凭证统一上传与 R2 归档规范](docs/05-ORIGINAL-EVIDENCE-UPLOAD-CENTER.md)

## 本机并行开发说明
- 本机独立 PostgreSQL 监听 `127.0.0.1:5439`（数据库 `workos_v2` / `workos_v2_test`），不接触任何旧数据库。
- 本机开发与本地 Docker 对外使用端口 `8380`。正式 Cloud Run 容器监听 `PORT`，默认 `8080`。
- 对象存储使用 `StorageBackend` 抽象层，本机默认写入 `.local/storage`，上线切换 `.env` 即可对接 Cloudflare R2。

## 常用脚本
- 初始化/启动本机 PG 5439：`powershell -ExecutionPolicy Bypass -File scripts/pg-init.ps1`
- 停止本机 PG 5439：`powershell -ExecutionPolicy Bypass -File scripts/pg-stop.ps1`
- 启动后端开发服务：`powershell -ExecutionPolicy Bypass -File scripts/dev-start.ps1`
