# 业务模块冻结架构及后续开发合同

## 顶部导航
经营总览 | 咖啡项目 | 展会项目 | 自行车项目 | 资金费用 | 发票税务 | 总账核算 | 财务原始凭证 | 系统
一级导航和既有路径不可删改。所有业务数据只允许在其模块内编辑；财务公共事实统一在财务模块。项目之间没有跨数据库 JOIN。

## 基础约定
- 现有主体、业务线、用户、往来单位、币种、原件、期间及凭证为唯一权威。金额使用 Decimal；本币、原币和汇率分别存储。正式起账日待定，不搬历史数据或 V1 代码。
- 保持 FastAPI + SQLAlchemy + Alembic + React/AntD。所有新迁移从当前本地单一 head 延伸；不得重置 PG 或直接编辑已执行迁移。原件继续本地 StorageBackend + SHA256。
- 每次写入检查身份、主体+业务线、行级资源归属、当前版本、期间与状态；事务中锁定关键行。相同业务键重试幂等，不同内容冲突拒绝。原件原始字段不可修改，财务事实不可静默删除。会计凭证一律由现有 ledger 执行。
- 活跃的业务桥数据是新归属权威；旧字段仅用于复核。当前 bridge 支持票面未税额及税额按业务线、再按内部分类拆分；不支持直接覆盖已记账发票，不支持从项目发起跨线归属。禁止自动复制整票。
- 项目可拥有多个内部分类：会议/合同/采购/销售/费用/其他。展会正式项目实体上线以后增加经过验证的 target→真实展会/合同关系，不把 bridge target 冒充真实合同/采购订单。
- 第三方系统保持独立，ALSVID 仅预留，不建立真实网关、不同步、不拉取外部数据。外部合同经人工验收启用。

## PATCH-03  发票归属与项目联动（本包实现代码）
### 新表
| 表 | 内容 |
| --- | --- |
| biz_line_memberships | user_id + entity_id + business_line_id 唯一，can_classify |
| biz_classification_targets | 主体/业务线下的目标编号、名称、分类类型 |
| biz_invoice_allocations | 原发票 ID、业务线、未税、税额、active、理由、操作者、时间 |
| biz_invoice_classifications | 一级分配 ID、内部目标、未税、税额、active、理由、操作者、时间 |
| biz_invoice_revisions | 发票级版本号，串行化并发归属；审计使用原 audit_logs |
分类金额不能超过一级份额，一级不能超过票面未税/税分别的绝对值；同组件正负符号一致；红票保持负数。未分配额不得自动塞入公共。部分归属独立显示。公司公共以 shared 为业务线，免内部归类。已有归类时财务不能直接撤回其上一级，需业务先撤回，保存原因和完整审计。历史分配 active=false 保留，历史不参与当前统计。
### API（全部 /api/v1/business-bridge）
GET finance/invoices?direction=input|output&entity_id=&assignment=&after_id=&limit=
GET finance/invoices/{id}
PUT finance/invoices/{id}/allocations {version,reason,splits:[{business_line_id,net,tax}]}
GET project/scopes
GET project/inbox?entity_id=&business_line_id=&after_id=
GET/POST project/targets（POST entity_id,business_line_id,code,name,kind）
PUT project/allocations/{id}/classifications {version,reason,splits:[{target_id,net,tax}]}
GET/PUT admin/memberships（PUT user_id,entity_id,business_line_id,can_classify,enabled）
GET capabilities（按实际能力状态展示，无假业务数据）

### 未完成的扩展
批量分配的页面及事务、红蓝票关联对应归属差异提示、分配历史专用浏览页面、原台账状态联动（接入时完成）、项目收件箱原件分级预览。未对这些操作宣称已实现。
### 验收
上下级拆分独立校验；未分配、部分、待项目确认、完成；超额/错符号/0行拒绝；并发版本冲突；不同项目员工越权失败；项目撤回后财务可撤回；历史审计可查；全部原接口兼容；关闭期不得改。

## PATCH-04 资金费用：银行流水与收付款核销（建设合同）
复用已存在 bank_accounts / bank_statements / bank_transactions / subledger_items / subledger_settlements，禁止另建第二套银行台账。补银行原始交易时分秒、完整流水号、账号/方向/币种/金额的规范键（module_contracts.bank_identity）；原表全量归档，重复加工跳过，缺字段或同键异内容人工复核。
流程：上传→原始归档→六列规范→财务确认→业务归属→应收/应付核销→复核过账。资金来往不等于收入费用；股东投资款、借款、内部调拨按独立收支类别，不归销售收入。经营费用和个人垫付沿用已有审批/凭证，不以发票再次费用入账。
新增/补齐合同：bank_transaction_allocations（txn_id, business_line_id, amount, active, audit）；银行归属和核销分开；多个领取对象合计不超交易金额，使用既有 ledger settlement。接口建议 GET treasury/bank/{id}/matches、PUT .../allocations、POST .../claim 或沿用旧接口；先查实际实现，禁止重复 API。
验收：跨月重叠、同批重复、同流水号异账号、部分核销、重复结算、撤销与期末余额对平。

## PATCH-05 展会：真实项目与合同
新增数据：exhibition_projects (entity_id, business_line_id, project_no, name, venue, starts_on, ends_on, status, budget_currency)；exhibition_contracts (project_id, contract_no, party_id, direction, signed_on, gross_amount, evidence_file_id, status)；contract_payment_terms (contract_id, due_on, amount, status)；budget_lines (project_id, category, approved_amount, version)；target_links (target_id, exhibition_project_id, contract_id nullable)。
展会下创建 ZH-20261208-01 / 公立医院高质量发展，合同、发票、付款、预算在同一项目视图。项目自己关联其收到的发票；费用与付款、合同金额严格分栏。合同变更走版本，原件只一份；发票份额与合同/项目匹配不自动付款。
API：/projects/exhibitions/{id}/contracts、/budgets、/invoice-links、/payment-summary，所有请求服务端限定 exhibition。
验收：相同名称不同编号、多个合同/部分收款、红票、预算执行、实际损益与现金流分离、权限。

## PATCH-06 咖啡：货品/采购/到货
新增 coffee_items(id, entity_id, sku, kind=finished|consumable, uom, enabled)，coffee_sku_mappings(source, external_sku, item_id)，coffee_warehouses(entity_id, code, type)，coffee_bom_versions(item_id, effective_at, mode)，coffee_bom_lines(version_id, consumable_id, quantity)，coffee_purchase_orders/lines，coffee_receipts/lines，采购费用分摊记录。
原件→采购单→实际到货→审核后生成批次。订单、入库、发票和付款是不同事实，禁止一张单同时算四次成本。到货单实际数量/日期；能关联一级发票份额，票面含税/未税/税分列；未到票可对账，不能自动虚构发票。仓库含自有仓/工厂仓，耗材直寄工厂。
API：/coffee/items、/sku-mappings、/warehouses、/bom、/purchase-orders、/receipts/{id}/confirm；开票来源必须匹配主体业务线。
验收：重复 SKU、部分到货、超到货校验、未确认不影响库存、确认防重、审核时选择已生效配方。

## PATCH-07 咖啡：FIFO 与耗材
新增 coffee_inventory_lots (receipt_line_id unique, warehouse_id, item_id, arrival_date, qty_initial, qty_remaining, unit_cost)，coffee_stock_movements (source_type, source_id, source_line_id, lot_id, direction, qty, cost, reversal_of)，coffee_material_consumptions unique receipt/recipe/line，coffee_stock_counts/lines。源动作/行全局幂等。实际到货审核才建批；按真实入库日+ID FIFO，单位成本至少6位小数，最终凭证按现有精度规则结转。
耗材扣减唯一触发实际成品入库确认，按实际数量×配方扣减；独立耗材库，不重复扣减；包装费用与采购库存口径按已确认业务规则区分，不以销售表成本替代。损耗、报损、冲销走独立可追溯动作；不开发仓库调拨/销售退货入库。按仓库+SKU事务锁定批次，防止并发负库存。module_contracts.fifo_plan 是纯计算，不是库存持久化。
API：/coffee/inventory/lots、/movements、/counts、/counts/{id}/confirm。
验收：分批 FIFO、未来到货不参与过去出库、耗材只扣一次、库存不足拒绝、盘点冲销与精度。

## PATCH-08 咖啡：销售出库与成本
《销售单明细账》31列是事实来源；三源合并为校验资料。保留完整原始表与映射模板；销售订单、明细及平台店铺/日期/状态/数量/金额主键；确认有效状态才新增出库，取消单不出库；退款影响销售净额但本阶段不做退货入库。SKU 映射错误、库存不足、异常重复必须复核。成本只取实际采购 FIFO，不相信导出表成本字段。
新增 coffee_sales_imports（引用 import_batch）、coffee_sales_orders/lines、coffee_sale_shipments（source line 幂等）、coffee_cost_links（stock movement关联）。按已确认商品/店铺维度汇总，缺店铺归零并提示。沿用证据和总账接口。
API：/coffee/sales/imports/{id}/preview|confirm、/sales/orders、/sales/shipments、/sales/cost-links。
验收：重复和冲突、取消状态、有效数量、跨月退款、FIFO金额、成本与库存子账对平。

## PATCH-09 自行车：独立系统接口（不激活）
Work-OS 显示自行车项目及其发票收件箱。ALSVID-OS 是独立业务系统，不跨库。沿用 docs/05-EXTERNAL-API-CONTRACT.md，后续审批后才启用指定主体及 scoped token。事件登记字段 source_system, event_id, event_type, occurred_at, entity_code, schema_version, event_payload, payload_hash, status, received_at。source+event_id 唯一，冲突隔离，已处理结果可查询，不产生重复凭证。module_contracts.external_event_key 是纯合同辅助函数，非启用接口。最小暴露范围：采购事实、实际到货、销售、退款、付款核销状态；不复制商品图片、客户敏感信息。外部入站数据仍需复核，不自动通过关账。
验收：重复投递、篡改重放、权限/token隔离、错误版本、跨主体拒绝、撤销规则。

## PATCH-10 经营总览：项目利润/财务报表
不新增统一经营分析一级菜单；经营总览统一跨项目展示，咖啡内部库存成本/毛利，展会内部项目合同和预算/实际利润，自行车内部经营收支。总账核算下保留财务报表。数据只能读取已确认的业务事实和 ledger 凭证；发票归属金额不等于项目利润、银行流水不等于销售收入。共用费用分摊使用实际审批凭证；严禁双计流水、发票和凭证。
接口建议：/analytics/overview、/analytics/project-profit、/analytics/inventory；输出主体、币种、期间、汇总口径、数据完整度；缺失有效数据用未生成/待核验，不用伪造示例数。
验收：各业务线收入成本费用与总账相符；跨项目分摊合计正确；已关账期间只读；发票台账与凭证双向追溯。
