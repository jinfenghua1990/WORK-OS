from app.modules.treasury.invoice_subject_search import account_matches, snapshot_account_matches


def test_account_search_accepts_code_name_and_combined_label():
    assert account_matches("5602006", "5602006", "管理费用-差旅费")
    assert account_matches("差旅费", "5602006", "管理费用-差旅费")
    assert account_matches("5602006 管理费用-差旅费", "5602006", "管理费用-差旅费")
    assert account_matches("5602006 管理费用-差旅费", "5602006", "5602006 管理费用-差旅费")
    assert not account_matches("5602007", "5602006", "管理费用-差旅费")


def test_snapshot_search_matches_subjects_linked_lines_and_group_only():
    subject = {"subject_code": "5602006", "subject_name": "管理费用-差旅费", "memo": "餐费"}
    for row in ({"subjects": [subject]}, {"linked_voucher_lines": [subject]}, {"group_match": subject}):
        assert snapshot_account_matches("5602006 管理费用-差旅费", row)
        assert not snapshot_account_matches("餐费", row)
    assert not snapshot_account_matches("5602006", {"voucher_context": [{"number": "5602006"}]})


def test_snapshot_does_not_match_auxiliary_or_non_displayed_fallback_lines():
    auxiliary = {"subject_code": "222101", "subject_name": "应交税费"}
    assert not snapshot_account_matches("应交税费", {"subjects": [auxiliary]})
    assert not snapshot_account_matches("差旅费", {
        "subjects": [auxiliary],
        "linked_voucher_lines": [{"subject_code": "5602006", "subject_name": "差旅费"}],
    })
