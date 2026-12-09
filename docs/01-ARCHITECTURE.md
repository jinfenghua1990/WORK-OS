# Work-OS 2.0 系统架构冻结规范

> 状态：**阶段 0 冻结基线**（Clean-room Rebuild，不继承旧 Work-OS 的 `server.py`、SQLite 兼容层及 Schema 1～68 迁移历史）。

## 1. 定位与边界

Work-OS 2.0 是集团级多业务财务与经营管理模块化单体平台：
- **对内唯一财务权威**：统一管理经营主体、会计科目、双分录凭证、应收应付子账、银行流水、进销项发票、个人垫付报销、电商税务对账与期间关账。
- **自有经营模块**：咖啡进销存（纯 V2 口径）与展会项目管理。
- **外部系统边界**：
  - `ALSVID-OS` 保持独立数据库，阶段 1 仅预留接口规范，**阶段 7** 正式以受控 API 对接业务事件与财务核销结果，绝不跨库 JOIN。
  - `HHZ-FX`、`HHZ-SH`、`HHZ-HX` 继续独立运行，不并入 Work-OS 2.0 代码库。

---

## 2. 技术基线（锁定）

| 层级 | 最终选择 | 本机过渡说明 |
| :--- | :--- | :--- |
| 前端框架 | React 19 + TypeScript + Vite | 原生对接 |
| 前端路由 | React Router v7 | 原生对接 |
| 数据请求 | TanStack Query v5 | 原生对接 |
| UI 组件库 | Ant Design v5 | 原生对接 |
| 后端框架 | Python 3.12 + FastAPI | 本机运行 Python 3.11.9（`>=3.11` 兼容），Docker 生产镜像使用 Python 3.12 |
| 数据验证 | Pydantic v2 + pydantic-settings | 严格拒绝 `float`，十进制字符串传输 |
| ORM / 迁移 | SQLAlchemy 2 + Alembic（全新 `0001` 基线）+ psycopg3 | 不继承任何旧 Alembic 或裸 SQL 迁移 |
| 数据库 | PostgreSQL 18 | 本机使用独立便携 PG 17.4（`127.0.0.1:5439`）空库过渡，严禁 SQLite |
| 对象存储 | Cloudflare R2 | 通过 `StorageBackend` 抽象：本机开发走 `local` 目录，上线仅切换 `.env` 至 `r2` |
| 自动化测试 | Pytest + Playwright | 隔离测试库 `workos_v2_test` |
| 容器部署 | Docker（单端口统一对外 `8082`） | 本机并行开发临时使用 `8380`，避免与占用 `8082` 的旧系统冲突 |

---

## 3. 六层单向依赖架构

```text
L6 经营分析层 (analytics)  ──▶ 公司总览 / 项目利润 / 财务报表 / 库存分析
        │
L5 项目及外部业务 (projects) ──▶ 展会项目 / 样品追踪 / ALSVID 外部契约(阶段7)
        │
L4 经营业务层 (coffee)       ──▶ 货品 / 耗材配方 / 采购 / 到货 / FIFO / 盘点 / 销售台账
        │
L3 财务业务层 (treasury)     ──▶ 银行流水 / 进销项发票 / 费用分摊 / 个人垫付 / 电商税务
        │
L2 财务基础引擎 (ledger)     ──▶ 会计科目 / 借贷凭证 / AR-AP子账 / 核销 / 汇兑 / 期间关账 / 双人审批
        │
L1 系统基础层 (foundation + evidence) ──▶ 认证 / RBAC / 审计 / 主数据 / R2原件中心 / 六段式导入管道
```

### 架构硬约束（代码审查门禁）
1. **严格单向调用**：只允许上层依赖下层公开 Service 接口，禁止循环依赖或跨层直接读写底层表。
2. **禁止绕过 L2 记账**：L3/L4/L5 不得直接 `INSERT/UPDATE` `journal_entries`、`journal_lines`、`subledger_items` 或 `subledger_settlements`，必须统一调用 L2 `PostingService` / `SubledgerService`。
3. **同一事务原子提交**：业务单据状态确认、库存流水、会计凭证与审批记录必须在同一个数据库事务内提交或回滚。
4. **模块化单体目录**：
   - 后端：`backend/app/core/`（基础设施）+ `backend/app/modules/{foundation,evidence,ledger,treasury,coffee,projects,analytics}/`（各域独立 `models.py`、`schemas.py`、`service.py`、`router.py`）。
   - 前端：`frontend/src/app/`（壳与路由）+ `frontend/src/shared/`（API/精度工具/通用原件上传与六段式导入向导）+ `frontend/src/modules/`（按业务域拆页面与组件）。

---

## 4. 本机开发向云端/NAS 迁移路径

本机阶段完全不依赖 GitHub、Neon 或 R2 即可完成逐阶段验收；后续上线迁移仅需：
1. 在 Neon 新建独立 Project（PostgreSQL 18）与 `prod`/`dev` 分支，**保持空库起账**，不连接任何旧 Schema 68 库。
2. 在 Cloudflare R2 新建独立 Bucket（如 `work-os-v2`）并配置最小权限 Token。
3. 新建独立 GitHub 私有仓库推送本地 `main`，启用 GitHub Actions（Pytest + PG18 迁移测试 + Playwright + Docker 镜像构建）。
4. 修改目标环境 `.env`（`APP_PORT=8082`、`DATABASE_URL`、`STORAGE_BACKEND=r2`、`R2_*`），执行 `alembic upgrade head` 后即可通过 `docker/docker-compose.yml` 部署。**零业务代码改动。**
