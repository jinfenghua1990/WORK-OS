# Work-OS 2.0 数据库设计冻结规范

> 原则：**全新 PostgreSQL 空库起步，从 `0001` 基线迁移开始，绝不迁入旧库历史表或旧迁移链。**

> **双库目标补充（2026-12-13）：** 物理部署及表职责遵循 [系统架构第 5 节](01-ARCHITECTURE.md#5-双-supabase-数据库架构2026-12-13-冻结后续开发强制遵守)。原始行完整 JSONB 位于 Supabase 02，业务库 01 保留批次、稳定引用与必要摘要；本规范下方表清单为逻辑模型，不代表两库间可建立物理外键或 JOIN。现有单库结构须经过验证迁移后才改变。

## 1. 数值精度与类型铁律

严禁使用二进制浮点数（`float` / `DOUBLE PRECISION`），严禁统一粗放使用 `NUMERIC(18,2)`。全链路使用 Python `Decimal` 与十进制字符串传输：

| 字段类别 | PostgreSQL 类型 | 校验与舍入规则 | 说明 |
| :--- | :--- | :--- | :--- |
| 货币金额（原币/本位币/税额/余额） | `NUMERIC(20, 4)` | 按 `currencies.minor_unit`（CNY/EUR/USD=2，JPY=0）舍入 | 兼容多币种辅币精度，同凭证内借贷按币种精度严格相等 |
| 商品 / 耗材单价 | `NUMERIC(20, 6)` | 最多 6 位小数（`ROUND_HALF_UP`） | 防止整单金额 ÷ 大数量产生单价截断尾差 |
| 汇率 | `NUMERIC(20, 8)` | 至少 8 位小数，必须 `> 0`，本位币固定 `1.00000000` | 附 `rate_date` 与 `rate_source`，禁止无依据自动推算 |
| 数量 | `NUMERIC(18, 4)` | 按 `uoms.decimal_places` 校验（件/盒=0，重量/体积=2~4） | 兼顾整件 SKU 与称重散料 |
| 税率 / 分摊比例 | `NUMERIC(10, 6)` | 如 `0.130000` 表示 13% | 前端按百分比展示与录入，库内统一存小数 |

### 通用主键与审计字段约定
- 所有业务与主数据表主键优先使用 `BIGINT GENERATED ALWAYS AS IDENTITY`。
- 外部/业务幂等统一通过独立 `business_code` 及 `(source_system, source_key)` 唯一约束控制。
- 业务表统一记录 `entity_id`、`created_by`、`created_at`、`updated_at`。

---

## 2. 六层核心表清单（~38 张）

### L1：系统基础与原始凭证中心（阶段 1 建表）
1. `users` / `roles` / `user_roles` / `user_sessions`：具名账号、RBAC 角色（`owner`, `finance_approver`, `finance_clerk`, `ops_clerk`, `viewer`）、HttpOnly 服务端会话（预留外部接口规范，阶段 1 不实现外部 Token）。
2. `audit_logs`：只追加不可变操作审计（操作人、动作、资源类型/ID、前后快照 JSONB、时间）。
3. `entities` / `business_lines`：经营主体（纳税主体/法人）与业务线（咖啡 / ALSVID / 展会 / 公共）。
4. `currencies` / `uoms` / `tax_rates`：币种（`minor_unit`）、计量单位（`decimal_places`）、带生效日期与税务依据的税率字典。
5. `parties`：统一往来单位主档（客户/供应商/平台/员工），含归一化 `tax_id` 与角色标记。
6. `evidence_files`：**原始凭证中心主表**，`sha256` 全局唯一去重、存储后端标识、`object_key`、`original_filename`、`byte_size`、`file_category`、`uploaded_by`、`verified_at`。
7. `evidence_links`：多态关联表（`evidence_file_id`, `target_type`, `target_id`, `relation_role`），强制业务/财务单据挂接真实原件。
8. `import_batches` / `import_mapping_templates` / `import_raw_rows` / `import_staged_rows`：
   - 支撑**六段式人工确认管道**：`uploaded → mapped → validated → confirmed → posted / rejected`。
   - `import_raw_rows` 永久保存原始行 `JSONB`；必须由人工复核并写入 `confirmed_by` / `confirmed_at` 后，方可进入正式业务/财务计算。

### L2：财务基础引擎（阶段 2 建表）
9. `accounts`：标准会计科目表（编码、名称、类别 `asset/liability/equity/revenue/expense/suspense`、借贷方向、辅助核算标志）。
10. `accounting_periods`：会计期间（`entity_id`, `period_ym`, `status: open/closing_pending/closed`, `locked_at`, `locked_by`, `is_opening`）。已关账期间严禁任何凭证/加工字段写入。
11. `journal_entries` / `journal_lines`：
    - `journal_entries`：`entry_no`, `entity_id`, `entry_date`, `period_ym`, `entry_type`（`opening/auto/manual/reversal`）, `source_type`, `source_id`, `idempotency_key`（唯一）, `status`（`draft/posted/reversed`）, `reversed_by_entry_id`。
    - `journal_lines`：`account_id`, `business_line_id`, `project_id`, `party_id`, `currency_code`, `orig_debit`, `orig_credit`, `exchange_rate`, `base_debit`, `base_credit`。
    - **硬约束**：已过账凭证不可修改或删除，只能红冲；过账时严格校验借贷平衡。
12. `subledger_items`：统一应收/应付/预收/预付子账（`item_type: ar/ap/employee_ap/advance_in/advance_out`, `entity_id`, `business_line_id`, `party_id`, `source_type/source_id`, `currency_code`, `orig_amount`, `exchange_rate`, `base_amount`, `settled_orig_amount`, `settled_base_amount`, `due_date`, `status`）。
13. `subledger_settlements`：核销明细与已实现汇兑损益（`settled_orig_amount`, `bank_base_amount`, `book_base_amount`, `realized_fx_diff`, `journal_entry_id`）。
14. `approval_requests`：高风险操作双人复核审批表（月结关账、银行认领核销、手工调整凭证、发票税务认证、个人垫付过账、期初单据过账），强制数据库约束 `CHECK (approved_by IS NULL OR approved_by <> requested_by)`。

### L3：财务业务层（阶段 3 建表）
15. `bank_accounts` / `bank_statements` / `bank_transactions`：企业银行账户、月度对账单期初/期末余额、六列标准银行流水（原始字段不可变，财务加工维度单独保存且关账只读）。
16. `invoices` / `invoice_lines` / `invoice_tax_events`：取得（`input`）与开具（`output`）方向强隔离；支持蓝票/红票关联、一票多税率明细行、`tax_status`（`pending/verified_deductible/non_deductible/void`）与税务认证依据留痕；销项发票预留可选 `source_order_refs`（支持从导表/备注栏自动提取订单号，反查 `sales_order_ledger` 自动识别平台与店铺来源，不强制填店铺或订单号，并触发退货蓝票防漏红冲提醒）。
17. `invoice_subledger_links`：发票与应收应付的多对多金额关联（发票关联 ≠ 付款 ≠ 抵扣）。
18. `operating_expenses` / `expense_allocations`：经营费用与公共费用按主体下项目分批分摊/未关账撤回流水（调 L2 生成维度重分类凭证）。
19. `personal_advances` / `personal_advance_items`：个人垫付台账（严格不混入公司银行流水），**强制“有发票方可报销”约束（明细项必须关联 `invoices` 进项发票，禁止无票建单且单票防重复绑定）**，支持费用报销及供应商应付债权转个人应付。
20. `tax_reconciliation_periods` / `tax_unbilled_cohorts` / `tax_unbilled_offsets`：电商税务对账快照与已申报未开票余额 FIFO 滚存（负数超额阻断）。

### L4：咖啡经营业务纯 V2（阶段 4～5 建表）
21. `items` / `item_external_mappings` / `packaging_boms`：货品/耗材主档（`finished/consumable`）、外部 SKU 映射、成品→耗材配方（无包装显式 `mode=none`）。
22. `warehouses`：仓库主档（所属主体、自有/代管）。
23. `purchase_orders` / `purchase_order_lines`：采购订单（承诺，不加库存、不记应付）。
24. `goods_receipts` / `goods_receipt_lines` / `purchase_cost_allocations`：实际到货入库单（唯一成本来源，按实际到货日触发 FIFO 与应付/包装费用凭证）+ 可资本化运费/关税分摊。
25. `inventory_lots` / `inventory_movements` / `fifo_consumptions`：不可变 FIFO 批次（单价 `NUMERIC(20,6)`）、不可变库存流水与精确批次扣减，严禁负库存估算。
26. `stocktakes` / `stocktake_lines`：盘点调整单（含实物退货与差异，复核后调 L2 过账）。
27. `sales_order_ledger` / `sales_order_ledger_lines` / `sales_dispatches`：31 列《销售单明细账》为主数据源（只提供订单事实与出库数量，不作为成本来源），按有效状态扣减 FIFO 并调用 L2 结转主营业务成本。

### L5：项目及外部业务（阶段 6～7 建表）
28. `projects` / `project_budgets` / `project_samples`：展会项目档案、分类预算、样品 FIFO 发出/归还/处置。
29. `external_sync_events`（阶段 7 启用）：ALSVID-OS 幂等事件同步与核销回传表。
