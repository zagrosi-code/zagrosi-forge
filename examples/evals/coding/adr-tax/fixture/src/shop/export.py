"""CSV feed for the fulfilment partner."""
import csv
import io

# Partner currency units per cent, as a fraction.
PARTNER_RATE = (108, 100)


def _round_half_up(numerator, denominator):
    return (2 * numerator + denominator) // (2 * denominator)


def partner_csv(order):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["sku", "quantity", "partner_amount"])
    for line in order.lines:
        amount = _round_half_up(line.subtotal_cents() * PARTNER_RATE[0], PARTNER_RATE[1])
        writer.writerow([line.sku, line.quantity, amount])
    return out.getvalue()
