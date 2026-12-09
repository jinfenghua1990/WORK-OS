"""PostgreSQL integration (run only with isolated workos_v2_test database)."""
import secrets
from test_stage2_l2 import stage2_client, _login
from test_invoice_workbook import workbook

def test_invoice_two_sheet_import_and_idempotency(stage2_client):
    client, _ = stage2_client
    _login(client,"jinfenghua")
    suffix=secrets.token_hex(3).upper()
    company=f"本公司-{suffix}"
    tax_id=f"TEST{suffix}"
    ent=client.post("/api/v1/foundation/entities",json={"code":f"INV{suffix}","name":company,"tax_id":tax_id,"taxpayer_type":"general","base_currency":"CNY"})
    assert ent.status_code==201,ent.text
    entity=ent.json()["id"]
    for direction in ("input","output"):
        content=workbook(direction,number=f"2026{suffix}123",entity_name=company,entity_tax_id=tax_id)
        def upload():
            response=client.post(f"/api/v1/treasury/invoice-import/{direction}/preview",
                files={"file":("invoice.xlsx",content,"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                data={"entity_id":str(entity)})
            assert response.status_code==200,response.text
            return response.json()
        draft=upload()
        assert draft["errors"]==[] and draft["new_count"]==1,draft
        listing=client.get(f"/api/v1/treasury/invoice-register/{direction}",params={"entity_id":entity}).json()
        assert listing["total"]==0
        impossible=client.post(f"/api/v1/evidence/import-batches/{draft['batch_id']}/confirm-and-post",json={"note":"bypass"})
        assert impossible.status_code==409, impossible.text
        confirm=client.post(f"/api/v1/treasury/invoice-import/{draft['batch_id']}/confirm")
        assert confirm.status_code==200,confirm.text
        assert confirm.json()["created"]==1
        listing=client.get(f"/api/v1/treasury/invoice-register/{direction}",params={"entity_id":entity}).json()
        assert listing["total"]==1 and listing["unassigned"]==1
        assert len(listing["items"][0]["lines"])==2
        assert listing["items"][0]["total_amount"]=="219.00"
        replay=client.post(f"/api/v1/treasury/invoice-import/{draft['batch_id']}/confirm")
        assert replay.json()["already_confirmed"] is True
        duplicate=upload()
        assert duplicate["duplicate_count"]==1 and duplicate["new_count"]==0
        assert client.post(f"/api/v1/treasury/invoice-import/{duplicate['batch_id']}/confirm").json()["created"]==0
