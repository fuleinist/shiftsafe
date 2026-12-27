"""UV dose model. Pure arithmetic, no I/O.

The dose model follows the WHO Global Solar UV Index guidance: one standard
erythemal dose (SED) is roughly 0.9 times the UV index for one hour of full
exposure. Burn time uses Fitzpatrick-type skin MED values (SED until burning).
These are estimates. They are not medical advice and not a compliance record.
"""

from __future__ import annotations

# Standard erythemal dose (SED) before burning, by skin type.
SKIN_MED_SED = {1: 2.0, 2: 2.5, 3: 3.0, 4: 4.5, 5: 6.0, 6: 10.0}

SKIN_LABELS = {
    1: "Type I",
    2: "Type II",
    3: "Type III",
    4: "Type IV",
    5: "Type V",
    6: "Type VI",
}

# One hour at UV index u delivers 0.9 * u standard erythemal doses.
SED_PER_UVI_HOUR = 0.9

# Sunscreen reapply prompt threshold (UV 3+ needs protection) and interval.
REAPPLY_THRESHOLD = 3.0
REAPPLY_EVERY_HOURS = 2

UNAVAILABLE_REASON = "The forecast has no UV values."


def category(uvi):
    """WHO UV category for a UV index value. None in gives None out."""
    if uvi is None:
        return None
    value = round(float(uvi), 1)
    if value < 3:
        return "low"
    if value < 6:
        return "moderate"
    if value < 8:
        return "high"
    if value < 11:
        return "very-high"
    return "extreme"


def dose_rate(uvi):
    """Standard erythemal doses per hour at this UV index."""
    if uvi is None:
        return 0.0
    return SED_PER_UVI_HOUR * max(0.0, float(uvi))


def burn_minutes(uvi, skin, spf=0):
    """Minutes of exposure before burning. None when there is no UV.

    With spf > 0 the minutes are multiplied by spf (theoretical protection).
    """
    if uvi is None or uvi <= 0:
        return None
    minutes = SKIN_MED_SED[skin] * 60.0 / (SED_PER_UVI_HOUR * float(uvi))
    if spf and spf > 0:
        minutes *= float(spf)
    return int(round(minutes))


def reapply_flags(values):
    """One boolean per hour: True at sunscreen apply/reapply prompt hours.

    The first hour at UV >= 3 starts the chain. Every second hour after that
    is flagged while its UV is still >= 3. A missing UV value breaks the chain.
    """
    flags = [False] * len(values)
    start = None
    for index, value in enumerate(values):
        if value is not None and value >= REAPPLY_THRESHOLD:
            start = index
            break
    if start is None:
        return flags
    index = start
    while index < len(values):
        value = values[index]
        if value is None:
            break
        if value >= REAPPLY_THRESHOLD:
            flags[index] = True
        index += REAPPLY_EVERY_HOURS
    return flags


def build_uv(rows, skin, spf):
    """Return (hour_additions, uv_block) for the shift hour rows.

    Each row needs a "time" (ISO) key and may carry "uv" (float or None).
    All UV arithmetic lives here so planner.py stays thin.
    """
    values = [row.get("uv") for row in rows]
    available = any(value is not None for value in values)
    flags = reapply_flags(values)

    additions = []
    cumulative = 0.0
    for value, flag in zip(values, flags):
        if value is None:
            additions.append(
                {
                    "uv_index": None,
                    "uv_category": None,
                    "uv_dose_sed": None,
                    "uv_cumulative_sed": None,
                    "uv_reapply": False,
                }
            )
        else:
            cumulative += dose_rate(value)
            additions.append(
                {
                    "uv_index": round(float(value), 1),
                    "uv_category": category(value),
                    "uv_dose_sed": round(dose_rate(value), 2),
                    "uv_cumulative_sed": round(cumulative, 2),
                    "uv_reapply": flag,
                }
            )

    block = {
        "available": available,
        "skin_type": skin,
        "skin_label": SKIN_LABELS.get(skin),
        "spf": spf,
        "peak_uv": None,
        "peak_time": None,
        "peak_category": None,
        "hours_over_3": None,
        "hours_over_8": None,
        "protection_window": None,
        "reapply_times": [],
        "total_dose_sed": None,
        "burn_minutes": None,
        "burn_minutes_spf": None,
        "summary": None,
        "source": "Open-Meteo hourly uv_index",
    }
    if not available:
        block["reason"] = UNAVAILABLE_REASON
        return additions, block

    peak_index = max(
        (index for index, value in enumerate(values) if value is not None),
        key=lambda index: values[index],
    )
    peak_value = values[peak_index]
    peak_uv = round(float(peak_value), 1)
    block["peak_uv"] = peak_uv
    block["peak_time"] = rows[peak_index]["time"][11:16]
    block["peak_category"] = category(peak_value)
    block["hours_over_3"] = sum(
        1 for value in values if value is not None and value >= REAPPLY_THRESHOLD
    )
    block["hours_over_8"] = sum(1 for value in values if value is not None and value >= 8)

    protected = [
        index for index, value in enumerate(values) if value is not None and value >= REAPPLY_THRESHOLD
    ]
    if protected:
        block["protection_window"] = {
            "start": rows[protected[0]]["time"][11:16],
            "end": rows[protected[-1]]["time"][11:16],
        }

    block["reapply_times"] = [
        rows[index]["time"][11:16] for index, flag in enumerate(flags) if flag
    ]
    block["total_dose_sed"] = round(
        sum(dose_rate(value) for value in values if value is not None), 1
    )

    burn = burn_minutes(peak_value, skin, 0)
    block["burn_minutes"] = burn
    if spf and spf > 0 and burn is not None:
        block["burn_minutes_spf"] = burn_minutes(peak_value, skin, spf)

    label = SKIN_LABELS.get(skin, f"Type {skin}")
    parts = [f"Peak UV {peak_uv:.1f} ({block['peak_category']}) at {block['peak_time']}."]
    if burn is not None:
        parts.append(f"Unprotected {label} skin burns in about {burn} minutes.")
    if block["reapply_times"]:
        parts.append("Reapply sunscreen at " + ", ".join(block["reapply_times"][:3]) + ".")
    block["summary"] = " ".join(parts)

    return additions, block