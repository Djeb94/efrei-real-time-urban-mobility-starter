"""Construction des graphiques Plotly et de la carte Folium à partir des données de l'API."""
from __future__ import annotations

from html import escape
from typing import Any

import folium
import pandas as pd
import plotly.graph_objects as go

LEVEL_ORDER = ["critique", "faible", "correct", "inconnu"]
LEVEL_LABELS = {
    "critique": "Critique (< 20 %)",
    "faible": "Faible (20-40 %)",
    "correct": "Correct (≥ 40 %)",
    "inconnu": "Inconnu",
}
LEVEL_COLORS = {"critique": "#dc3c3d", "faible": "#f18a59", "correct": "#0aac23", "inconnu": "#9c9c9c"}
SERIES_COLOR = "#257de0"
TEXT_SECONDARY = "#666666"
GRID_COLOR = "#e6e6e6"
PARIS_CENTER = (48.8566, 2.3522)


def base_layout(fig: go.Figure, title: str, x_title: str = "", y_title: str = "") -> go.Figure:
    """Applique une mise en forme sobre et commune à tous les graphiques."""
    fig.update_layout(
        title={"text": title, "font": {"size": 15}},
        template="plotly_white",
        margin={"l": 10, "r": 10, "t": 45, "b": 10},
        height=320,
        showlegend=False,
        hoverlabel={"font_size": 13},
        bargap=0.25,
    )
    fig.update_xaxes(title=x_title, showgrid=False, color=TEXT_SECONDARY)
    fig.update_yaxes(title=y_title, gridcolor=GRID_COLOR, color=TEXT_SECONDARY, rangemode="tozero")
    return fig


def battery_level_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Compte les véhicules par niveau de batterie, dans l'ordre critique → inconnu."""
    counts = df["battery_level"].value_counts() if not df.empty else pd.Series(dtype=int)
    return pd.DataFrame({
        "level": LEVEL_ORDER,
        "label": [LEVEL_LABELS[level] for level in LEVEL_ORDER],
        "count": [int(counts.get(level, 0)) for level in LEVEL_ORDER],
    })


def status_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Compte les véhicules disponibles, réservés et désactivés."""
    if df.empty:
        values = [0, 0, 0]
    else:
        values = [int(df["is_available"].sum()), int(df["is_reserved"].sum()), int(df["is_disabled"].sum())]
    return pd.DataFrame({"status": ["Disponible", "Réservé", "Désactivé"], "count": values})


def battery_levels_figure(df: pd.DataFrame) -> go.Figure:
    """Barres du nombre de véhicules par niveau de batterie, aux couleurs des niveaux."""
    data = battery_level_counts(df)
    fig = go.Figure(go.Bar(
        x=data["label"], y=data["count"], text=data["count"], textposition="outside",
        marker={"color": [LEVEL_COLORS[level] for level in data["level"]], "cornerradius": 4},
        hovertemplate="%{x} : %{y} véhicules<extra></extra>",
    ))
    return base_layout(fig, "Répartition des niveaux de batterie", y_title="véhicules")


def range_histogram(df: pd.DataFrame) -> go.Figure:
    """Histogramme des autonomies estimées en kilomètres."""
    values = df["range_km"].dropna() if not df.empty else pd.Series(dtype=float)
    fig = go.Figure(go.Histogram(
        x=values, xbins={"size": 5}, marker={"color": SERIES_COLOR, "cornerradius": 4},
        hovertemplate="%{x} km : %{y} véhicules<extra></extra>",
    ))
    return base_layout(fig, "Distribution des autonomies", x_title="autonomie (km)", y_title="véhicules")


def status_figure(df: pd.DataFrame) -> go.Figure:
    """Barres horizontales de la répartition des statuts."""
    data = status_counts(df)
    fig = go.Figure(go.Bar(
        x=data["count"], y=data["status"], orientation="h", text=data["count"], textposition="outside",
        marker={"color": SERIES_COLOR, "cornerradius": 4},
        hovertemplate="%{y} : %{x} véhicules<extra></extra>",
    ))
    fig = base_layout(fig, "Répartition des statuts", x_title="véhicules")
    fig.update_yaxes(autorange="reversed", gridcolor="rgba(0,0,0,0)")
    return fig


def line_figure(df: pd.DataFrame, x: str, y: str, title: str, unit: str, color: str = SERIES_COLOR) -> go.Figure:
    """Courbe d'évolution d'une mesure dans le temps, avec infobulle au survol."""
    data = df if not df.empty else pd.DataFrame({x: [], y: []})
    fig = go.Figure(go.Scatter(
        x=data[x], y=data[y], mode="lines+markers", line={"color": color, "width": 2},
        marker={"size": 8}, hovertemplate=f"%{{x|%d/%m %H:%M}} : %{{y}} {unit}<extra></extra>",
    ))
    fig = base_layout(fig, title, y_title=unit)
    fig.update_layout(hovermode="x unified")
    return fig


POPUP_FIELDS = {
    "bike_id": "Véhicule", "battery": "Batterie", "level": "Niveau", "range": "Autonomie",
    "available": "Disponible", "type": "Type", "last_reported": "Dernière remontée",
}


def popup_properties(vehicle: dict[str, Any]) -> dict[str, str]:
    """Prépare les champs texte (échappés) de la fiche affichée au clic sur un véhicule."""
    battery, range_km, last = vehicle.get("battery_pct"), vehicle.get("range_km"), vehicle.get("last_reported")
    level = vehicle.get("battery_level") if vehicle.get("battery_level") in LEVEL_COLORS else "inconnu"
    values = {
        "bike_id": str(vehicle["bike_id"]),
        "battery": f"{battery:.0f} %" if pd.notna(battery) else "inconnue",
        "level": LEVEL_LABELS[level],
        "range": f"{range_km:.1f} km" if pd.notna(range_km) else "inconnue",
        "available": "oui" if vehicle.get("is_available") else "non",
        "type": str(vehicle.get("vehicle_type_id", "")),
        "last_reported": last.strftime("%d/%m %H:%M UTC") if pd.notna(last) else "inconnue",
    }
    return {**{key: escape(value) for key, value in values.items()}, "color": LEVEL_COLORS[level]}


def vehicles_geojson(df: pd.DataFrame) -> dict[str, Any]:
    """Convertit les véhicules en FeatureCollection GeoJSON (un point par véhicule)."""
    features = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [v["lon"], v["lat"]]},
         "properties": popup_properties(v)}
        for v in df.to_dict("records")
    ]
    return {"type": "FeatureCollection", "features": features}


def marker_style(feature: dict[str, Any]) -> dict[str, Any]:
    """Style d'un point : remplissage à la couleur de son niveau de batterie."""
    return {"fillColor": feature["properties"]["color"], "color": "#ffffff", "weight": 1, "fillOpacity": 0.9}


def vehicle_map(df: pd.DataFrame) -> folium.Map:
    """Carte de Paris avec une couche GeoJSON unique, colorée selon le niveau de batterie."""
    fmap = folium.Map(location=PARIS_CENTER, zoom_start=12, prefer_canvas=True)
    folium.GeoJson(
        vehicles_geojson(df),
        name="véhicules",
        marker=folium.CircleMarker(radius=5, fill=True),
        style_function=marker_style,
        tooltip=folium.GeoJsonTooltip(fields=["bike_id"], labels=False),
        popup=folium.GeoJsonPopup(fields=list(POPUP_FIELDS), aliases=list(POPUP_FIELDS.values())),
    ).add_to(fmap)
    return fmap
