"""Plain-text ledger reports."""
from datetime import datetime


def render(ledger, title):
    lines = [f"{title} (generated {datetime.now().isoformat(timespec='seconds')})"]
    for entry in ledger.entries():
        state = " void" if entry.voided else ""
        lines.append(f"{entry.id} {entry.account} {entry.amount_cents}{state}")
    return "\n".join(lines) + "\n"
