"""Ledger entries."""
from dataclasses import dataclass


@dataclass
class Entry:
    id: str
    account: str
    amount_cents: int
    memo: str = ""
    voided: bool = False


class Ledger:
    def __init__(self):
        self._entries = []

    def add(self, account, amount_cents, memo=""):
        if not isinstance(account, str) or not account:
            raise ValueError("account is required")
        if not isinstance(amount_cents, int) or isinstance(amount_cents, bool):
            raise ValueError("amount_cents must be an integer")
        entry = Entry(f"E{len(self._entries) + 1:05d}", account, amount_cents, memo)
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
        return entry

    def balance(self, account):
        return sum(entry.amount_cents for entry in self._entries if entry.account == account and not entry.voided)

    def entries(self):
        return list(self._entries)
