"""Local scheduler for publishing read-only Lemon evidence to the shared register."""
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[4]


def refresh_worker(stop: threading.Event, settings):
    if not (local_runtime(settings) and settings.lemonclaw_read_enabled
            and settings.lemonclaw_subject_auto_refresh and settings.lemonclaw_entity_id):
        return
    interval = settings.lemonclaw_subject_refresh_seconds
    register = ROOT / '.local' / 'lemon-subject-register.json'
    # Avoid querying the provider again when a recent snapshot already exists.
    delay = 0
    if register.exists():
        try:
            delay = max(0, interval - (time.time() - register.stat().st_mtime))
        except OSError:
            delay = 0
    while not stop.wait(delay):
        try:
            subprocess.run([sys.executable, str(ROOT/'backend/scripts/refresh_lemon_subjects.py'),
                            '--entity-id', str(settings.lemonclaw_entity_id), '--publish-snapshot'],
                           cwd=ROOT/'backend', check=True, timeout=1900,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            from .historical_subject_snapshot import invalidate_db_cache
            invalidate_db_cache()
            log.info('Shared Lemon subject evidence refreshed')
        except (OSError, subprocess.SubprocessError):
            log.warning('Local Lemon subject refresh failed; previous snapshot retained')
        delay = interval


def local_runtime(settings):
    return (settings.app_env != 'test' and not os.environ.get('K_SERVICE')
            and settings.app_host in ('127.0.0.1', 'localhost', '::1'))
