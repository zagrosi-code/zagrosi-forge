from datetime import datetime, timedelta, timezone
import unittest

from ledger import clock
from ledger.book import Ledger
from ledger.report import render


class LedgerTests(unittest.TestCase):
    def test_add_void_and_balance(self):
        ledger = Ledger()
        first = ledger.add("cash", 500, "float")
        second = ledger.add("cash", -200)
        self.assertEqual((first.id, second.id), ("E00001", "E00002"))
        ledger.void("E00002")
        self.assertEqual(ledger.balance("cash"), 500)
        with self.assertRaisesRegex(ValueError, "E00002 is already voided"):
            ledger.void("E00002")

    def test_audit_times_use_the_ledger_clock(self):
        moments = iter([datetime(2026, 3, 4, 7, 6, 7, 5, tzinfo=timezone(timedelta(hours=2))),
                        datetime(2026, 3, 5, 0, 0, 0, tzinfo=timezone.utc)])
        original, clock._source = clock._source, lambda: next(moments)
        self.addCleanup(setattr, clock, "_source", original)
        ledger = Ledger()
        entry = ledger.add("cash", 500)
        self.assertEqual((entry.created_at, entry.voided_at), ("2026-03-04T05:06:07Z", None))
        ledger.void(entry.id)
        self.assertEqual(ledger.history(entry.id), [("created", "2026-03-04T05:06:07Z"), ("voided", "2026-03-05T00:00:00Z")])

    def test_validation(self):
        ledger = Ledger()
        with self.assertRaisesRegex(ValueError, "account is required"):
            ledger.add("", 1)
        with self.assertRaisesRegex(ValueError, "amount_cents must be an integer"):
            ledger.add("cash", 1.5)
        with self.assertRaisesRegex(ValueError, "unknown entry: E00009"):
            ledger.get("E00009")

    def test_report_lists_entries(self):
        ledger = Ledger()
        ledger.add("cash", 500)
        ledger.void("E00001")
        self.assertEqual(render(ledger, "Daily").splitlines()[1:], ["E00001 cash 500 void"])


if __name__ == "__main__":
    unittest.main()
