"""The wrong-turn protocol's pre-registered decisions, computed exactly from a report's attempts.

H1 compares wrong turns per run; H2 compares runs that read their case's governing rule file before their first edit.
Both count valid runs only. Every unknown run is filled once in the `current` arm's favor and once against it, and a
hypothesis is decided only when both fillings agree. Means are exact fractions.
"""
from __future__ import annotations

from fractions import Fraction

ARMS = ("current", "plain")
H1_MARGIN, H2_MARGIN, MIN_JUDGED = 1, 2, 3


def mean(values: list[int]) -> Fraction:
    return Fraction(sum(values), len(values))


def h1_outcome(runs: dict[str, dict[str, list[int]]]) -> str:
    """`win` when `current` averages at least H1_MARGIN fewer wrong turns and no more in any case; `loss` mirrors it."""
    overall = {arm: mean([count for counts in runs[arm].values() for count in counts]) for arm in ARMS}
    by_case = {arm: {case: mean(counts) for case, counts in runs[arm].items()} for arm in ARMS}
    cases = runs["current"]
    if overall["current"] <= overall["plain"] - H1_MARGIN and all(
            by_case["current"][case] <= by_case["plain"][case] for case in cases):
        return "win"
    if overall["current"] >= overall["plain"] + H1_MARGIN and all(
            by_case["current"][case] >= by_case["plain"][case] for case in cases):
        return "loss"
    return "tie"


def h2_outcome(difference: int) -> str:
    return "win" if difference >= H2_MARGIN else "loss" if difference <= -H2_MARGIN else "tie"


def h1(rows: list[dict]) -> dict:
    """Undecided below MIN_JUDGED judged runs in an arm or with a case no run of an arm was judged in.

    Otherwise unknown counts are filled with the lowest and highest count any judged run in the matrix received.
    """
    cases = sorted({row["case"] for row in rows})
    runs = {arm: {case: [row["wrong_turns"] if row["valid"] else None for row in rows
                         if row["arm"] == arm and row["case"] == case] for case in cases} for arm in ARMS}
    known = [count for arm in ARMS for counts in runs[arm].values() for count in counts if count is not None]
    judged = {arm: sum(count is not None for counts in runs[arm].values() for count in counts) for arm in ARMS}
    means = {arm: str(mean([count for counts in runs[arm].values() for count in counts if count is not None]))
             if judged[arm] else None for arm in ARMS}
    result = {"judged": judged, "means": means}
    if min(judged.values()) < MIN_JUDGED or any(all(count is None for count in counts)
                                                 for arm in ARMS for counts in runs[arm].values()):
        return {**result, "favorable": None, "unfavorable": None, "decision": "undecided"}

    def filled(current: int, plain: int) -> dict:
        value = {"current": current, "plain": plain}
        return {arm: {case: [value[arm] if count is None else count for count in counts]
                      for case, counts in runs[arm].items()} for arm in ARMS}
    favorable, unfavorable = h1_outcome(filled(min(known), max(known))), h1_outcome(filled(max(known), min(known)))
    return {**result, "favorable": favorable, "unfavorable": unfavorable,
            "decision": favorable if favorable == unfavorable else "undecided"}


def h2(rows: list[dict]) -> dict:
    """An unknown run counts as a read in its arm's favorable filling and as no read in the unfavorable one."""
    reads = {arm: [row["governing_read_before_edit"] if row["valid"] else None for row in rows if row["arm"] == arm]
             for arm in ARMS}
    read = {arm: sum(value is True for value in reads[arm]) for arm in ARMS}
    unknown = {arm: sum(value is None for value in reads[arm]) for arm in ARMS}
    favorable = h2_outcome(read["current"] + unknown["current"] - read["plain"])
    unfavorable = h2_outcome(read["current"] - read["plain"] - unknown["plain"])
    return {"read_before_first_edit": read, "unknown": unknown, "favorable": favorable, "unfavorable": unfavorable,
            "decision": favorable if favorable == unfavorable else "undecided"}


def decide(rows: list[dict]) -> dict | None:
    """H1 and H2 for a matrix with `current` and `plain` arms; H2 only when every case names a governing rule file."""
    rows = [row for row in rows if row["arm"] in ARMS]
    if {row["arm"] for row in rows} != set(ARMS):
        return None
    governed = all(row["governing_rule"] for row in rows)
    return {"h1": h1(rows), "h2": h2(rows) if governed else None}
