import unittest
from backend.app.ops.backup_single_cloud import connection_env, REF


class BackupTargetTests(unittest.TestCase):
    def test_approved_pooler(self):
        env = connection_env(f"postgresql://postgres.{REF}:secret@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require")
        self.assertEqual(env["PGDATABASE"], "postgres")
        self.assertIn("read_only", env["PGOPTIONS"])

    def test_rejects_other_targets_and_overrides(self):
        for url in [
            "postgresql://postgres:secret@db.other.supabase.co/postgres?sslmode=require",
            f"postgresql://postgres.{REF}:secret@x.pooler.supabase.com:6543/postgres?sslmode=require",
            f"postgresql://postgres.{REF}:secret@x.pooler.supabase.com/postgres?sslmode=require&host=other",
            f"postgresql://postgres.{REF}:secret@x.pooler.supabase.com/postgres",
        ]:
            with self.assertRaises(ValueError):
                connection_env(url)


if __name__ == "__main__":
    unittest.main()
