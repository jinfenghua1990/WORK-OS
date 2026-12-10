"""Canonical contract attachments, scoped access, safe preview and retention."""
import secrets

from app.modules.projects.contract_attachments import safe_media
from test_exhibition_projects import _setup, _contract_party, BASE
from test_stage2_l2 import stage2_client, _login


def test_safe_preview_media():
    assert safe_media(b"%PDF-1.7\n") == "application/pdf"
    assert safe_media(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert safe_media(b"<svg onload='alert(1)'/>") == "application/octet-stream"
    assert safe_media(b"<html>") == "application/octet-stream"


def test_contract_attachment_access_and_retention(stage2_client):
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity, _, _ = _setup(client)
    suffix = secrets.token_hex(4)
    project = client.post(BASE + "/projects", json={"entity_id":entity, "name":"附件会议-"+suffix})
    assert project.status_code == 200, project.text
    pid = project.json()["id"]
    contracts = client.post(BASE+f"/projects/{pid}/contracts", json={"name":"酒店合同","direction":"expense","gross_amount":"1000","party_id":_contract_party(client,entity)})
    assert contracts.status_code == 200, contracts.text
    cid = contracts.json()[0]["id"]
    root = BASE+f"/contracts/{cid}/attachments"
    pdf = b"%PDF-1.7\n" + suffix.encode()
    assert client.get(root).json() == []
    first = client.post(root, files={"file":("酒店合同.pdf", pdf, "application/pdf")})
    assert first.status_code == 201, first.text
    file_id = first.json()[0]["id"]
    repeat = client.post(root, files={"file":("重复.pdf", pdf, "application/pdf")})
    assert repeat.status_code == 201 and len(repeat.json()) == 1
    second = client.post(root, files={"file":("报价单.xlsx", b"non-inline-"+suffix.encode(), "application/octet-stream")})
    assert second.status_code == 201 and len(second.json()) == 2
    preview = client.get(root+f"/{file_id}", params={"preview":"true"})
    assert preview.content == pdf and preview.headers["content-type"] == "application/pdf"
    assert preview.headers["content-disposition"].startswith("inline")
    other = next(x for x in second.json() if x["id"] != file_id)
    assert client.get(root+f"/{other['id']}",params={"preview":"true"}).headers["content-disposition"].startswith("attachment")
    assert client.get(root+"/9999999").status_code == 404
    assert client.delete(BASE+f"/contracts/{cid}").status_code == 409
    _login(client,"linyue")
    assert client.get(root).status_code == 403
    assert client.get(root+f"/{file_id}").status_code == 403
    assert client.get(f"/api/v1/evidence/files/{file_id}/download").status_code == 403
    assert client.post(root,files={"file":("no.pdf",pdf,"application/pdf")}).status_code == 403
