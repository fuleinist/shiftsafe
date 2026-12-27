import csv
import io

import pytest
from fastapi.testclient import TestClient

from shiftsafe.app import create_app
from shiftsafe.providers import ForecastUnavailable

from conftest import make_payload

DATE = "2026-11-17"


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_place_search_finds_cherrybrook(client):
    body = client.get("/api/places", params={"q": "cherry"}).json()
    assert body["places"][0]["name"] == "Cherrybrook"
    assert body["places"][0]["state"] == "NSW"


def test_place_search_returns_everything_for_an_empty_query(client):
    body = client.get("/api/places").json()
    assert body["count"] == body["total"] >= 50


def test_unknown_place_is_404(client):
    response = client.get("/api/plan", params={"place": "atlantis"})
    assert response.status_code == 404
    assert "Unknown place" in response.json()["detail"]


def test_plan_happy_path(client):
    response = client.get("/api/plan", params={"place": "cherrybrook", "date": DATE})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["place"]["name"] == "Cherrybrook"
    assert body["date"] == DATE
    assert body["plan"]["start"] == "05:00"
    assert len(body["plan"]["hours"]) == 8
    assert body["data"]["mode"] == "live"
    assert body["available_dates"] == [DATE]


def test_plan_defaults_to_the_first_available_date(client):
    body = client.get("/api/plan", params={"place": "cherrybrook"}).json()
    assert body["date"] in body["available_dates"]


def test_bad_date_lists_available_dates(client):
    response = client.get("/api/plan", params={"place": "cherrybrook", "date": "2026-12-01"})
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["available_dates"] == [DATE]


def test_unknown_intensity_is_rejected(client):
    response = client.get(
        "/api/plan", params={"place": "cherrybrook", "date": DATE, "intensity": "sprint"}
    )
    assert response.status_code == 400
    assert "intensity" in response.json()["detail"]


def test_shift_that_runs_past_midnight_is_rejected(client):
    response = client.get(
        "/api/plan",
        params={"place": "cherrybrook", "date": DATE, "latest_start": 20, "shift_hours": 8},
    )
    assert response.status_code == 400
    assert "24:00" in response.json()["detail"]


def test_csv_export_has_one_row_per_hour(client):
    response = client.get("/api/plan.csv", params={"place": "cherrybrook", "date": DATE})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 8
    assert rows[0]["hour"] == "05:00"
    assert "wbgt_c" in rows[0]


def test_csv_export_sets_a_filename(client):
    response = client.get("/api/plan.csv", params={"place": "cherrybrook", "date": DATE})
    assert "shiftsafe-2026-11-17-cherrybrook.csv" in response.headers["content-disposition"]


def test_second_request_is_served_from_cache(tmp_path):
    calls = {"count": 0}

    def counting_fetcher(lat, lon):
        calls["count"] += 1
        return make_payload()

    app = create_app(cache_path=tmp_path / "cache.db", fetcher=counting_fetcher)
    client = TestClient(app)
    first = client.get("/api/plan", params={"place": "cherrybrook", "date": DATE})
    second = client.get("/api/plan", params={"place": "cherrybrook", "date": DATE})
    assert first.status_code == 200 and second.status_code == 200
    assert calls["count"] == 1
    assert second.json()["data"]["mode"] == "cache"


def test_snapshot_is_used_when_the_api_is_down(snapshot_client):
    response = snapshot_client.get(
        "/api/plan", params={"place": "cherrybrook", "date": "2026-11-17"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["mode"] == "snapshot"
    assert "not a current forecast" in body["data"]["note"]
    assert len(body["plan"]["hours"]) == 8


def test_far_away_point_has_no_snapshot(snapshot_client):
    response = snapshot_client.get(
        "/api/plan", params={"lat": -12.4634, "lon": 130.8456, "date": "2026-11-17"}
    )
    assert response.status_code == 503


def test_lat_lon_without_place_works(client):
    response = client.get(
        "/api/plan", params={"lat": -33.733, "lon": 151.05, "date": DATE, "crew": 2}
    )
    assert response.status_code == 200
    assert response.json()["place"]["name"] == "-33.733, 151.050"


def test_missing_location_is_rejected(client):
    response = client.get("/api/plan", params={"date": DATE})
    assert response.status_code == 400
    assert "place" in response.json()["detail"]


def test_meta_lists_the_three_intensities(client):
    body = client.get("/api/meta").json()
    assert [item["id"] for item in body["intensities"]] == ["light", "moderate", "heavy"]
    assert body["places"] >= 50


def test_index_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "shiftsafe" in response.text.lower()


def test_plan_uv_block(client):
    response = client.get("/api/plan", params={"place": "cherrybrook", "date": DATE})
    assert response.status_code == 200
    uv = response.json()["plan"]["uv"]
    assert uv["available"] is True
    assert uv["skin_type"] == 2
    assert uv["skin_label"] == "Type II"
    assert uv["spf"] == 30
    assert uv["peak_uv"] == 10.0
    assert uv["peak_time"] == "12:00"
    assert uv["peak_category"] == "very-high"
    assert uv["hours_over_3"] == 6
    assert uv["hours_over_8"] == 3
    assert uv["protection_window"] == {"start": "07:00", "end": "12:00"}
    assert uv["reapply_times"] == ["07:00", "09:00", "11:00"]
    assert uv["total_dose_sed"] == 39.2
    assert uv["burn_minutes"] == 17
    assert uv["burn_minutes_spf"] == 500
    assert uv["summary"].startswith("Peak UV 10.0 (very-high) at 12:00.")
    assert uv["source"] == "Open-Meteo hourly uv_index"


def test_plan_hours_carry_uv_fields(client):
    body = client.get("/api/plan", params={"place": "cherrybrook", "date": DATE}).json()
    rows = {row["label"]: row for row in body["plan"]["hours"]}
    assert rows["05:00"]["uv_index"] == 0.0
    assert rows["05:00"]["uv_category"] == "low"
    assert rows["05:00"]["uv_dose_sed"] == 0.0
    assert rows["05:00"]["uv_cumulative_sed"] == 0.0
    assert rows["05:00"]["uv_reapply"] is False
    assert rows["07:00"]["uv_index"] == 3.2
    assert rows["07:00"]["uv_reapply"] is True
    assert rows["12:00"]["uv_index"] == 10.0
    assert rows["12:00"]["uv_reapply"] is False


def test_custom_skin_and_spf_change_burn_minutes(client):
    body = client.get(
        "/api/plan", params={"place": "cherrybrook", "date": DATE, "skin": 1, "spf": 0}
    ).json()
    uv = body["plan"]["uv"]
    assert uv["skin_type"] == 1
    assert uv["skin_label"] == "Type I"
    assert uv["spf"] == 0
    # Type I MED 2.0 SED at UV 10: 120/9 = 13.33 -> 13 minutes, no SPF.
    assert uv["burn_minutes"] == 13
    assert uv["burn_minutes_spf"] is None

    body = client.get(
        "/api/plan", params={"place": "cherrybrook", "date": DATE, "skin": 6, "spf": 50}
    ).json()
    uv = body["plan"]["uv"]
    assert uv["skin_label"] == "Type VI"
    # Type VI MED 10 SED at UV 10: 600/9 = 66.67 -> 67 minutes.
    assert uv["burn_minutes"] == 67
    assert uv["burn_minutes_spf"] == 3333


@pytest.mark.parametrize(
    "params",
    [
        {"skin": 7},
        {"skin": 0},
        {"skin": "two"},
        {"spf": 20},
        {"spf": "fifty"},
    ],
)
def test_invalid_skin_or_spf_is_400(client, params):
    query = {"place": "cherrybrook", "date": DATE}
    query.update(params)
    response = client.get("/api/plan", params=query)
    assert response.status_code == 400
    response = client.get("/api/plan.csv", params=query)
    assert response.status_code == 400


def test_csv_has_uv_columns(client):
    response = client.get("/api/plan.csv", params={"place": "cherrybrook", "date": DATE})
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert "uv_index" in rows[0]
    assert "uv_category" in rows[0]
    assert "uv_dose_sed" in rows[0]
    assert "uv_cumulative_sed" in rows[0]
    assert "uv_reapply" in rows[0]
    assert rows[0]["uv_reapply"] == "no"
    assert rows[2]["uv_reapply"] == "yes"
    assert rows[7]["uv_index"] == "10.0"
    assert rows[7]["uv_category"] == "very-high"


def test_snapshot_uv_is_unavailable(snapshot_client):
    response = snapshot_client.get(
        "/api/plan", params={"place": "cherrybrook", "date": "2026-11-17"}
    )
    assert response.status_code == 200
    uv = response.json()["plan"]["uv"]
    assert uv["available"] is False
    assert uv["reason"] == "The forecast has no UV values."
    assert uv["skin_type"] == 2
    assert uv["skin_label"] == "Type II"
    assert uv["spf"] == 30
    assert uv["peak_uv"] is None
    assert uv["hours_over_3"] is None
    assert uv["reapply_times"] == []
    assert all(row["uv_index"] is None for row in response.json()["plan"]["hours"])


def test_partial_uv_stays_available(tmp_path):
    payload = make_payload()
    values = payload["hourly"].pop("uv_index")
    payload["hourly"]["uv_index"] = [
        None if hour in (7, 8, 9) else value for hour, value in enumerate(values)
    ]
    app = create_app(cache_path=tmp_path / "cache.db", fetcher=lambda lat, lon: payload)
    client = TestClient(app)
    body = client.get("/api/plan", params={"place": "cherrybrook", "date": DATE}).json()
    uv = body["plan"]["uv"]
    assert uv["available"] is True
    rows = {row["label"]: row for row in body["plan"]["hours"]}
    # Missing hours stay null and are never interpolated.
    assert rows["07:00"]["uv_index"] is None
    assert rows["07:00"]["uv_dose_sed"] is None
    assert rows["07:00"]["uv_cumulative_sed"] is None
    assert rows["08:00"]["uv_reapply"] is False
    # The reapply chain restarts after the gap.
    assert rows["10:00"]["uv_reapply"] is True
    assert rows["12:00"]["uv_reapply"] is True
    assert uv["reapply_times"] == ["10:00", "12:00"]


def test_meta_uv_block(client):
    body = client.get("/api/meta").json()
    uv = body["uv"]
    assert uv["default_skin"] == 2
    assert uv["default_spf"] == 30
    assert [item["id"] for item in uv["skin_types"]] == [1, 2, 3, 4, 5, 6]
    assert uv["skin_types"][1]["label"] == "Type II"
    assert [item["id"] for item in uv["spf_options"]] == [0, 15, 30, 50]
    assert uv["spf_options"][0]["label"] == "None"