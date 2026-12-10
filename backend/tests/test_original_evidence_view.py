import io
import unittest

from openpyxl import Workbook
from app.modules.evidence.original_view import original_grid, bank_source_grid, summarize_raw


class OriginalEvidenceViewTests(unittest.TestCase):
    def test_csv_original_order_blank_duplicate_headers_and_trailing_columns(self):
        data = '流水号,金额,金额,,备注\n001,1,2,,  原样  \n\n002,3,4,,结束,额外\n'.encode("gb18030")
        result = original_grid(data, "流水.csv", offset=1, limit=2)
        self.assertEqual(result["total_rows"], 4)
        self.assertEqual(result["column_count"], 6)
        self.assertEqual(result["rows"], [["001", "1", "2", "", "  原样  "], []])
        header, rows = bank_source_grid(data, "流水.csv")
        self.assertEqual(header, ["流水号", "金额", "金额", "", "备注"])
        self.assertEqual(rows[0][0][-1], "  原样  ")
        self.assertEqual(rows[0][1]["金额"], "2")

    def test_workbook_all_sheets_and_pagination(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "原表"
        sheet.append(["编号", "金额", "金额"])
        sheet.append(["001", 12, "=B2*2"])
        sheet.append([None, None, None])
        sheet.append(["003", 2, 4])
        workbook.create_sheet("附件").append(["完整内容"])
        buf = io.BytesIO()
        workbook.save(buf)
        grid = original_grid(buf.getvalue(), "data.xlsx", offset=1, limit=2)
        self.assertEqual(grid["sheets"], ["原表", "附件"])
        self.assertEqual(grid["total_rows"], 4)
        self.assertEqual(grid["rows"], [["001", "12", "=B2*2"], ["", "", ""]])
        self.assertEqual(original_grid(buf.getvalue(), "data.xlsx", 1)["rows"], [["完整内容"]])

    def test_original_totals_include_repeated_rows_and_separate_currency(self):
        rows = [{"交易日期":"2026-01-01","币种":"CNY","收支方向":"收入","金额":"10"},
                {"交易日期":"2026-01-02","币种":"CNY","收支方向":"收入","金额":"10"},
                {"交易日期":"2026-01-03","币种":"EUR","收支方向":"支出","金额":"5"}]
        result = summarize_raw(rows, "bank_statement")
        self.assertEqual(result["record_count"], 3)
        self.assertEqual(result["date_end"], "2026-01-03")
        self.assertEqual(result["amounts"], {"CNY":{"收入":"20","支出":"0"},"EUR":{"收入":"0","支出":"5"}})

    def test_invoice_headers_only_and_unknown_fields_not_zero(self):
        raw = {"开票日期":"2026-01-01","金额":"100","税额":"13","价税合计":"113"}
        rows = [{"sheet":"发票基础信息","fields":raw},{"sheet":"信息汇总表","fields":raw}]
        result = summarize_raw(rows, "invoice_register_input")
        self.assertEqual(result["record_count"], 1)
        self.assertEqual(result["amounts"]["币种未标明"], {"未税":"100","税额":"13","价税合计":"113"})
        self.assertIsNone(summarize_raw([{"金额":"12"}], "invoice_output")["amounts"]["币种未标明"]["未税"])


if __name__ == "__main__":
    unittest.main()
