"""Export the May closing balance cutover preview without writing to the database."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.core.database import SessionLocal
from app.modules.ledger.historical_trial import historical_opening_preview


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--entity-id", type=int, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        result = historical_opening_preview(args.entity_id, None, db)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(len(result["lines"]), len(result["issues"]), result["balanced"])


if __name__ == "__main__":
    main()
