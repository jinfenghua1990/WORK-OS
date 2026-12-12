"""stage1 L1 foundation, RBAC, append-only audit, master data, evidence & 6-stage import

Revision ID: 0002_stage1_l1_foundation
Revises: 0001_stage0_baseline
Create Date: 2026-12-09
"""
from __future__ import annotations

import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.core.security import hash_password

revision = "0002_stage1_l1_foundation"
down_revision = "0001_stage0_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "roles",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("username", sa.String(length=64), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=128), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "user_roles",
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role_id", sa.BigInteger(), sa.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    )

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=False),
        sa.Column("before_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_resource_type", "audit_logs", ["resource_type"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])

    # Database-level append-only immutability trigger on audit_logs
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only and immutable; % is prohibited', TG_OP;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_audit_logs_immutable
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
        """
    )

    op.create_table(
        "currencies",
        sa.Column("code", sa.String(length=3), primary_key=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=8), nullable=False),
        sa.Column("minor_unit", sa.SmallInteger(), nullable=False, server_default="2"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("minor_unit >= 0 AND minor_unit <= 4", name="ck_currencies_minor_unit_range"),
    )

    op.create_table(
        "uoms",
        sa.Column("code", sa.String(length=16), primary_key=True),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="unit"),
        sa.Column("decimal_places", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("decimal_places >= 0 AND decimal_places <= 4", name="ck_uoms_uom_decimals_range"),
    )

    op.create_table(
        "entities",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("tax_id", sa.String(length=64), nullable=True),
        sa.Column("taxpayer_type", sa.String(length=24), nullable=False, server_default="general"),
        sa.Column("base_currency", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("taxpayer_type IN ('general', 'small_scale')", name="ck_entities_taxpayer_type_valid"),
    )

    op.create_table(
        "business_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "tax_rates",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("rate", sa.Numeric(10, 6), nullable=False),
        sa.Column("tax_basis", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("rate >= 0 AND rate <= 1", name="ck_tax_rates_tax_rate_range"),
    )

    op.create_table(
        "parties",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=True),
        sa.Column("code", sa.String(length=40), nullable=False, unique=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("party_roles", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("tax_id", sa.String(length=64), nullable=True),
        sa.Column("normalized_tax_id", sa.String(length=64), nullable=True),
        sa.Column("default_currency", sa.String(length=3), sa.ForeignKey("currencies.code"), nullable=False, server_default="CNY"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_parties_entity_id", "parties", ["entity_id"])
    op.create_index("ix_parties_normalized_tax_id", "parties", ["normalized_tax_id"])

    op.create_table(
        "evidence_files",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False, unique=True),
        sa.Column("storage_backend", sa.String(length=16), nullable=False),
        sa.Column("object_key", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False, server_default="application/octet-stream"),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("file_category", sa.String(length=40), nullable=False, server_default="general"),
        sa.Column("uploaded_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_evidence_files_entity_id", "evidence_files", ["entity_id"])
    op.create_index("ix_evidence_files_file_category", "evidence_files", ["file_category"])

    op.create_table(
        "evidence_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("relation_role", sa.String(length=32), nullable=False, server_default="primary"),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("evidence_file_id", "target_type", "target_id", "relation_role", name="uq_evidence_link_target"),
    )
    op.create_index("ix_evidence_links_evidence_file_id", "evidence_links", ["evidence_file_id"])
    op.create_index("ix_evidence_links_target_type", "evidence_links", ["target_type"])
    op.create_index("ix_evidence_links_target_id", "evidence_links", ["target_id"])

    op.create_table(
        "import_mapping_templates",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("code", sa.String(length=48), nullable=False, unique=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("batch_type", sa.String(length=40), nullable=False),
        sa.Column("column_mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_import_mapping_templates_batch_type", "import_mapping_templates", ["batch_type"])

    op.create_table(
        "import_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("batch_code", sa.String(length=48), nullable=False, unique=True),
        sa.Column("entity_id", sa.BigInteger(), sa.ForeignKey("entities.id"), nullable=True),
        sa.Column("batch_type", sa.String(length=40), nullable=False),
        sa.Column("evidence_file_id", sa.BigInteger(), sa.ForeignKey("evidence_files.id"), nullable=False),
        sa.Column("template_id", sa.BigInteger(), sa.ForeignKey("import_mapping_templates.id"), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="uploaded"),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("valid_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posted_by", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('uploaded', 'mapped', 'validated', 'confirmed', 'posted', 'rejected')",
            name="ck_import_batches_import_batch_status_valid",
        ),
    )
    op.create_index("ix_import_batches_entity_id", "import_batches", ["entity_id"])
    op.create_index("ix_import_batches_batch_type", "import_batches", ["batch_type"])
    op.create_index("ix_import_batches_status", "import_batches", ["status"])

    op.create_table(
        "import_raw_rows",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("batch_id", sa.BigInteger(), sa.ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("raw_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("batch_id", "row_number", name="uq_import_raw_row_num"),
    )
    op.create_index("ix_import_raw_rows_batch_id", "import_raw_rows", ["batch_id"])

    op.create_table(
        "import_staged_rows",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("batch_id", sa.BigInteger(), sa.ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("raw_row_id", sa.BigInteger(), sa.ForeignKey("import_raw_rows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("source_system", sa.String(length=40), nullable=False, server_default="manual"),
        sa.Column("source_key", sa.String(length=128), nullable=True),
        sa.Column("normalized_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("validation_status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("validation_messages", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("user_acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("batch_id", "row_number", name="uq_import_staged_row_num"),
        sa.CheckConstraint(
            "validation_status IN ('pending', 'valid', 'warning', 'error')",
            name="ck_import_staged_rows_staged_row_status_valid",
        ),
    )
    op.create_index("ix_import_staged_rows_batch_id", "import_staged_rows", ["batch_id"])
    op.create_index("ix_import_staged_rows_source_key", "import_staged_rows", ["source_key"])

    # Baseline RBAC roles & reference dictionaries (clean empty ledger: zero simulated business transactions)
    op.execute(
        """
        INSERT INTO roles (code, name, description) VALUES
            ('owner', '所有者 / 管理员', '全局系统治理、账号授权与最高审批权限'),
            ('finance_approver', '财务复核岗', '财务审批复核、期间关账、税务确认与主数据治理'),
            ('finance_clerk', '财务制单岗', '银行流水导入认领、发票登记、凭证草稿制作与原件归档'),
            ('ops_clerk', '业务运营岗', '咖啡采销、盘点与展会项目单据录入与导入'),
            ('viewer', '只读审计岗', '仅限只读查阅报表、原件与审计日志，禁止任何写操作');

        INSERT INTO currencies (code, name, symbol, minor_unit) VALUES
            ('CNY', '人民币', '¥', 2),
            ('USD', '美元', '$', 2),
            ('EUR', '欧元', '€', 2),
            ('JPY', '日元', '¥', 0);

        INSERT INTO uoms (code, name, category, decimal_places) VALUES
            ('bag', '袋', 'unit', 0),
            ('box', '盒', 'unit', 0),
            ('pcs', '只', 'unit', 0),
            ('kg', '千克', 'weight', 4),
            ('g', '克', 'weight', 2);

        INSERT INTO tax_rates (code, name, rate, tax_basis, effective_from) VALUES
            ('VAT_13', '增值税 13%（一般纳税人货物）', 0.130000, '财税〔2019〕39号', '2019-04-01'),
            ('VAT_9', '增值税 9%（农产品/交通运输）', 0.090000, '财税〔2019〕39号', '2019-04-01'),
            ('VAT_6', '增值税 6%（现代服务业）', 0.060000, '财税〔2016〕36号', '2016-05-01'),
            ('VAT_0', '零税率 / 免税', 0.000000, '出口及法定免税项', '2019-04-01');

        INSERT INTO business_lines (code, name) VALUES
            ('coffee', '咖啡项目'),
            ('exhibition', '展会项目'),
            ('alsvid', '自行车项目'),
            ('shared', '公共分摊');

        INSERT INTO import_mapping_templates (code, name, batch_type, column_mapping) VALUES
            (
                'STD_BANK_6COL',
                '标准六列银行流水模板',
                'bank_statement',
                '{"tx_date": "交易日期", "counterparty": "对手方", "summary": "摘要", "direction": "借贷方向", "amount": "金额", "currency": "币种", "source_key": "银行流水号"}'::jsonb
            ),
            (
                'STD_INVOICE_IN',
                '标准进项发票清单模板',
                'invoice_input',
                '{"biz_date": "开票日期", "counterparty": "销方名称", "amount": "价税合计", "tax_rate": "税率", "currency": "币种", "source_key": "发票号码"}'::jsonb
            );
        """
    )

    # Seed named bootstrap accounts (password: WorkOS2026!) so RBAC & named audit work immediately
    conn = op.get_bind()
    bootstrap_users = [
        ("jinfenghua", "金丰华", "owner@workos.local", "0102030405060708090a0b0c0d0e0f10", "owner"),
        ("limin", "李敏", "limin@workos.local", "1112131415161718191a1b1c1d1e1f20", "finance_approver"),
        ("chenhang", "陈航", "chenhang@workos.local", "2122232425262728292a2b2c2d2e2f30", "finance_clerk"),
        ("linyue", "林悦", "linyue@workos.local", "3132333435363738393a3b3c3d3e3f40", "ops_clerk"),
        ("shenji", "审计只读", "audit@workos.local", "4142434445464748494a4b4c4d4e4f50", "viewer"),
    ]
    for username, display_name, email, salt_hex, role_code in (
        [] if os.environ.get('APP_ENV', '').strip().lower() == 'production' else bootstrap_users
    ):
        pw_hash = hash_password("WorkOS2026!", salt_hex=salt_hex)
        user_id = conn.execute(
            sa.text(
                """
                INSERT INTO users (username, display_name, email, password_hash, is_active)
                VALUES (:u, :dn, :em, :pw, true)
                RETURNING id
                """
            ),
            {"u": username, "dn": display_name, "em": email, "pw": pw_hash},
        ).scalar_one()
        conn.execute(
            sa.text(
                """
                INSERT INTO user_roles (user_id, role_id)
                SELECT :uid, id FROM roles WHERE code = :rc
                """
            ),
            {"uid": user_id, "rc": role_code},
        )

    op.execute(
        """
        UPDATE system_meta
        SET app_version = '2.0.0-stage1', updated_at = NOW()
        WHERE id = 1;
        """
    )


def downgrade() -> None:
    op.execute("UPDATE system_meta SET app_version = '2.0.0-stage0', updated_at = NOW() WHERE id = 1;")
    op.drop_table("import_staged_rows")
    op.drop_table("import_raw_rows")
    op.drop_table("import_batches")
    op.drop_table("import_mapping_templates")
    op.drop_table("evidence_links")
    op.drop_table("evidence_files")
    op.drop_table("parties")
    op.drop_table("tax_rates")
    op.drop_table("business_lines")
    op.drop_table("entities")
    op.drop_table("uoms")
    op.drop_table("currencies")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs;")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation();")
    op.drop_table("audit_logs")
    op.drop_table("user_sessions")
    op.drop_table("user_roles")
    op.drop_table("users")
    op.drop_table("roles")
