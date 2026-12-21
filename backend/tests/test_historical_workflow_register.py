from types import SimpleNamespace as N
from app.modules.ledger.historical_workflow import workflow_annotations, annotation_plan


def test_annotations_are_stable_and_detect_changed_source():
    voucher = N(id=2, source_key="source:2", period_ym="2026-05", voucher_no="记-2",
                lines=[{"subject_code":"100201","debit":"10","credit":"0"}])
    rows = workflow_annotations([voucher])
    stored = [N(voucher_id=2,line_no=1,category=rows[0]["category"],source_hash=rows[0]["source_hash"])]
    assert len(annotation_plan(rows, [])["new"]) == 1
    assert annotation_plan(rows, stored)["conflicts"] == []
    assert annotation_plan(rows, stored)["new"] == []
    voucher.lines[0]["debit"] = "11"
    assert annotation_plan(workflow_annotations([voucher]), stored)["conflicts"]
    assert annotation_plan([], stored)["conflicts"]
