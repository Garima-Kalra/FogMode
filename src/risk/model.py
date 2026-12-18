"""Connection-risk model (PROJECT_SPEC.md section 7). Pure Python: no AWS, no clock, no I/O.

All times and durations are in minutes. arr and dep are measured from the same
reference point, so only their difference matters.
"""

from __future__ import annotations

from math import erfc, sqrt

BASE_SD_MIN = 2.0
SD_GROWTH_PER_MIN = 0.25
MAX_SD_MIN = 15.0


def spread(age_min: float) -> float:
    """SD of a train's expected time, given minutes since its last update.

    Starts at BASE_SD_MIN, grows by SD_GROWTH_PER_MIN per minute, capped at MAX_SD_MIN.
    Negative age (clock skew) counts as 0.
    """
    age = max(0.0, age_min)
    sd = BASE_SD_MIN + SD_GROWTH_PER_MIN * age
    return min(MAX_SD_MIN, sd)


def p_miss(
    arr: float,
    arr_sd: float,
    dep: float,
    dep_sd: float = 0.0,
    walk: float = 5.0,
    walk_sd: float = 2.0,
) -> float:
    """P(real margin < 0), where real margin ~ Normal(dep - arr - walk, combined sd).

    With no uncertainty at all (combined sd == 0) the outcome is certain: 0.0 or 1.0.
    """
    margin = dep - arr - walk
    sd = sqrt(arr_sd**2 + dep_sd**2 + walk_sd**2)
    if sd == 0:
        return 1.0 if margin < 0 else 0.0
    return 0.5 * erfc(margin / (sd * sqrt(2)))
