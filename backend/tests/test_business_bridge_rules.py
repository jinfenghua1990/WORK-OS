import unittest
from datetime import date, datetime, timezone
from decimal import Decimal as D
from app.modules.business_bridge.rules import amount, validate_splits, state
from app.modules.business_bridge.module_contracts import Lot, fifo_plan, bank_identity, external_event_key

class BridgeRules(unittest.TestCase):
    def test_unassigned(self):
        self.assertEqual(state("100","13",[]),"unassigned")
    def test_split(self):
        self.assertEqual(validate_splits("100","13",[{"net":"40","tax":"5"},{"net":"60","tax":"8"}]),(D(0),D(0)))
    def test_partial(self):
        self.assertEqual(state("100","13",[{"net":"100","tax":"12"}]),"partial")
    def test_red(self):
        self.assertEqual(state("-100","-13",[{"net":"-100","tax":"-13"}]),"assigned")
    def test_wrong_sign(self):
        with self.assertRaises(ValueError):validate_splits("-100","-13",[{"net":"10","tax":"-1"}])
    def test_tax_overflow(self):
        with self.assertRaises(ValueError):validate_splits("100","13",[{"net":"0","tax":"14"}])
    def test_invalid_amount(self):
        for v in ("NaN","Infinity","0.00001","10000000000000000"):
            with self.assertRaises(ValueError):amount(v)
    def test_zero_row(self):
        with self.assertRaises(ValueError):validate_splits("100","13",[{"net":"0","tax":"0"}])
    def test_tax_free(self):
        with self.assertRaises(ValueError):validate_splits("100","0",[{"net":"1","tax":"1"}])
    def test_fifo(self):
        a=Lot(2,date(2026,12,2),D("4"),D("1.123456"))
        b=Lot(1,date(2026,12,1),D("2"),D("2"))
        self.assertEqual(fifo_plan([a,b],D(3),as_of=date(2026,12,9)),[(1,D(2),D(4)),(2,D(1),D("1.123456"))])
        with self.assertRaises(ValueError):fifo_plan([a,b],D(3),as_of=date(2026,12,1))
    def test_bank_key(self):
        fields=dict(account="acct1",occurred_at=datetime(2026,12,9,1,2,3,tzinfo=timezone.utc),serial="001",direction="in",currency="CNY",value=D("20"))
        self.assertEqual(bank_identity(**fields),bank_identity(**{**fields,"value":D("20.00")}))
        self.assertNotEqual(bank_identity(**fields),bank_identity(**{**fields,"direction":"out"}))
    def test_external_event(self):
        a=external_event_key("ALSVID-OS","1","invoice",{"id":1,"amount":"1.00"})
        b=external_event_key("ALSVID-OS","1","invoice",{"amount":"2.00","id":1})
        self.assertEqual(a[0],b[0]);self.assertNotEqual(a[1],b[1])
if __name__=="__main__":unittest.main()
