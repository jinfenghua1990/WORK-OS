# work-os

Windows 本机运行与 Cloud Run 使用同一套正式云端数据：Supabase 指定单库（项目 ref `wmfdbjlugftvftketftp`，业务表与原始解析行同库）和 Cloudflare R2（原件）。没有本机业务数据库、离线录单或联网同步账套。

全新构建的多业务经营与集团财务一体化平台（Clean-room Rebuild）。

**当前正式架构：** Google Cloud Run（正式程序运行）+ Supabase 单库 `wmfdbjlugftvftketftp` + Cloudflare R2（原件）。目标由 `backend/app/core/deployment_targets.py` 强制校验，配置模板见 `.env.example`。Windows 本机开发测试优先，GitHub 管理版本及规范，群晖 NAS 用于备份；Neon 与旧 Supabase 双库（Business / Originals）已停用，仅保留用于历史数据维护，未经授权不得删除。历史双库规范见[双库冻结规范](docs/01-ARCHITECTURE.md#5-双-supabase-数据库架构2026-12-13-冻结后续开发强制遵守)及[正式基础设施组合](docs/01-ARCHITECTURE.md#6-正式基础设施组合2026-12-14-确认)。

## 关键文档
- [开发执行规则](AGENTS.md)
- [01-系统架构冻结规范](docs/01-ARCHITECTURE.md)
- [02-数据库设计冻结规范](docs/02-DATABASE-DESIGN.md)
- [03-业务与财务核心规则](docs/03-BUSINESS-RULES.md)
- [04-阶段开发与验收路线](docs/04-ROADMAP.md)
- [财务原始凭证与银行流水页面规范](docs/PATCH-03-10-IMPLEMENTATION.md#财务原始凭证与银行流水页面展示规范新增冻结要求)

## 本机运行与开发
- 本机只运行程序，端口 `8086`；正式 Cloud Run 容器监听 `PORT`，默认 `8080`。
- 按 `.env.example` 配置正式 Supabase 单库及 R2 的运行账号；不提交密钥，不使用迁移管理员账号。
- 启动不创建本地数据库、不执行数据库迁移。正式迁移由受控发布流程执行。
- 自动化测试仅使用 CI 临时隔离数据库和测试文件，不接触正式业务，不是第二套账。

## 常用脚本
- 启动本机程序：`powershell -ExecutionPolicy Bypass -File scripts/dev-start.ps1`
- 本机唯一服务入口为 `scripts/run_8086_service.pyw`（登录计划任务 `WorkOS-8086-Backend` 每 5 分钟调用，内置单实例守卫与日志轮转）；其余启动/守护脚本均委托它，不直接绑定端口。依赖未变化时 `build-frontend.ps1` 会跳过 `npm ci`，需要强制重装可加 `-ForceInstall` 或设 `WORK_OS_FORCE_NPM_CI=1`。
