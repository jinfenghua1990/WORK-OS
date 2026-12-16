# Historical branch reconciliation — 2026-12-16

Based on main 6a59315. Reimplement still-relevant changes instead of merging old trial versions.

| Historical branch | Disposition |
| --- | --- |
| feat/system-update-clock | Reused the existing authenticated system/build endpoint and compiled version. Added production-only, low-frequency detection with user-directed refresh; the architecture page already shows version and Beijing build time. No manual deployment/download page. |
| updates/8380-erp-20261212 | Reimplemented whole order reference matching, strict explicit outbound quantities and dates, and verified dispatch document checks in financial reporting and sales details. Legacy non-document backfill is dry-run only. |
| updates/cloud-readiness-20261212 | Current deployment/architecture monitoring replaces the historical readiness implementation. Do not restore the retired service configuration. |
| test/supabase-migration-20261213 | Old migration/benchmark branch; do not reintroduce Neon or trial database targets. |
| test/dual-supabase-20261213 | Main already contains the separate raw database, backup/restore drill, and raw data protection. Do not blindly merge old migration history. |
| test/supabase-credentials-20261214 | Main already contains verified production deployment target guards and capacity checks. No old credentials, endpoints, secrets, or experiments restored. |
| test/raw-evidence-archive-20261213 | Main already contains raw payload archival, access helpers, CI guard, archive and dual-database tests. Do not replace the current Originals/R2 data model. |

This is a functional reconciliation, not a merge of every historic commit. Existing links and stock movements are not rewritten or deleted. Historical stock movements without a matching dispatch document require review; accounting exports exclude them and display a missing-document warning. Sales ledger orders without actual quantities or dates remain unposted. No production backfill or database migration in this change.
