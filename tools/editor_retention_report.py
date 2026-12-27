#!/usr/bin/env python3
"""Read-only aggregate editor retention report; no deletion or row-level data."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import time


def report(db: Path) -> dict:
    db = db.resolve(strict=True)
    now = time.time()
    admin_scope = hashlib.sha256(b"private-profile-admin-v1").hexdigest()
    connection = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        audit = [dict(row) for row in connection.execute("SELECT outcome, COUNT(*) AS rows, MIN(occurred_utc) AS oldestUtc, MAX(occurred_utc) AS newestUtc FROM editor_audit_events GROUP BY outcome")]
        receipts = dict(connection.execute("SELECT COUNT(*) AS rows, COALESCE(SUM(expires_at<=?),0) AS expiredRows, MIN(created_utc) AS oldestUtc, MAX(created_utc) AS newestUtc FROM editor_receipts", (now,)).fetchone())
        receipts["expiredPlayerRowsWithoutSession"] = connection.execute("SELECT COUNT(*) FROM editor_receipts r WHERE r.expires_at<=? AND r.session_hash<>? AND NOT EXISTS(SELECT 1 FROM editor_sessions s WHERE s.session_hash=r.session_hash)", (now,admin_scope)).fetchone()[0]
        receipts["adminRows"] = connection.execute("SELECT COUNT(*) FROM editor_receipts WHERE session_hash=?", (admin_scope,)).fetchone()[0]
        admin_reset = dict(connection.execute("SELECT COUNT(*) AS rows, COALESCE(SUM(expires_at<=?),0) AS expiredRows FROM editor_reset_admin_receipts", (now,)).fetchone())
        history = dict(connection.execute("SELECT COUNT(*) AS rows, MIN(created_utc) AS oldestUtc, MAX(created_utc) AS newestUtc FROM profile_revisions").fetchone())
        page_count = connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
        return {"audit":audit,"saveReceipts":receipts,"adminResetReceipts":admin_reset,"profileHistory":history,
                "database":{"fileBytes":db.stat().st_size,"walBytes":Path(str(db)+"-wal").stat().st_size if Path(str(db)+"-wal").exists() else 0,
                            "logicalBytes":page_count*page_size,"freeBytes":free_pages*page_size},
                "deletionPerformed":False}
    finally:
        connection.close()


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",type=Path,required=True)
    args=parser.parse_args()
    try:
        print(json.dumps(report(args.db), sort_keys=True))
    except (OSError,sqlite3.Error,ValueError):
        print('{"status":"unknown","message":"Read-only retention report unavailable","deletionPerformed":false}')
        return 1
    return 0

if __name__=="__main__":
    raise SystemExit(main())
