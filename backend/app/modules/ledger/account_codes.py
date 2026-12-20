"""Centralized default account codes aligned with LemonCloud (《小企业会计准则》)."""

INVENTORY_FINISHED = "1405"
INVENTORY_MATERIAL = "1403"
CASH = "1001"
BANK = "1002"
OTHER_PAYABLE = "2241"
PAYABLE_SUPPLIER = "2202"
VAT_INPUT = "222100101"
REVENUE_MAIN = "5001"          # 主营业务收入
REVENUE_OTHER = "5051"         # 其他业务收入
COST_MAIN = "5401"             # 主营业务成本
EXPENSE_SALES = "5601"         # 销售费用
EXPENSE_ADMIN = "5602"         # 管理费用
EXPENSE_FINANCE = "5603"       # 财务费用
PROFIT_CURRENT_YEAR = "3103"   # 本年利润

# Legacy codes reserved for the incompatible chart. Never use for new postings.
FORBIDDEN_PREFIXES = ("6001", "6051", "6401", "6601", "6602", "6603", "4103")
FX_DIFFERENCE = "5603003"
PACKAGING_EXPENSE = "5601013"
def is_forbidden(code: str) -> bool:
    return code.startswith(FORBIDDEN_PREFIXES)
