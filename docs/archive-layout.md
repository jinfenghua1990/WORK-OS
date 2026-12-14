# WORK-OS original evidence archive layout

R2 files and the Original Evidence Architecture page use the same groups and
assigned periods. New R2 originals are written as:

    archive/by-category/<group>/<period>/<sha256>--<filename>

Group | Page label
--- | ---
bank | Bank statements
input | Received invoices
output | Issued invoices
purchase | Purchase receiving / purchase order evidence
sales_ledger | Sales order details (not inventory dispatch)
sale | Sales dispatch documents
other | Other originals

Periods are INIT (historical initialization through 2026-10-31), YYYY-MM
(from 2026-11), MIXED (cross-period), and UNVERIFIED (no identified period).
The file's actual date coverage is listed separately. A declared period is not
proof that dates inside the original were verified.

Existing objects under originals/ keep their registered keys and download links.
If older files need to appear in the R2 category folders, copy the verified
bytes conditionally and leave the original objects and database rows unchanged.
The R2 bucket remains private. No business posting is performed by organizing
the raw archive. Dual backup verifies hashes for both key layouts.
