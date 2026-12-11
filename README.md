# work-os

统一项目名：`work-os`。Docker Compose 项目、服务和容器使用 `work-os`；如部署到 Google Cloud Run，使用 Cloud Run 服务名 `work-os`。现有数据库名、目录、端口和版本号不是部署服务名，不随此命名调整。

全新构建的多业务经营与集团财务一体化平台（Clean-room Rebuild）。

## 关键文档
- [01-系统架构冻结规范](docs/01-ARCHITECTURE.md)
- [02-数据库设计冻结规范](docs/02-DATABASE-DESIGN.md)
- [03-业务与财务核心规则](docs/03-BUSINESS-RULES.md)
- [04-阶段开发与验收路线](docs/04-ROADMAP.md)
- [财务原始凭证与银行流水页面规范](docs/PATCH-03-10-IMPLEMENTATION.md#财务原始凭证与银行流水页面展示规范新增冻结要求)

## 本机并行开发说明
- 本机独立 PostgreSQL 监听 `127.0.0.1:5439`（数据库 `workos_v2` / `workos_v2_test`），不接触任何旧数据库。
- 本机开发与 Docker 正式部署统一对外端口 `8380`（与旧系统 `8082` 彻底隔离无冲突）。
- 对象存储使用 `StorageBackend` 抽象层，本机默认写入 `.local/storage`，上线切换 `.env` 即可对接 Cloudflare R2。

## 常用脚本
- 初始化/启动本机 PG 5439：`powershell -ExecutionPolicy Bypass -File scripts/pg-init.ps1`
- 停止本机 PG 5439：`powershell -ExecutionPolicy Bypass -File scripts/pg-stop.ps1`
- 启动后端开发服务：`powershell -ExecutionPolicy Bypass -File scripts/dev-start.ps1`
