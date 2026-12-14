import pytest

from app.ops.file_lock import exclusive_file_lock


def test_file_lock_refuses_overlap_and_releases_after_failure(tmp_path):
    lock = tmp_path / "backup.lock"
    with pytest.raises(RuntimeError):
        with exclusive_file_lock(lock):
            with pytest.raises(OSError):
                with exclusive_file_lock(lock):
                    pytest.fail("concurrent ownership")
            raise RuntimeError("backup failed")
    with exclusive_file_lock(lock):
        assert lock.exists()
