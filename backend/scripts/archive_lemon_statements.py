"""Archive the verified Lemon ACC snapshot without rewriting any ledger data."""
import hashlib
import json
import sys
from pathlib import Path
from sqlalchemy import text
from app.core.database import SessionLocal

TYPES = {"income-sheet": ("利润表",32), "balance-sheet": ("资产负债表",32),
         "cash-flow-statement": ("现金流量表",25)}

def main(folder):
    batch = {}
    for i in range(57):
        month = f"{2022+i//12}-{1+i%12:02}"
        for kind,(title,count) in TYPES.items():
            path = folder / f"{month}{kind}.json"
            payload = path.read_bytes()
            data = json.loads(payload)
            if (data["statementComplete"] is not True or len(data["displayRows"]) != count
                or title not in data["displayMarkdown"].splitlines()[0]
                or data["displayRows"] != data["data"]["displayRows"]):
                raise ValueError(path)
            batch[month,kind] = payload
    with SessionLocal.begin() as db:
        if db.scalar(text("select tax_id from entities where id=1")) != "91331021MA2HJK362B":
            raise ValueError("Wrong entity")
        db.execute(text("""CREATE TABLE IF NOT EXISTS public.historical_lemon_statements (
            entity_id bigint NOT NULL REFERENCES public.entities(id), period_ym varchar(7) NOT NULL,
            kind text NOT NULL, service_id bigint NOT NULL, payload bytea NOT NULL,
            sha256 char(64) NOT NULL, stored_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(entity_id,period_ym,kind))"""))
        db.execute(text("ALTER TABLE public.historical_lemon_statements ENABLE ROW LEVEL SECURITY"))
        db.execute(text("REVOKE ALL ON public.historical_lemon_statements FROM anon, authenticated, PUBLIC"))
        db.execute(text("""INSERT INTO public.historical_lemon_statements
            (entity_id,period_ym,kind,service_id,payload,sha256)
            VALUES (1,:m,:k,1959707,:b,:h) ON CONFLICT DO NOTHING"""),
            [dict(m=m,k=k,b=b,h=hashlib.sha256(b).hexdigest()) for (m,k),b in batch.items()])
        for m,k,h,ok in db.execute(text("""select period_ym,kind,sha256,sha256=encode(sha256(payload),'hex')
            from public.historical_lemon_statements where entity_id=1 and service_id=1959707
            and period_ym between '2022-01' and '2026-09'""")):
            if not ok or hashlib.sha256(batch.pop((m,k))).hexdigest()!=h:
                raise ValueError((m,k))
        if batch: raise ValueError("Incomplete archive")
    print("Committed 171 verified snapshots")

if __name__ == "__main__":
    main(Path(sys.argv[1]))
