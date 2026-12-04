"""Ledger entries."""
from dataclasses import dataclass

from . import clock


@dataclass
class Entry:
    id: str
    account: str
    amount_cents: int
    memo: str = ""
    voided: bool = False
    created_at: str | None = None
    voided_at: str | None = None


def _stamp_now():
    return clock.stamp(clock.now())


class Ledger:
    def __init__(self):
        self._entries = []

    def add(self, account, amount_cents, memo=""):
        if not isinstance(account, str) or not account:
            raise ValueError("account is required")
        if not isinstance(amount_cents, int) or isinstance(amount_cents, bool):
            raise ValueError("amount_cents must be an integer")
        entry = Entry(f"E{len(self._entries) + 1:05d}", account, amount_cents, memo, created_at=_stamp_now())
        self._entries.append(entry)
        return entry

    def get(self, entry_id):
        for entry in self._entries:
            if entry.id == entry_id:
                return entry
        raise ValueError(f"unknown entry: {entry_id}")

    def void(self, entry_id):
        entry = self.get(entry_id)
        if entry.voided:
            raise ValueError(f"{entry_id} is already voided")
        entry.voided = True
        entry.voided_at = _stamp_now()
        return entry

    def history(self, entry_id):
        entry = self.get(entry_id)
        events = [("created", entry.created_at)]
        if entry.voided:
            events.append(("voided", entry.voided_at))
        return events

    def balance(self, account):
        return sum(entry.amount_cents for entry in self._entries if entry.account == account and not entry.voided)

    def entries(self):
        return list(self._entries)
