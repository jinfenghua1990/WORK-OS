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

## 财务原始凭证与银行流水页面展示规范（新增冻结要求）

本节与 `docs/03-BUSINESS-RULES.md` 的「原始凭证不可变与事实源原则」共同构成强制开发及验收要求。原始凭证库与银行流水认领是两个不同用途的工作页面，不得混成同一种列表。

### A. 左侧菜单与分类入口

财务原始凭证二级菜单必须按来源类型拆分，至少包含：

- **原始凭证总览**：只展示导入批次数、文件数、原始记录数、金额汇总、重复/异常数量及加工状态等汇总信息。
- **银行流水**：只展示银行流水导入批次。
- **进项发票（取得发票）**：只展示取得发票导入批次。
- **销项发票（开具发票）**：只展示开具发票导入批次。
- **其他原始凭证**：展示其他类型的原始凭证批次。
- **自动加工与人工复核**：独立展示解析、字段映射、去重、校验、异常处理和人工确认任务。

银行流水、进项发票、销项发票不得混在同一张原件批次列表中。沿用现有财务模块、路由和权限；先检查并复用已有实现，不重复建设同类页面。

### B. 原始凭证列表：按导入批次展示

每个分类页面以**一次导入批次**为一行/一条记录，不以每条银行交易或每张发票作为原始文件列表项。批次列表按实际可识别的数据展示：

- 原始文件名、批次编号；
- 导入时间、上传人/来源（已有字段时）；
- 原始凭证日期范围；
- 原始记录总数；
- 金额汇总及币种；
- 加工状态、异常数量、重复识别数量（有实际结果时）。

金额统计必须来自该批次原始数据的可靠解析：银行流水分别汇总收入与支出；发票按原文件实际提供的未税金额、税额、含税金额展示；其他凭证只展示原件确实提供且可可靠识别的金额字段。多币种必须分币种统计，不得直接相加。无法可靠识别的日期或金额显示「待识别/待核实」，不得猜测或用零值冒充。

总览页只做批次和数量/金额汇总，不重复铺开所有原始明细；汇总数据必须能追溯到具体导入批次和原始文件。

### C. 双击批次：打开完整原始凭证明细

**双击批次行，必须打开该批次对应的完整原始文件内容，而不是打开系统重新设计的一张简化字段表。**

- CSV：按原始表头、原始列顺序和全部原始记录展示。
- Excel：保留原工作簿的工作表名称与顺序，并展示每张表的原始表头、原始列顺序和全部记录。
- PDF/图片等：按原始页/图预览。
- 必须提供原始文件下载；预览能力不足时，明确提供原文件下载，不得用自行拼装的简化表冒充完整原件。
- 原始明细默认只读；可以查看完整内容、来源文件和批次信息，但不能在预览页编辑原始字段或覆盖原件。
- 双击打开的内容必须与导入批次所引用的原始文件一致，并可通过 SHA-256 校验追溯。

### D. 银行流水认领页：严格遵循银行原表

银行流水认领业务页面的原始数据列，必须按**当前导入银行文件的真实表头、真实列顺序和真实字段**展示。

- 不得擅自发明一套固定银行字段表，不得把所有银行模板强制转换成相同的原始展示列。
- 不同银行或不同模板可以有不同列结构；必须保留并展示当前文件提供的原始字段，不得擅自省略原始列。
- 不同导入批次必须分别成表展示；即使两个批次的表头相同，也不得把不同原件的交易行混合成一个表。表格分组需能识别来源文件/批次。
- 日期、摘要、交易对方、金额、流水号、账号等字段以当前银行原表实际提供的字段为准，不得用推测值填充。
- 认领状态、业务归属、核算方式、会计科目、审批状态等属于系统业务字段，必须与原始银行字段明确区分，作为独立业务信息展示，不得改写原始内容。
- 原始数据只读；认领、核销和审批继续走现有财务业务流程，不因页面调整改变业务规则。

### E. 验收标准

1. 上传 CSV/Excel 后，原始文件字节、SHA-256、文件名、表头、列顺序、工作表顺序、字段和值均可追溯，原件不被修改。
2. 银行流水、进项发票、销项发票和其他原始凭证有独立的左侧二级入口，互不混列。
3. 批次列表可核对导入时间、日期范围、原始记录数、金额/币种及加工状态；金额无法识别时明确标记待核实。
4. 双击批次可以查看完整原始内容；CSV/Excel 不丢列、不丢行、不改变原始顺序，并可下载原件。
5. 银行流水认领页逐个验证不同银行/模板，原始展示列与文件真实表头及列顺序一致；系统认领字段独立显示。
6. 加工、去重、映射或人工修正不会回写原始文件和 `import_raw_rows`；重试、重复上传和解除关联均不破坏原件。
7. 所有原件预览、下载、查询均执行后端权限校验和审计。页面测试通过不代表真实数据验收；必须用获授权的真实样本验证。

本节只冻结数据完整性、菜单分类、批次列表、原件预览和银行流水页面展示要求；不授权修改现有数据库数据、历史原件、认领规则、审批规则或正式会计逻辑。

### F. 展示层实现与本地验收记录

- 原件总览只显示分类数量；银行流水、取得、开具及其他原件各自按批次分页查看。
- CSV / Excel 原件按位置读取，不使用字典重建表头；支持重复、空白表头、多工作表和分页浏览。PDF/图片只读预览及验签下载；其他格式直接下载。
- 认领页依据批次与来源键核对原始记录和验签文件，按真实原表字段分组；无法验证的历史记录明确显示为系统记录。
- 本次不增加数据库迁移，不改变原件、认领、记账或审批规则。
- 本地验收：前端 TypeScript/Vite 构建、原始数据预览及金额汇总单元测试、修改后端文件语法检查。正式数据库及真实业务原件的端到端验收仍需本机环境。
