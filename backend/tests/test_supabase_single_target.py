import pytest

from app.core.deployment_targets import production_targets, WORKOS_SUPABASE_SINGLE_REF


def test_supabase_single_requires_exact_project_and_tls():
    ref = WORKOS_SUPABASE_SINGLE_REF
    url = f"postgresql+psycopg://postgres.{ref}:example@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    env = {"DB_PROVIDER": "supabase", "SUPABASE_SINGLE_DATABASE": "true",
           "RAW_DB_ENABLED": "false", "DATABASE_URL": url}
    assert production_targets(env)["raw_enabled"] is False
    for patch in ({"DATABASE_URL": url.replace(ref, "otherproject")},
                  {"DATABASE_URL": url.replace("sslmode=require", "sslmode=disable")},
                  {"RAW_DB_ENABLED": "true"},
                  {"DATABASE_MIGRATION_URL": url.replace(ref, "otherproject")}):
        with pytest.raises(ValueError):
            production_targets({**env, **patch})
