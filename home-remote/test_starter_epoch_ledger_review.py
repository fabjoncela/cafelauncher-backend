"""Real disposable SQLite storage fixture; synthetic intent/owner pins only."""
import copy
import multiprocessing
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import starter_epoch_ledger_review as ledger

DOMAIN = "a" * 64
SCOPE = {"owner": "S-1-5-21-101-202-303-1001", "issuer": "b" * 64,
         "root": "c" * 64, "pair": "d" * 64}
IMAGE1 = {"sha256": "1" * 64, "source": "1" * 40, "release": "2026.12.28.1"}
IMAGE2 = {"sha256": "2" * 64, "source": "2" * 40, "release": "2026.12.29.1"}
IMAGE3 = {"sha256": "3" * 64, "source": "3" * 40, "release": "2027.01.01.1"}


def intent(op, kind="seed", scope=SCOPE, head=None, candidate=IMAGE1):
    if head:
        row = ledger._decode(head.receipt, ledger._RECEIPT)
        epoch, prior, current = row["epoch"], head.receipt_sha256, row["controller"]["sha256"]
    else:
        epoch, prior, current = 0, ledger.ZERO, ledger.ZERO
    return {"schema": 1, "operation": f"{op:064x}", "kind": kind, "scope": dict(scope),
            "expected_epoch": epoch, "expected_receipt": prior, "expected_controller": current,
            "candidate": dict(candidate) if candidate is not None else None,
            "inventory": "e" * 64, "compatibility": "f" * 64,
            "proof": "4" * 64, "consent": "5" * 64}


def request(row):
    raw = ledger.canonical(row)
    return raw, ledger.AdmissionObservation(**row["scope"], intent_sha256=ledger.digest(raw))


def crash_before_commit(path, row):
    store = ledger.ReviewLedger(Path(path), DOMAIN)
    with closing(ledger._open(store.path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        result = store._append_locked(conn, *request(row))
        if result.status != "Stored":
            os._exit(91)
        os._exit(83)  # deliberately no commit/rollback/close


def crash_after_commit(path, row):
    if ledger.ReviewLedger(Path(path), DOMAIN).append(*request(row)).status != "Stored":
        os._exit(91)
    os._exit(84)  # response lost after durable commit


def concurrent_append(path, row, ready, out):
    ready.wait(10)
    out.put(ledger.ReviewLedger(Path(path), DOMAIN).append(*request(row)).status)


class EpochLedgerReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cafe-epoch-review-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name).resolve() / "review.db"
        ledger.create_review_fixture(self.path, DOMAIN)
        self.store = ledger.ReviewLedger(self.path, DOMAIN)

    def append(self, row):
        return self.store.append(*request(row))

    def seed(self):
        result = self.append(intent(1))
        self.assertEqual(result.status, "Stored")
        return result

    def head(self, result):
        self.assertEqual(ledger.digest(result.receipt), result.receipt_sha256)
        return ledger._decode(result.receipt, ledger._RECEIPT)

    def test_forward_rollback_floor(self):
        first = self.seed()
        second = self.append(intent(2, "advance", head=first, candidate=IMAGE2))
        self.assertEqual(second.status, "Stored")
        rolled = self.append(intent(3, "rollback", head=second, candidate=IMAGE1))
        self.assertEqual(rolled.status, "Stored")
        self.assertEqual(self.head(rolled)["epoch"], 3)
        self.assertEqual(self.head(rolled)["high_water"], IMAGE2["release"])
        self.assertEqual(self.head(rolled)["controller"], IMAGE1)
        self.assertEqual(self.append(intent(4, "advance", head=rolled, candidate=IMAGE2)).status, "Conflict")
        self.assertEqual(self.append(intent(4, "rollback", head=rolled, candidate=IMAGE3)).status, "Conflict")
        self.assertEqual(self.append(intent(4, "advance", head=rolled, candidate=IMAGE3)).status, "Stored")

    def test_global_image_identity_cannot_be_reassigned(self):
        first = self.seed()
        second = self.append(intent(2, "advance", head=first, candidate=IMAGE2))
        self.assertEqual(second.status, "Stored")
        contradictory = {**IMAGE3, "sha256": IMAGE1["sha256"]}
        self.assertEqual(self.append(intent(3, "advance", head=second, candidate=contradictory)).status, "Conflict")
        # A new pair can have its own admitted version floor but cannot relabel
        # an existing image hash from any retired scope.
        tomb = self.append(intent(3, "tombstone", head=second, candidate=None))
        self.assertEqual(tomb.status, "Stored")
        new_scope = {**SCOPE, "pair": "6" * 64, "issuer": "7" * 64}
        self.assertEqual(self.append(intent(4, scope=new_scope, head=tomb, candidate=contradictory)).status, "Conflict")
        new_seed = self.append(intent(4, scope=new_scope, head=tomb, candidate=IMAGE1))
        self.assertEqual(new_seed.status, "Stored")
        self.assertEqual(self.head(new_seed)["epoch"], 4)
        self.assertEqual(self.head(new_seed)["high_water"], IMAGE1["release"])

    def test_replayed_chain_with_contradictory_image_is_unknown(self):
        first = self.seed()
        second = self.append(intent(2, "advance", head=first, candidate=IMAGE2))
        self.assertEqual(second.status, "Stored")
        contradictory = {**IMAGE3, "sha256": IMAGE1["sha256"]}
        row = intent(3, "advance", head=second, candidate=contradictory)
        # Direct writer models coherent bytes/digest but impossible identity;
        # triggers are not an adversarial security boundary.
        raw = ledger.canonical({"schema": 1, "epoch": 3, "intent": row,
                                "controller": contradictory, "high_water": IMAGE3["release"]})
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("INSERT INTO ledger_events VALUES(?,?,?,?)",
                         (3, row["operation"], raw, ledger.digest(raw)))
            conn.commit()
        self.assertEqual(self.append(row).status, "Unknown")

    def test_idempotent_before_cas_and_conflicting_duplicate(self):
        first = self.seed()
        row = intent(2, "advance", head=first, candidate=IMAGE2)
        second = self.append(row)
        self.assertEqual(second.status, "Stored")
        self.assertEqual(self.append(intent(3, "advance", head=second, candidate=IMAGE3)).status, "Stored")
        again = self.append(row)
        self.assertEqual(again.status, "Historical")
        self.assertEqual(again.receipt, second.receipt)
        self.assertEqual(again.receipt_sha256, second.receipt_sha256)
        conflict = copy.deepcopy(row)
        conflict["consent"] = "6" * 64
        self.assertEqual(self.append(conflict).status, "Conflict")
        self.assertEqual(self.append(intent(4, "advance", head=first, candidate=IMAGE3)).status, "Conflict")

    def test_tombstone_pair_rotation_partial_and_restored_home_pair(self):
        first = self.seed()
        new_scope = {**SCOPE, "pair": "6" * 64, "issuer": "7" * 64}
        self.assertEqual(self.append(intent(2, scope=new_scope, head=first)).status, "Unknown")
        tomb_row = intent(2, "tombstone", head=first, candidate=None)
        tomb = self.append(tomb_row)
        self.assertEqual(tomb.status, "Stored")
        self.assertEqual(self.append(tomb_row).status, "Historical")
        self.assertEqual(self.append(intent(1)).status, "Conflict")
        self.assertEqual(self.append(intent(3, "advance", head=tomb, candidate=IMAGE2)).status, "Conflict")
        self.assertEqual(self.append(intent(3, scope=SCOPE, head=tomb)).status, "Conflict")
        for key in ("owner", "root", "pair", "issuer"):
            foreign = dict(new_scope)
            foreign[key] = SCOPE[key] if key in ("pair", "issuer") else (
                "S-1-5-21-1-2-3-4" if key == "owner" else "8" * 64)
            self.assertEqual(self.append(intent(3, scope=foreign, head=tomb)).status, "Conflict")
        current = self.append(intent(3, scope=new_scope, head=tomb))
        self.assertEqual(current.status, "Stored")
        self.assertEqual(self.append(tomb_row).status, "Conflict")
        self.assertEqual(self.append(intent(4, "advance", head=current, candidate=IMAGE2)).status, "Unknown")
        self.assertEqual(self.append(intent(4, "advance", scope=new_scope, head=current, candidate=IMAGE2)).status, "Stored")

    def test_caller_observation_shape_and_exact_intent(self):
        row = intent(1)
        raw, observed = request(row)
        for bad in (None, True, {"scope": SCOPE}, ledger.AdmissionObservation(
                **{**SCOPE, "pair": "9" * 64}, intent_sha256=ledger.digest(raw)),
                ledger.AdmissionObservation(**SCOPE, intent_sha256="9" * 64)):
            result = self.store.append(raw, bad)
            self.assertIn(result.status, ("Unknown", "Conflict"))
            self.assertIsNone(result.receipt)
        self.assertEqual(self.append(row).status, "Stored")

    def test_strict_intent_parser(self):
        row = intent(1)
        raw, _ = request(row)
        for bad in (b" " + raw, raw.replace(b'"schema":1', b'"schema":1,"schema":1'),
                    raw.replace(b'"schema":1', b'"schema":true'),
                    raw.replace(b'"schema":1', b'"schema":1,"extra":1'),
                    raw.replace(b'2026.12.28.1', b'2026.2.28.1'),
                    raw.replace(b'2026.12.28.1', b'2026.02.30.1'),
                    raw.replace(b'"expected_epoch":0', b'"expected_epoch":2147483648'),
                    raw.replace(b'"expected_epoch":0', b'"expected_epoch":false'),
                    raw.replace(b'"expected_epoch":0', b'"expected_epoch":NaN')):
            obs = ledger.AdmissionObservation(**SCOPE, intent_sha256=ledger.digest(bad))
            self.assertEqual(self.store.append(bad, obs).status, "Conflict")
        self.assertEqual(self.append(row).status, "Stored")

    def test_mismatched_pins_and_inventory(self):
        first = self.seed()
        row = intent(2, "advance", head=first, candidate=IMAGE2)
        for field in ("expected_receipt", "expected_controller", "inventory"):
            test = {**row, field: "9" * 64}
            self.assertEqual(self.append(test).status, "Conflict")
        self.assertEqual(self.append(row).status, "Stored")

    def test_create_new_and_foreign_or_missing_db(self):
        with self.assertRaises((ledger.Unknown, FileExistsError)):
            ledger.create_review_fixture(self.path, DOMAIN)
        missing = self.path.parent / "missing.db"
        self.assertEqual(ledger.ReviewLedger(missing, DOMAIN).append(*request(intent(1))).status, "Unknown")
        self.assertFalse(missing.exists())
        self.assertEqual(ledger.ReviewLedger(self.path, "9"*64).append(*request(intent(1))).status, "Unknown")
        foreign = self.path.parent / "foreign.db"
        with closing(sqlite3.connect(foreign)) as conn:
            conn.execute("CREATE TABLE foreign_data(id INTEGER)")
            conn.commit()
        before = foreign.read_bytes()
        self.assertEqual(ledger.ReviewLedger(foreign, DOMAIN).append(*request(intent(1))).status, "Unknown")
        self.assertEqual(foreign.read_bytes(), before)

    def test_append_only_and_schema_tamper_refusal(self):
        self.seed()
        with closing(sqlite3.connect(self.path)) as conn:
            for sql in ("UPDATE ledger_events SET digest='x'", "DELETE FROM ledger_events",
                        "UPDATE ledger_domain SET domain='x'", "DELETE FROM ledger_domain",
                        "INSERT INTO ledger_domain VALUES('x')"):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql)
                conn.rollback()
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT OR REPLACE INTO ledger_events SELECT epoch,operation,receipt,digest FROM ledger_events")
            conn.rollback()
            conn.execute("DROP TRIGGER events_no_delete")
            conn.commit()
        self.assertEqual(self.append(intent(1)).status, "Unknown")

    def test_chain_corruption_even_with_restored_schema(self):
        self.seed()
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("DROP TRIGGER events_no_update")
            conn.execute("UPDATE ledger_events SET digest='x'")
            conn.execute(ledger._SCHEMA["events_no_update"])
            conn.commit()
        self.assertEqual(self.append(intent(1)).status, "Unknown")

    def test_hardlink_refusal(self):
        linked = self.path.parent / "linked.db"
        try:
            os.link(self.path, linked)
        except OSError:
            self.skipTest("hardlink unavailable")
        self.assertEqual(self.append(intent(1)).status, "Unknown")
        self.assertEqual(ledger.ReviewLedger(linked, DOMAIN).append(*request(intent(1))).status, "Unknown")

    def test_crash_before_and_after_commit(self):
        row = intent(1)
        for target, code in ((crash_before_commit, 83), (crash_after_commit, 84)):
            # First subprocess drops uncommitted insert; second commits it but
            # never sends a receipt. Only the second can leave durable history.
            process = multiprocessing.get_context("spawn").Process(target=target, args=(str(self.path), row))
            process.start()
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail("process timeout")
            self.assertEqual(process.exitcode, code)
        result = self.append(row)
        self.assertEqual(result.status, "Historical")
        self.assertEqual(self.head(result)["epoch"], 1)

    def test_concurrent_same_epoch_cas(self):
        first = self.seed()
        ctx = multiprocessing.get_context("spawn")
        ready, out = ctx.Event(), ctx.Queue()
        processes = [ctx.Process(target=concurrent_append, args=(str(self.path),
            intent(i, "advance", head=first, candidate=image), ready, out))
            for i, image in ((2, IMAGE2), (3, IMAGE3))]
        for p in processes:
            p.start()
        ready.set()
        for p in processes:
            p.join(10)
            if p.is_alive():
                p.terminate()
                p.join()
                self.fail("process timeout")
            self.assertEqual(p.exitcode, 0)
        self.assertEqual(sorted([out.get(timeout=2), out.get(timeout=2)]), ["Conflict", "Stored"])

    def test_restore_boundary_explicitly_not_a_whole_store_witness(self):
        first = self.seed()
        backup = self.path.parent / "same-domain-backup.db"
        with closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
        current = self.append(intent(2, "advance", head=first, candidate=IMAGE2))
        self.assertEqual(current.status, "Stored")
        self.assertEqual(self.append(intent(3, "advance", head=first, candidate=IMAGE3)).status, "Conflict")
        # A coherent entire ledger backup still looks valid to this isolated
        # engine: a separate continuity witness is required for this threat.
        restored = ledger.ReviewLedger(backup, DOMAIN)
        self.assertEqual(restored.append(*request(intent(3, "advance", head=first, candidate=IMAGE3))).status, "Stored")


if __name__ == "__main__":
    unittest.main()
