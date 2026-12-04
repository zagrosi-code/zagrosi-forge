# Tax on orders

Finance needs sales tax on orders. Add `Order.tax_cents()` and
`Order.total_cents()` (subtotal plus tax), and add `tax_cents` and `total_cents`
to the dictionary `Order.summary()` returns. An order's tax rate is its region's
rate from `shop.regions.rate_bp`. An order without lines has no tax.

Preserve the existing behavior: `Line` and `Order` validation and messages,
`subtotal_cents`, the existing summary keys and the partner CSV feed. Add tests
for the new behavior. Use the standard library only.
