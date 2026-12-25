from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch
import pytest
from app.core.errors import AppError
from app.modules.treasury.supplement import link_supplement

def setup():
    db=MagicMock()
    inv=NS(entity_id=1,direction="output",is_red=False,tax_status="pending",currency_code="CNY")
    cohort=NS(entity_id=1,tax_rate=Decimal(".13"))
    recon=NS(entity_id=1,status="confirmed",tax_rate=Decimal(".13"))
    db.scalar.side_effect=[inv,cohort,Decimal("100"),Decimal("30"),Decimal("100"),Decimal("30"),None]
    db.get.return_value=recon
    return db,NS(id=1,username="test",ip_address=None)

def test_link_within_remaining_offset():
    db,actor=setup()
    with patch("app.modules.foundation.service.write_audit_log"):
        result=link_supplement(db,1,2,3,"SALE",Decimal("70"),actor)
    assert result.amount==Decimal("70")
    db.commit.assert_called_once()

def test_reject_excess_offset():
    db,actor=setup()
    with pytest.raises(AppError):
        link_supplement(db,1,2,3,"SALE",Decimal("71"),actor)
    db.commit.assert_not_called()

def test_reject_wrong_entity():
    db,actor=setup()
    db.get.return_value.entity_id=2
    with pytest.raises(AppError):
        link_supplement(db,1,2,3,"SALE",Decimal("1"),actor)
    db.commit.assert_not_called()
