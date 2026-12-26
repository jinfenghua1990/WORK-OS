from unittest.mock import Mock

import pytest

from app.core.errors import AppError
from app.modules.data_rebuild.router import Scope, _verify_file_scope


@pytest.mark.parametrize("file_id", [7, 8])
def test_file_scope_checks_exact_batch_and_file_id(file_id):
    db = Mock()
    db.scalar.return_value = 123 if file_id == 7 else None
    payload = Scope(entity_id=1, batch_id=123, file_id=file_id)
    if file_id == 7:
        _verify_file_scope(db, payload)
    else:
        with pytest.raises(AppError) as caught:
            _verify_file_scope(db, payload)
        assert caught.value.code == "REBUILD_FILE_MISMATCH"
    query = db.scalar.call_args.args[0].compile()
    assert "import_batches.evidence_file_id" in str(query)
    assert set(query.params.values()) == {123, file_id}


def test_legacy_scope_without_file_id_still_works():
    db = Mock()
    _verify_file_scope(db, Scope(entity_id=1, batch_id=123))
    db.scalar.assert_not_called()
