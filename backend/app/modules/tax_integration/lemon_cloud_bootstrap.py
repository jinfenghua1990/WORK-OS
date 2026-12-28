"""Initialize the official launcher in an isolated cloud instance.

Only authentication and selection of the configured read-only accounting book
are performed here. Business data actions remain subject to lemon_read's whitelist.
"""
import json
import os
import sys
import subprocess
from pathlib import Path

from app.core.errors import AppError

_initialized = False


def _cli_python_executable() -> str:
    if os.name == "nt":
        candidate = Path(sys.executable).with_name("python.exe")
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _invoke(path, args, stdin=None):
    try:
        result = subprocess.run(
            [_cli_python_executable(), str(path), *args], input=stdin, capture_output=True,
            text=True, encoding="utf-8", timeout=180,
            env={**os.environ, "PYTHONUTF8": "1"},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError("launcher failure")
        if result.returncode and not (args == ["auth", "status"] and data.get("status") == "not_logged_in"):
            raise ValueError("launcher failure")
        return data
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        stage = {("auth", "status"): "检查登录状态", ("auth", "save-key"): "密钥认证",
                 ("account", "current"): "读取账套", ("account", "switch"): "切换账套"}.get(tuple(args[:2]), "启动")
        reason = ("超时" if isinstance(exc, subprocess.TimeoutExpired) else
                  "进程启动失败" if isinstance(exc, OSError) else
                  "返回格式异常" if isinstance(exc, json.JSONDecodeError) else "执行失败")
        raise AppError("LEMON_BOOTSTRAP_FAILED", f"云财务：{stage}（{reason}）", status_code=503) from None


def _context(data):
    result = data.get("result") if isinstance(data.get("result"), dict) else data
    return result.get("activeProduct"), result.get("current") or {}


def ensure_context(cfg, entity):
    global _initialized
    if not cfg.lemonclaw_cloud_bootstrap or _initialized:
        return
    if not cfg.lemonclaw_api_key or not cfg.lemonclaw_launcher_path or not Path(cfg.lemonclaw_launcher_path).is_file():
        raise AppError("LEMON_BOOTSTRAP_FAILED", "云财务连接尚未配置", status_code=503)
    status = _invoke(cfg.lemonclaw_launcher_path, ["auth", "status"])
    if status.get("status") != "authenticated":
        status = _invoke(cfg.lemonclaw_launcher_path, ["auth", "save-key", "--stdin"], cfg.lemonclaw_api_key + "\n")
        if status.get("status") != "authenticated":
            raise AppError("LEMON_BOOTSTRAP_FAILED", "云财务认证未成功", status_code=503)
    current = _invoke(cfg.lemonclaw_launcher_path, ["account", "current"])
    product, account = _context(current)
    expected = (str(cfg.lemonclaw_expected_asid), str(cfg.lemonclaw_expected_serviceid))
    if product != "acc" or (str(account.get("asid")), str(account.get("serviceid"))) != expected:
        switched = _invoke(cfg.lemonclaw_launcher_path, ["account", "switch", "--product", "acc",
                           "--asid", expected[0], "--serviceid", expected[1]])
        if not switched.get("ok"):
            raise AppError("LEMON_ACCOUNT_MISMATCH", "未能唯一选择绑定账套", status_code=409)
        current = _invoke(cfg.lemonclaw_launcher_path, ["account", "current"])
        product, account = _context(current)
    if (product != "acc" or (str(account.get("asid")), str(account.get("serviceid"))) != expected
            or account.get("accountSetName") != entity.name):
        raise AppError("LEMON_ACCOUNT_MISMATCH", "当前柠檬云账套与本地主体不匹配", status_code=409)
    _initialized = True
