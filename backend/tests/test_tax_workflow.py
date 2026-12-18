import os
from decimal import Decimal
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import User, Entity, BusinessLine
from app.modules.projects.models import ExhibitionProject, ExhibitionContract
from app.modules.tax_integration.router import IssueIn, Line, Confirm, calculated, draft, simulate, verify_local, VerifyIn, SyncIn


def test_decimal_and_validation():
    lines, total = calculated([Line(name="服务", net="100.00", rate="0.06")])
    assert Decimal(lines[0]["tax"]) == Decimal("6.00")
    assert total == Decimal("106.00")
    with pytest.raises(ValidationError):
        IssueIn(entity_id=1, idempotency_key="a" * 32, source_type="exhibition_contract",
                source_id=1, buyer_name="客户", invoice_type="数电专用发票",
                lines=[dict(name="服务", net="100", rate=".06")])
    with pytest.raises(ValidationError):
        SyncIn(entity_id=1, period_ym="2026-13", direction="all")
    assert SyncIn(entity_id=1, period_ym="2026-12", direction="all").period_ym == "2026-12"


@pytest.fixture
def isolated_db():
    url = os.getenv("TAX_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires explicitly provisioned isolated PostgreSQL")
    parsed = urlparse(url.replace("postgresql+psycopg", "postgresql"))
    isolated = (parsed.hostname, parsed.port, parsed.path) in (
        ("127.0.0.1", 55439, "/postgres"),
        ("127.0.0.1", 5439, "/workos_v2_test"),
    )
    if not isolated:
        pytest.fail("refusing to use a non-isolated database")
    engine = create_engine(url)
    with engine.connect() as conn:
        tx = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as db:
            user = User(username=str(uuid4()), display_name="测试", password_hash="test-only")
            entity = Entity(code=uuid4().hex, name="测试主体", tax_id="TEST", base_currency="CNY")
            db.add_all([user, entity])
            db.flush()
            line = BusinessLine(code=uuid4().hex, name="测试业务")
            db.add(line)
            db.flush()
            project = ExhibitionProject(entity_id=entity.id, business_line_id=line.id, project_no=str(uuid4())[:24], name="测试项目")
            db.add(project)
            db.flush()
            contract = ExhibitionContract(project_id=project.id, contract_no="C-1", name="测试合同",
                direction="income", contract_role="income_main", status="signed", gross_amount=Decimal("106"))
            db.add(contract)
            db.flush()
            actor = CurrentUser(id=user.id, username=user.username, display_name="测试",
                                email=None, roles=frozenset({"owner"}), ip_address=None)
            yield db, actor, entity.id, contract.id
        tx.rollback()
    engine.dispose()


def test_mock_request_idempotency_and_limit(isolated_db):
    db, actor, entity_id, contract_id = isolated_db
    payload = IssueIn(entity_id=entity_id, idempotency_key=str(uuid4()), source_type="exhibition_contract",
        source_id=contract_id, buyer_name="客户", invoice_type="数电普通发票",
        lines=[dict(name="服务", net="100", rate=".06")])
    row = draft(payload, db, actor)
    assert draft(payload, db, actor)["id"] == row["id"]
    with pytest.raises(AppError):
        simulate(row["id"], Confirm(confirmed=False), db, actor)
    assert simulate(row["id"], Confirm(confirmed=True), db, actor)["status"] == "mock_completed"
    assert simulate(row["id"], Confirm(confirmed=True), db, actor)["status"] == "mock_completed"
    excessive = payload.model_copy(update={"idempotency_key": str(uuid4()),
        "lines": [Line(name="服务", net="101", rate=".06")]})
    with pytest.raises(AppError, match="超过"):
        draft(excessive, db, actor)
    result = verify_local(VerifyIn(entity_id=entity_id, invoice_no="not-real"), db, actor)
    assert result["verify_status"] == "not_verified"
