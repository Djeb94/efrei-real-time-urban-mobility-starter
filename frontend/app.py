"""Dashboard Streamlit de supervision de la flotte Dott, alimenté uniquement par l'API FastAPI."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from frontend import api_client as api
from frontend import charts

PERIODS = {"6 heures": timedelta(hours=6), "24 heures": timedelta(hours=24),
           "3 jours": timedelta(days=3), "7 jours": timedelta(days=7)}
CACHE_TTL = 60


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_kpis() -> dict[str, Any]:
    """KPI de la flotte, mis en cache une minute."""
    return api.fetch_kpis()


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_vehicles(params: tuple[tuple[str, Any], ...]) -> pd.DataFrame:
    """Véhicules filtrés, mis en cache par combinaison de filtres."""
    return api.fetch_vehicles(dict(params))


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_timeseries(period: str) -> pd.DataFrame:
    """Série temporelle de la flotte sur la période choisie."""
    end = datetime.now(timezone.utc)
    return api.fetch_timeseries(end - PERIODS[period], end)


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_weather() -> pd.DataFrame:
    """Dernières observations météo."""
    return api.fetch_weather()


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_vehicle_types() -> list[str]:
    """Types de véhicules pour le filtre."""
    return api.fetch_vehicle_types()


def paris_time(value: Any) -> str:
    """Formate une date en heure de Paris (jj/mm hh:mm), ou un tiret si absente."""
    if value is None or pd.isna(value):
        return "—"
    return pd.Timestamp(value).tz_convert("Europe/Paris").strftime("%d/%m %H:%M")


def number(value: Optional[float], unit: str = "", decimals: int = 0) -> str:
    """Formate un nombre pour un KPI, ou un tiret s'il est absent."""
    if value is None:
        return "—"
    return f"{value:,.{decimals}f}".replace(",", " ") + unit


def sidebar_filters(vehicle_types: list[str]) -> dict[str, Any]:
    """Affiche les filtres et l'actualisation dans la barre latérale, retourne les choix."""
    st.sidebar.header("Filtres")
    critical_only = st.sidebar.toggle("Uniquement batterie < 20 %", key="critical_only")
    battery = st.sidebar.slider("Batterie (%)", 0, 100, (0, 100), key="battery")
    range_km = st.sidebar.slider("Autonomie (km)", 0, 100, (0, 100), key="range_km")
    availability = st.sidebar.radio("Disponibilité", ["Tous", "Disponibles", "Indisponibles"], key="availability")
    vehicle_type = st.sidebar.selectbox("Type de véhicule", ["Tous", *vehicle_types], key="vehicle_type")
    period = st.sidebar.selectbox("Période de l'historique", list(PERIODS), index=1, key="period")
    st.sidebar.header("Actualisation")
    auto_refresh = st.sidebar.toggle("Automatique (vérifie chaque minute)", value=True, key="auto_refresh")
    if st.sidebar.button("Rafraîchir maintenant", key="refresh"):
        st.cache_data.clear()
    st.sidebar.caption(
        "« Disponible » = ni désactivé ni réservé. Règle simplifiée : "
        "elle ne garantit pas la disponibilité commerciale."
    )
    params = api.vehicle_params(battery, range_km, availability, vehicle_type, critical_only, 100)
    return {"params": params, "period": period, "auto_refresh": auto_refresh}


def render_header(ingestion: Optional[dict[str, Any]], weather: pd.DataFrame) -> None:
    """Titre, date de dernière ingestion et météo courante."""
    st.title("Real-Time Urban Mobility Intelligence")
    parts = ["Flotte Dott à Paris"]
    if ingestion:
        parts.append(f"Dernière ingestion : **{paris_time(ingestion['snapshot_ts'])}** ({ingestion['status']})")
    else:
        parts.append("Aucune ingestion enregistrée")
    if not weather.empty:
        now = weather.iloc[0]
        parts.append(f"Météo : {now['temperature_c']:.1f} °C, {now['humidity_pct']:.0f} % d'humidité, "
                     f"vent {now['wind_speed_kmh']:.0f} km/h")
    st.markdown(" · ".join(parts))


def render_kpis(kpis: dict[str, Any]) -> None:
    """Les 8 indicateurs clés de la flotte entière."""
    first, second = st.columns(4), st.columns(4)
    first[0].metric("Véhicules", number(kpis["total"]))
    first[1].metric("Disponibles", number(kpis["available"]))
    first[2].metric("Batterie moyenne", number(kpis["avg_battery"], " %", 1))
    first[3].metric("Critiques (< 20 %)", number(kpis["critical"]))
    second[0].metric("Désactivés", number(kpis["disabled"]))
    second[1].metric("Réservés", number(kpis["reserved"]))
    second[2].metric("Autonomie moyenne", number(kpis["avg_range_km"], " km", 1))
    second[3].metric("Âge médian des données", number(kpis["median_data_age_min"], " min", 1))


def render_legend() -> None:
    """Légende des couleurs de batterie de la carte."""
    items = [
        f"<span style='color:{charts.LEVEL_COLORS[level]}; font-size:18px'>●</span> {charts.LEVEL_LABELS[level]}"
        for level in charts.LEVEL_ORDER
    ]
    st.markdown("&nbsp;&nbsp;&nbsp;".join(items), unsafe_allow_html=True)


def render_vehicle_detail(bike_id: str) -> None:
    """Fiche détaillée d'un véhicule cliqué : état courant et historique de batterie."""
    try:
        detail = api.fetch_vehicle_detail(bike_id)
    except api.ApiError as exc:
        st.warning(f"Fiche indisponible : {exc}")
        return
    vehicle = detail["vehicle"]
    st.subheader("Fiche du véhicule")
    st.caption(bike_id)
    cols = st.columns(3)
    cols[0].metric("Batterie", number(vehicle["battery_pct"], " %"))
    cols[1].metric("Autonomie", number(vehicle["range_km"], " km", 1))
    cols[2].metric("Disponible", "oui" if vehicle["is_available"] else "non")
    history = detail["history"]
    if history.empty:
        st.info("Pas d'historique disponible pour ce véhicule.")
    else:
        st.plotly_chart(charts.line_figure(history, "snapshot_ts", "battery_pct",
                                           "Batterie sur 24 h", "%"), width="stretch")


def render_map(vehicles: pd.DataFrame) -> None:
    """Carte des véhicules filtrés et fiche du véhicule cliqué."""
    if vehicles.empty:
        st.info("Aucun véhicule ne correspond aux filtres.")
        return
    render_legend()
    map_col, detail_col = st.columns([3, 1])
    with map_col:
        clicked = st_folium(charts.vehicle_map(vehicles), height=560, use_container_width=True,
                            returned_objects=["last_object_clicked_tooltip"], key="map")
    with detail_col:
        bike_id = ((clicked or {}).get("last_object_clicked_tooltip") or "").strip()
        if bike_id:
            render_vehicle_detail(bike_id)
        else:
            st.info("Cliquez sur un véhicule pour afficher sa fiche.")


def render_charts(vehicles: pd.DataFrame, timeseries: pd.DataFrame, weather: pd.DataFrame) -> None:
    """Les 7 graphiques : 3 répartitions (selon les filtres) et 4 évolutions temporelles."""
    figures = [
        charts.battery_levels_figure(vehicles),
        charts.range_histogram(vehicles),
        charts.status_figure(vehicles),
        charts.line_figure(timeseries, "snapshot_ts", "avg_battery", "Évolution de la batterie moyenne", "%"),
        charts.line_figure(timeseries, "snapshot_ts", "critical", "Évolution des véhicules critiques",
                           "véhicules", charts.LEVEL_COLORS["critique"]),
        charts.line_figure(timeseries, "snapshot_ts", "available", "Évolution des véhicules disponibles",
                           "véhicules"),
        charts.line_figure(weather, "observed_at", "temperature_c", "Température à Paris", "°C"),
    ]
    for start in range(0, len(figures), 2):
        cols = st.columns(2)
        for col, fig in zip(cols, figures[start:start + 2]):
            col.plotly_chart(fig, width="stretch")


def render_critical(critical: pd.DataFrame) -> None:
    """Cas d'usage : liste immédiate des véhicules dont la batterie est inférieure à 20 %."""
    st.metric("Véhicules à recharger en priorité", number(len(critical)))
    if critical.empty:
        st.success("Aucun véhicule sous 20 % de batterie.")
        return
    table = critical[["bike_id", "battery_pct", "range_km", "is_available", "lat", "lon", "last_reported"]].copy()
    table["last_reported"] = table["last_reported"].map(paris_time)
    st.dataframe(table, width="stretch", hide_index=True, column_config={
        "bike_id": "Véhicule", "battery_pct": st.column_config.NumberColumn("Batterie (%)", format="%.0f"),
        "range_km": st.column_config.NumberColumn("Autonomie (km)", format="%.1f"),
        "is_available": "Disponible", "last_reported": "Dernière remontée",
    })
    st.download_button("Télécharger la liste (CSV)", critical.to_csv(index=False).encode("utf-8"),
                       "vehicules_critiques.csv", "text/csv")


@st.fragment(run_every=timedelta(seconds=60))
def watch_new_data(known_snapshot: Optional[str]) -> None:
    """Vérifie chaque minute si une nouvelle collecte est arrivée et recharge la page si oui."""
    try:
        latest = api.fetch_latest_ingestion()
    except api.ApiError:
        return
    if latest and latest["snapshot_ts"] != known_snapshot:
        st.cache_data.clear()
        st.rerun(scope="app")


def main() -> None:
    """Assemble la page : filtres, en-tête, KPI puis onglets carte, graphiques et critiques."""
    st.set_page_config(page_title="Urban Mobility Intelligence", page_icon="🚲", layout="wide")
    try:
        choices = sidebar_filters(load_vehicle_types())
        ingestion = api.fetch_latest_ingestion()
        weather = load_weather()
        kpis = load_kpis()
        vehicles = load_vehicles(tuple(sorted(choices["params"].items())))
        critical = load_vehicles((("battery_level", "critique"),))
        timeseries = load_timeseries(choices["period"])
    except api.ApiError as exc:
        st.error(f"Impossible de joindre l'API ({api.api_url()}) : {exc}")
        st.stop()

    render_header(ingestion, weather)
    render_kpis(kpis)
    st.caption(f"KPI : flotte entière. Carte et graphiques : {len(vehicles)} véhicules selon les filtres.")
    tab_map, tab_charts, tab_critical = st.tabs(["Carte", "Graphiques", "Batterie < 20 %"])
    with tab_map:
        render_map(vehicles)
    with tab_charts:
        render_charts(vehicles, timeseries, weather)
    with tab_critical:
        render_critical(critical)
    if choices["auto_refresh"]:
        watch_new_data(ingestion["snapshot_ts"] if ingestion else None)


main()
