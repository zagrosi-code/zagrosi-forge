"""Orders and their summaries."""
from dataclasses import dataclass, field

from . import regions


def _count(value, name, minimum):
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")
    return value


@dataclass(frozen=True)
class Line:
    sku: str
    quantity: int
    unit_cents: int

    def __post_init__(self):
        if not isinstance(self.sku, str) or not self.sku:
            raise ValueError("sku is required")
        _count(self.quantity, "quantity", 1)
        _count(self.unit_cents, "unit_cents", 0)

    def subtotal_cents(self):
        return self.quantity * self.unit_cents


@dataclass
class Order:
    region: str
    lines: list = field(default_factory=list)

    def __post_init__(self):
        regions.rate_bp(self.region)

    def add(self, sku, quantity, unit_cents):
        line = Line(sku, quantity, unit_cents)
        self.lines.append(line)
        return line

    def subtotal_cents(self):
        return sum(line.subtotal_cents() for line in self.lines)

    def summary(self):
        return {"region": self.region, "lines": len(self.lines), "subtotal_cents": self.subtotal_cents()}
