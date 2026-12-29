from __future__ import annotations

import unittest
from app.core.errors import AppError
from app.modules.tax_integration.lemon_invoice import build_lemon_invoice_payload

class LemonInvoiceItemNamePrefixTests(unittest.TestCase):
    def payload(self, name):
        seller = {"eiscid":"eisc-001", "companyId":"comp-001", "name":"Seller", "uscic":"91331021MA2HJK362B", "taxpayerType":2}
        req = {"invoice_type":0, "buyer_type":2, "buyer_name":"Buyer", "buyer_tax_id":"91330100MA2EXAMPLE", "lines":[{"item_name":name, "item_tax_classification_code":"3070201020000000000", "item_tax_classification_short_name":"软饮料", "tax_rate_type":3, "amount":"100.00", "tax":"6.00", "amount_include_tax":"106.00"}]}
        return build_lemon_invoice_payload(seller, req)[0]

    def test_classification_prefixes_are_removed_from_payload_name(self):
        for name in ("*软饮料**饮料*咖啡", "*饮料*咖啡"):
            line=self.payload(name)["standardEntryDtos"][0]
            self.assertEqual(line["itemName"], "咖啡")
            self.assertEqual(line["itemTaxClassificationShortName"], "软饮料")
            self.assertEqual(line["itemTaxClassificationCode"], "3070201020000000000")

    def test_prefix_only_name_is_rejected(self):
        with self.assertRaises(AppError): self.payload("*软饮料*")

    def test_internal_star_is_preserved(self):
        self.assertEqual(self.payload("咖啡*2")["standardEntryDtos"][0]["itemName"], "咖啡*2")

if __name__ == "__main__": unittest.main()
