"""Match invoice account labels without searching voucher metadata."""

AUXILIARY_PREFIXES = ("2221", "2241", "1002", "1001", "2202", "2203", "3103")


def account_matches(term, code, name, *, exclude_auxiliary=False):
    code = str(code or "").strip()
    name = str(name or "").strip()
    if not code or (exclude_auxiliary and code.startswith(AUXILIARY_PREFIXES)):
        return False
    label = name if name.startswith(code) else f"{code} {name}".strip()
    normalized = lambda value: " ".join(value.casefold().split())
    return normalized(term) in normalized(label)


def snapshot_account_matches(term, row):
    subjects = row.get("subjects") or row.get("linked_voucher_lines") or []
    for subject in subjects:
        if isinstance(subject, dict) and account_matches(
            term, subject.get("subject_code"), subject.get("subject_name"), exclude_auxiliary=True
        ):
            return True
    group = row.get("group_match") or {}
    return isinstance(group, dict) and account_matches(
        term, group.get("subject_code"), group.get("subject_name"), exclude_auxiliary=True
    )
