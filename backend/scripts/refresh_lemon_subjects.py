"""Refresh local historical subject evidence using read-only Lemon queries."""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'backend' / 'scripts'


def refresh(entity_id, destination, *, publish_snapshot=False):
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='lemon-refresh-', dir=destination) as temp:
        stage = Path(temp)
        source = stage / 'lemon-invoice-source-snapshot.json'
        register = stage / 'lemon-subject-register.json'
        vouchers = stage / 'lemon-linked-vouchers.json'
        commands = [
            [str(SCRIPTS/'audit_live_document_coverage.py'), '--entity-id', str(entity_id),
             '--start', '1900-01-01', '--end', '2099-12-31', '--output', str(stage/'audit.json'),
             '--source-snapshot', str(source)],
            [str(SCRIPTS/'fetch_lemon_missing_vouchers.py'), '--source', str(source), '--output', str(vouchers)],
            [str(SCRIPTS/'build_lemon_subject_register.py'), '--snapshot', str(source), '--output', str(register),
             '--cloud-vouchers', str(vouchers)],
        ]
        for command in commands:
            subprocess.run([sys.executable, *command], cwd=ROOT/'backend', check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if publish_snapshot:
            # Publish the exact staged file, never a concurrent task's local copy.
            sys.path.insert(0, str(ROOT / 'backend'))
            from app.core.database import SessionLocal
            from scripts.sync_lemon_subject_snapshot import upsert_snapshot
            with SessionLocal() as db:
                upsert_snapshot(db, path=register, expected_entity=entity_id)
        for file in (source, vouchers, register):
            os.replace(file, destination/file.name)
            checksum = file.with_suffix(file.suffix+'.sha256')
            os.replace(checksum, destination/checksum.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--entity-id', type=int, required=True)
    parser.add_argument('--publish-snapshot', action='store_true')
    parser.add_argument('--destination', type=Path, default=ROOT/'.local')
    args = parser.parse_args()
    refresh(args.entity_id, args.destination, publish_snapshot=args.publish_snapshot)
