# Work-OS 2.0 外部系统受控对接契约规范（阶段 1 预留 · 阶段 7 启用）

> **边界原则**：阶段 1 仅冻结外部接口契约规范，**不签发外部 Token、不开放跨库直连**。正式接口实现与 `external_sync_events` 建表将在**阶段 7（L5 ALSVID 对接）**启用。

## 1. 适用范围与隔离红线
- **受控对接系统**：`ALSVID-OS`（自行车项目独立系统）。
- **完全独立系统**：`HHZ-FX`、`HHZ-SH`、`HHZ-HX` 继续独立运行，不并入 Work-OS 2.0 代码库或数据库。
- **严禁跨库 SQL / JOIN**：Work-OS 2.0 与 `ALSVID-OS` 保持各自独立的 PostgreSQL 实例与 R2 桶，一切数据交互仅通过受控 HTTPS JSON API 完成。

## 2. 鉴权与幂等规范（阶段 7 落地）
1. **Scoped Service Token + HMAC-SHA256 签名**：
   - 请求头强制携带 `X-WorkOS-Client`、`X-WorkOS-Timestamp`（5 分钟防重放窗口）、`X-WorkOS-Signature`（对 `METHOD + PATH + TIMESTAMP + SHA256(BODY)` 计算 HMAC）。
   - 外部 Token 仅限最小作用域（`external:alsvid:write_events`, `external:alsvid:read_settlements`），严禁访问内部管理、总账手工修改或原件删除接口。
2. **强制幂等键（Idempotency）**：
   - 所有写入事件必须携带 `Idempotency-Key`（对应库内唯一约束 `(source_system, source_key)`）。
   - 重复投递相同载荷返回原结果（HTTP 200），载荷冲突返回 `409 IDEMPOTENCY_CONFLICT`。
3. **十进制字符串精度约定**：
   - 全部金额、单价、汇率、数量必须使用十进制字符串传输，严禁 JSON 浮点误差。

## 3. 预留接口清单（阶段 7 启用）
- `POST /api/v1/projects/alsvid/events`：推送确认发货/联营结算/退款财务事件，落库 `external_sync_events` 并经 L2 `PostingService` 原子记账。
- `GET /api/v1/projects/alsvid/settlements/{source_key}`：回查 Work-OS 2.0 中对应事件的核销状态、凭证号与已回款金额。
