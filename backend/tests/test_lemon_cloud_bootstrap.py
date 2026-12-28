from types import SimpleNamespace
from pathlib import Path

import pytest
from app.core.errors import AppError
from app.modules.tax_integration import lemon_cloud_bootstrap as bootstrap


def cfg(path):
    return SimpleNamespace(lemonclaw_cloud_bootstrap=True,lemonclaw_api_key="test-only",
        lemonclaw_launcher_path=str(path),lemonclaw_expected_asid="book",
        lemonclaw_expected_serviceid="service")


def test_bootstrap_auth_and_exact_account_selection(monkeypatch,tmp_path):
    path=tmp_path/"launcher.py"
    path.touch()
    calls=[]
    state={"product":None}
    def invoke(path,args,stdin=None):
        calls.append((args,stdin))
        if args==["auth","status"]: return {"status":"missing"}
        if args==["auth","save-key","--stdin"]: return {"status":"authenticated"}
        if args[:2]==["account","switch"]:
            state["product"]="acc"
            return {"ok":True}
        if args==["account","current"]:
            if state["product"]: return {"result":{"activeProduct":"acc","current":{
                "asid":"book","serviceid":"service","accountSetName":"Company"}}}
            return {"result":{"activeProduct":None,"current":None}}
        raise AssertionError(args)
    monkeypatch.setattr(bootstrap,"_initialized",False)
    monkeypatch.setattr(bootstrap,"_invoke",invoke)
    bootstrap.ensure_context(cfg(path),SimpleNamespace(name="Company"))
    assert (["account","switch","--product","acc","--asid","book","--serviceid","service"],None) in calls
    assert (["auth","save-key","--stdin"],"test-only\n") in calls
    before=len(calls)
    bootstrap.ensure_context(cfg(path),SimpleNamespace(name="Company"))
    assert len(calls)==before


def test_bootstrap_rejects_wrong_book(monkeypatch,tmp_path):
    path=tmp_path/"launcher.py"
    path.touch()
    def invoke(path,args,stdin=None):
        if args==["auth","status"]: return {"status":"authenticated"}
        return {"result":{"activeProduct":"acc","current":{
            "asid":"book","serviceid":"service","accountSetName":"Other"}}}
    monkeypatch.setattr(bootstrap,"_initialized",False)
    monkeypatch.setattr(bootstrap,"_invoke",invoke)
    with pytest.raises(AppError) as exc:
        bootstrap.ensure_context(cfg(path),SimpleNamespace(name="Company"))
    assert exc.value.code=="LEMON_ACCOUNT_MISMATCH"



def test_unauthenticated_status_can_start_login(monkeypatch,tmp_path):
    import subprocess
    path=tmp_path/"launcher.py"
    path.touch()
    def run(*args,**kwargs):
        return subprocess.CompletedProcess(args=args,returncode=1,stdout='{"status":"not_logged_in"}',stderr="")
    monkeypatch.setattr(bootstrap.subprocess,"run",run)
    assert bootstrap._invoke(path,["auth","status"])["status"]=="not_logged_in"
    with pytest.raises(AppError):
        bootstrap._invoke(path,["account","current"])


def test_bootstrap_prefers_python_exe_over_pythonw_on_windows(monkeypatch, tmp_path):
    py = tmp_path / "python.exe"
    pyw = tmp_path / "pythonw.exe"
    py.touch()
    pyw.touch()
    from types import SimpleNamespace
    monkeypatch.setattr(bootstrap, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(bootstrap.sys, "executable", str(pyw))
    assert bootstrap._cli_python_executable() == str(py)
