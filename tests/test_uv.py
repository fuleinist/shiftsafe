"""Unit tests for the pure UV dose model."""

from shiftsafe import uv


def test_category_boundaries():
    assert uv.category(0) == "low"
    assert uv.category(2.9) == "low"
    assert uv.category(3) == "moderate"
    assert uv.category(5.9) == "moderate"
    assert uv.category(6) == "high"
    assert uv.category(7.9) == "high"
    assert uv.category(8) == "very-high"
    assert uv.category(10.9) == "very-high"
    assert uv.category(11) == "extreme"
    assert uv.category(None) is None


def test_dose_rate():
    assert uv.dose_rate(10) == 9.0
    assert uv.dose_rate(2.5) == 2.25
    assert uv.dose_rate(0) == 0.0
    assert uv.dose_rate(-3) == 0.0
    assert uv.dose_rate(None) == 0.0


def test_burn_minutes_type_two_at_uv_ten():
    # 2.5 SED * 60 / (0.9 * 10) = 16.67 -> 17 minutes.
    assert uv.burn_minutes(10, 2) == 17


def test_burn_minutes_with_spf():
    # 16.67 minutes * 30 = 500.
    assert uv.burn_minutes(10, 2, 30) == 500
    # spf 0 means no sunscreen: same as unprotected.
    assert uv.burn_minutes(10, 2, 0) == 17


def test_burn_minutes_is_none_without_uv():
    assert uv.burn_minutes(0, 2) is None
    assert uv.burn_minutes(-1, 2) is None
    assert uv.burn_minutes(None, 2) is None


def test_reapply_flags_start_at_uv_three():
    assert uv.reapply_flags([1, 2, 3, 4, 5, 6]) == [False, False, True, False, True, False]


def test_reapply_flags_skip_hours_below_three_but_chain_continues():
    # The candidate at index 2 is below 3, so it is not flagged, but the
    # every-2-hours chain still runs.
    assert uv.reapply_flags([3, 1, 1, 3]) == [True, False, False, False]
    assert uv.reapply_flags([3, 1, 3, 3]) == [True, False, True, False]


def test_reapply_flags_break_on_missing_uv():
    # A None UV value on a candidate hour breaks the chain entirely.
    assert uv.reapply_flags([3, 3, None, 3]) == [True, False, False, False]
    # A None off the candidate chain does not break it.
    assert uv.reapply_flags([2, 3, None, 3]) == [False, True, False, True]
    assert uv.reapply_flags([None, None, None]) == [False, False, False]


def test_build_uv_unavailable_when_no_values():
    rows = [{"time": "2026-11-17T08:00"}, {"time": "2026-11-17T09:00", "uv": None}]
    additions, block = uv.build_uv(rows, 2, 30)
    assert block["available"] is False
    assert block["reason"] == "The forecast has no UV values."
    assert block["skin_type"] == 2
    assert block["skin_label"] == "Type II"
    assert block["spf"] == 30
    assert block["peak_uv"] is None
    assert block["hours_over_3"] is None
    assert block["protection_window"] is None
    assert block["reapply_times"] == []
    assert block["total_dose_sed"] is None
    assert block["burn_minutes"] is None
    assert block["burn_minutes_spf"] is None
    assert block["summary"] is None
    assert all(row["uv_index"] is None for row in additions)
    assert all(row["uv_reapply"] is False for row in additions)


def test_build_uv_per_hour_and_block():
    rows = [
        {"time": "2026-11-17T08:00", "uv": 2.0},
        {"time": "2026-11-17T09:00", "uv": 5.0},
        {"time": "2026-11-17T10:00", "uv": None},
        {"time": "2026-11-17T11:00", "uv": 9.0},
    ]
    additions, block = uv.build_uv(rows, 2, 30)

    assert additions[0] == {
        "uv_index": 2.0,
        "uv_category": "low",
        "uv_dose_sed": 1.8,
        "uv_cumulative_sed": 1.8,
        "uv_reapply": False,
    }
    assert additions[1] == {
        "uv_index": 5.0,
        "uv_category": "moderate",
        "uv_dose_sed": 4.5,
        "uv_cumulative_sed": 6.3,
        "uv_reapply": True,
    }
    # A missing hour stays null. It is never interpolated and never 0.
    assert additions[2] == {
        "uv_index": None,
        "uv_category": None,
        "uv_dose_sed": None,
        "uv_cumulative_sed": None,
        "uv_reapply": False,
    }
    assert additions[3]["uv_index"] == 9.0
    assert additions[3]["uv_category"] == "very-high"
    assert additions[3]["uv_dose_sed"] == 8.1
    assert additions[3]["uv_cumulative_sed"] == 14.4
    assert additions[3]["uv_reapply"] is True

    assert block["available"] is True
    assert block["skin_type"] == 2
    assert block["skin_label"] == "Type II"
    assert block["spf"] == 30
    assert block["peak_uv"] == 9.0
    assert block["peak_time"] == "11:00"
    assert block["peak_category"] == "very-high"
    assert block["hours_over_3"] == 2
    assert block["hours_over_8"] == 1
    assert block["protection_window"] == {"start": "09:00", "end": "11:00"}
    assert block["reapply_times"] == ["09:00", "11:00"]
    assert block["total_dose_sed"] == 14.4
    assert block["burn_minutes"] == 19
    expected_spf = round(uv.SKIN_MED_SED[2] * 60 / (uv.SED_PER_UVI_HOUR * 9.0) * 30)
    assert block["burn_minutes_spf"] == expected_spf
    assert block["summary"].startswith("Peak UV 9.0 (very-high) at 11:00.")
    assert "Unprotected Type II skin burns in about 19 minutes." in block["summary"]
    assert "Reapply sunscreen at 09:00, 11:00." in block["summary"]


def test_build_uv_summary_drops_missing_parts():
    rows = [{"time": "2026-11-17T08:00", "uv": 2.0}]
    _, block = uv.build_uv(rows, 2, 30)
    # UV never reaches 3: no reapply sentence, no burn claim change.
    assert block["summary"] == "Peak UV 2.0 (low) at 08:00. Unprotected Type II skin burns in about 83 minutes."
    assert block["reapply_times"] == []
    assert block["protection_window"] is None