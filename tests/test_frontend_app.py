from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
import streamlit_folium
from streamlit.testing.v1 import AppTest

from frontend import api_client as api

APP = str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")
NOW = pd.Timestamp(datetime(2026, 12, 4, 9, tzinfo=timezone.utc))
VEHICLE = {"bike_id": "a", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35, "battery_pct": 12.0,
           "battery_level": "critique", "range_km": 8.0, "is_available": True, "is_reserved": False,
           "is_disabled": False, "last_reported": NOW, "snapshot_ts": NOW}
KPIS = {"total": 1, "available": 1, "avg_battery": 12.0, "critical": 1, "disabled": 0, "reserved": 0,
        "avg_range_km": 8.0, "median_data_age_min": 4.2, "snapshot_ts": NOW, "last_ingestion_at": NOW}


@pytest.fixture
def fake_api(monkeypatch):
    """Remplace chaque appel HTTP du dashboard par des données fixes et enregistre les paramètres."""
    st.cache_data.clear()
    state = {"vehicle_params": [], "clicked": None, "detail_error": False, "ingestion": {"snapshot_ts": "2026-12-04T09:00:00Z",
                                                                                       "status": "success"}}

    def fetch_vehicle_detail(bike_id, hours=24):
        if state["detail_error"]:
            raise api.ApiError("down", 503)
        history = pd.DataFrame([{"snapshot_ts": NOW, "battery_pct": 12.0}]) if bike_id == "a" else pd.DataFrame()
        return {"vehicle": VEHICLE, "history": history}

    monkeypatch.setattr(api, "fetch_kpis", lambda: KPIS)
    monkeypatch.setattr(api, "fetch_vehicles", lambda p: state["vehicle_params"].append(p) or pd.DataFrame([VEHICLE]))
    monkeypatch.setattr(api, "fetch_timeseries", lambda s, e: pd.DataFrame(
        [{"snapshot_ts": NOW, "avg_battery": 50.0, "critical": 1, "available": 1}]))
    monkeypatch.setattr(api, "fetch_weather", lambda limit=96: pd.DataFrame(
        [{"observed_at": NOW, "temperature_c": 6.5, "humidity_pct": 92.0, "wind_speed_kmh": 2.0}]))
    monkeypatch.setattr(api, "fetch_latest_ingestion", lambda: state["ingestion"])
    monkeypatch.setattr(api, "fetch_vehicle_types", lambda: ["dott_bicycle"])
    monkeypatch.setattr(api, "fetch_vehicle_detail", fetch_vehicle_detail)
    monkeypatch.setattr(streamlit_folium, "st_folium", lambda *a, **k: {"last_object_clicked_tooltip": state["clicked"]})
    yield state
    st.cache_data.clear()


def run_app():
    return AppTest.from_file(APP, default_timeout=60).run()


def test_dashboard_renders_kpis_and_tabs(fake_api):
    at = run_app()
    assert not at.exception
    assert at.title[0].value == "Real-Time Urban Mobility Intelligence"
    assert "Dernière ingestion : **04/12 10:00** (success)" in at.markdown[0].value
    assert "Météo : 6.5 °C" in at.markdown[0].value
    labels = [metric.label for metric in at.metric]
    for label in ["Véhicules", "Disponibles", "Batterie moyenne", "Critiques (< 20 %)", "Désactivés",
                  "Réservés", "Autonomie moyenne", "Âge médian des données"]:
        assert label in labels
    assert [tab.label for tab in at.tabs] == ["Carte", "Graphiques", "Batterie < 20 %"]
    assert any("Cliquez sur un véhicule" in info.value for info in at.info)


def test_critical_filter_is_sent_to_api(fake_api):
    at = run_app()
    at.sidebar.toggle(key="critical_only").set_value(True).run()
    assert {"battery_level": "critique"}.items() <= fake_api["vehicle_params"][-1].items()


def test_click_shows_vehicle_detail(fake_api):
    fake_api["clicked"] = " a "
    at = run_app()
    assert not at.exception
    assert any(sub.value == "Fiche du véhicule" for sub in at.subheader)


def test_click_on_vehicle_without_history(fake_api):
    fake_api["clicked"] = "b"
    at = run_app()
    assert any("Pas d'historique" in info.value for info in at.info)


def test_detail_error_is_reported(fake_api):
    fake_api["clicked"] = "a"
    fake_api["detail_error"] = True
    at = run_app()
    assert any("Fiche indisponible" in warning.value for warning in at.warning)


def test_without_ingestion_or_weather(fake_api, monkeypatch):
    fake_api["ingestion"] = None
    monkeypatch.setattr(api, "fetch_weather", lambda limit=96: pd.DataFrame())
    monkeypatch.setattr(api, "fetch_vehicles", lambda p: pd.DataFrame())
    monkeypatch.setattr(api, "fetch_kpis", lambda: {**KPIS, "avg_battery": None})
    at = run_app()
    assert not at.exception
    assert "Aucune ingestion enregistrée" in at.markdown[0].value
    assert any("Aucun véhicule ne correspond" in info.value for info in at.info)
    assert any("Aucun véhicule sous 20 %" in success.value for success in at.success)


def test_api_down_shows_error(fake_api, monkeypatch):
    def down():
        raise api.ApiError("API injoignable")

    monkeypatch.setattr(api, "fetch_vehicle_types", down)
    at = run_app()
    assert "Impossible de joindre l'API" in at.error[0].value
    assert not at.metric


def test_refresh_button_clears_cache(fake_api):
    at = run_app()
    at.sidebar.button(key="refresh").click().run()
    assert not at.exception


def test_watch_new_data_reruns_on_new_snapshot(fake_api):
    at = run_app()
    fake_api["ingestion"] = {"snapshot_ts": "2026-12-04T09:05:00Z", "status": "success"}
    at.run()
    assert not at.exception
