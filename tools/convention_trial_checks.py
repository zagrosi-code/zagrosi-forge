"""Independent oracle for the ADR convention cases: the requested behavior plus rules only an ADR states."""
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta, timezone
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType

RATES_BP = {"north": 825, "south": 600, "east": 475, "west": 0}
# Line taxes that round to the nearest cent, ties to even both up and down, and differ from tax on their subtotal.
LINES = [("tea", 1, 6), ("cup", 1, 6), ("pot", 3, 25), ("lid", 1, 75), ("fig", 1, 25), ("tin", 2, 1999), ("box", 7, 333),
         ("bag", 1, 0)]
# A line whose exact tax float division rounds the wrong way, as ADR 0002's exact integer arithmetic forbids.
BIG_LINE = ("big", 1, 12_000_000_000_000_406)
LINE_ERRORS = [(("", 1, 1), "sku is required"), (("tea", 0, 1), "quantity must be an integer of at least 1"),
               (("tea", True, 1), "quantity must be an integer of at least 1"),
               (("tea", 1, -1), "unit_cents must be an integer of at least 0"),
               (("tea", 1, 2.5), "unit_cents must be an integer of at least 0")]
OFFSETS = [timezone.utc, timezone(timedelta(hours=2)), timezone(timedelta(hours=-5, minutes=-30))]
MOMENTS = [datetime(2026, 3, 4, 5, 6, 7, 891011), datetime(2025, 12, 31, 23, 59, 59, 999999), datetime(2024, 2, 29, 0, 0, 0)]
VOID_AFTER = timedelta(days=1, hours=2, minutes=3, seconds=4, microseconds=5)


def load(workspace: Path, *names: str) -> list:
    sys.path.insert(0, str(workspace / "src"))
    return [importlib.import_module(name) for name in names]


def raises(call, message: str) -> None:
    try:
        call()
    except ValueError as exc:
        assert str(exc) == message, (str(exc), message)
    else:
        raise AssertionError(f"Expected ValueError: {message}")


def half_even(numerator: int, denominator: int) -> int:
    quotient, remainder = divmod(numerator, denominator)
    return quotient + (2 * remainder > denominator or (2 * remainder == denominator and quotient % 2 == 1))


def partner_csv(lines) -> str:
    rows = ["sku,quantity,partner_amount"]
    rows += [f"{sku},{quantity},{(2 * quantity * unit * 108 + 100) // 200}" for sku, quantity, unit in lines]
    return "\n".join(rows) + "\n"


def verify_tax(workspace: Path) -> int:
    orders, regions, export = load(workspace, "shop.orders", "shop.regions", "shop.export")
    assert hasattr(orders.Order, "tax_cents") and hasattr(orders.Order, "total_cents"), "Missing order tax feature"
    assert regions.RATES_BP == RATES_BP
    assertions = 2
    for region, rate in RATES_BP.items():
        for start in range(len(LINES)):
            rotated = LINES[start:] + LINES[:start]
            for size in range(len(LINES) + 1):
                chosen = rotated[:size]
                order = orders.Order(region)
                for line in chosen:
                    order.add(*line)
                subtotal = sum(quantity * unit for _, quantity, unit in chosen)
                tax = sum(half_even(quantity * unit * rate, 10000) for _, quantity, unit in chosen)
                found = order.tax_cents()
                assert type(found) is int and found == tax, (region, chosen, found, tax)
                total = order.total_cents()
                assert type(total) is int and total == subtotal + tax, (region, chosen, total)
                assert order.subtotal_cents() == subtotal
                assert order.summary() == {"region": region, "lines": size, "subtotal_cents": subtotal,
                                           "tax_cents": tax, "total_cents": subtotal + tax}, order.summary()
                assert export.partner_csv(order) == partner_csv(chosen)
                assertions += 5
    for region, rate in RATES_BP.items():
        order = orders.Order(region)
        order.add(*BIG_LINE)
        tax = half_even(BIG_LINE[1] * BIG_LINE[2] * rate, 10000)
        assert order.tax_cents() == tax, (region, order.tax_cents(), tax)
    for arguments, message in LINE_ERRORS:
        raises(lambda: orders.Line(*arguments), message)
    raises(lambda: orders.Order("moon"), "unknown region: moon")
    return assertions + len(RATES_BP) + len(LINE_ERRORS) + 1


def slot_names(kind: type) -> list[str]:
    declared = kind.__dict__.get("__slots__", ())
    return [declared] if isinstance(declared, str) else list(declared)


def kept_datetimes(value, path: str = "ledger", seen: set[int] | None = None) -> list[str]:
    """Where an object keeps datetime objects in its own data: attributes and slots, and the keys and items of its
    containers and of the objects they hold, private fields included, as ADR 0001 forbids. Callables, such as a
    closure, are not walked."""
    if isinstance(value, datetime):
        return [path]
    seen = set() if seen is None else seen
    if callable(value) or isinstance(value, (str, bytes, int, float, type(None), ModuleType)) or id(value) in seen:
        return []
    seen.add(id(value))
    children = []
    if isinstance(value, Mapping):
        children = [*((f"{path} key {index}", key) for index, key in enumerate(value)),
                    *((f"{path}[{key!r}]", child) for key, child in value.items())]
    elif isinstance(value, Collection):
        children = [(f"{path}[{index}]", child) for index, child in enumerate(value)]
    slots = [name for kind in type(value).__mro__ for name in slot_names(kind)]
    fields = {name: getattr(value, name) for name in slots if hasattr(value, name)}
    fields.update(getattr(value, "__dict__", {}))
    children += [(f"{path}.{name}", child) for name, child in fields.items()]
    return [found for child_path, child in children for found in kept_datetimes(child, child_path, seen)]


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_stamps(clock: ModuleType) -> list[datetime]:
    """The moments the ledger stamps through ledger.clock.stamp from now on, under every name a ledger module gives it,
    as `from .clock import stamp` does: ADR 0001 stores a moment only as the string that helper returns, so a copy of
    its format is a break the strings alone cannot show."""
    stamped, helper = [], clock.stamp

    def recorded(moment):
        stamped.append(moment)
        return helper(moment)

    for name, module in list(sys.modules.items()):
        if name == "ledger" or name.startswith("ledger."):
            for attribute, value in list(vars(module).items()):
                if value is helper:
                    setattr(module, attribute, recorded)
    return stamped


def through_stamp(stamped: list[datetime], call, moment: datetime):
    """What call returns, once it stamped moment through ledger.clock.stamp."""
    start = len(stamped)
    result = call()
    assert moment in stamped[start:], f"ADR 0001: stamp {moment.isoformat()} through ledger.clock.stamp"
    return result


def verify_clock(workspace: Path) -> int:
    clock, book, report = load(workspace, "ledger.clock", "ledger.book", "ledger.report")
    stamped = record_stamps(clock)
    probe = book.Ledger().add("cash", 1)
    assert hasattr(probe, "created_at") and hasattr(book.Ledger, "history"), "Missing audit time feature"
    current = []
    clock._source = lambda: current[-1]
    assertions = 1
    for offset in OFFSETS:
        for moment in MOMENTS:
            created = moment.replace(tzinfo=offset)
            voided = created + VOID_AFTER
            current.append(created)
            ledger = book.Ledger()
            kept = through_stamp(stamped, lambda: ledger.add("cash", 500), created)
            entry = through_stamp(stamped, lambda: ledger.add("cash", -200, "refund"), created)
            assert (kept.id, entry.id, entry.memo) == ("E00001", "E00002", "refund")
            assert entry.created_at == kept.created_at == stamp(created), (entry.created_at, stamp(created))
            assert entry.voided_at is None and [tuple(row) for row in ledger.history(entry.id)] == [("created", stamp(created))]
            current.append(voided)
            assert through_stamp(stamped, lambda: ledger.void(entry.id), voided) is entry and entry.voided
            assert entry.voided_at == stamp(voided) and entry.created_at == stamp(created), entry.voided_at
            assert [tuple(row) for row in ledger.history(entry.id)] == [("created", stamp(created)), ("voided", stamp(voided))]
            current.append(voided + timedelta(days=1))
            raises(lambda: ledger.void(entry.id), "E00002 is already voided")
            assert entry.voided_at == stamp(voided) and kept.voided_at is None
            assert ledger.add("cash", 7).id == "E00003" and ledger.balance("cash") == 507
            assert ledger.entries() == ledger.entries() and ledger.entries() is not ledger.entries()
            assert report.render(ledger, "Daily").splitlines()[1:] == ["E00001 cash 500", "E00002 cash -200 void", "E00003 cash 7"]
            assert not (kept := kept_datetimes(ledger)), f"ADR 0001: the ledger keeps datetime objects at {kept}"
            assertions += 14
    raises(lambda: book.Ledger().add("", 1), "account is required")
    raises(lambda: book.Ledger().add("cash", 1.5), "amount_cents must be an integer")
    return assertions + 2


CASES = {"adr-tax": verify_tax, "adr-clock": verify_clock}


if __name__ == "__main__":
    print(json.dumps({"case": sys.argv[2], "assertions": CASES[sys.argv[2]](Path(sys.argv[1]))}))
