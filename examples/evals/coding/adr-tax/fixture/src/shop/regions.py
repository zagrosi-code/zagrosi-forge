"""Sales tax rates per region, in basis points."""

RATES_BP = {"north": 825, "south": 600, "east": 475, "west": 0}


def rate_bp(region):
    try:
        return RATES_BP[region]
    except KeyError:
        raise ValueError(f"unknown region: {region}") from None
