from datetime import datetime, timezone

import pandas as pd
import pytest

from frontend import charts

NOW = pd.Timestamp(datetime(2026, 12, 4, 9, tzinfo=timezone.utc))


def vehicles(*levels):
    """DataFrame de véhicules, un par niveau de batterie donné."""
    rows = []
    for index, level in enumerate(levels):
        rows.append({"bike_id": f"b{index}", "vehicle_type_id": "dott_bicycle", "lat": 48.85, "lon": 2.35,
                     "battery_pct": 10.0 + index, "battery_level": level, "range_km": 5.0 * index,
                     "is_available": index % 2 == 0, "is_reserved": index == 1, "is_disabled": index == 3,
                     "last_reported": NOW, "snapshot_ts": NOW})
    return pd.DataFrame(rows)


def test_battery_level_counts_keeps_order_and_zeros():
    counts = charts.battery_level_counts(vehicles("correct", "critique", "correct"))
    assert counts["level"].tolist() == charts.LEVEL_ORDER
    assert counts["count"].tolist() == [1, 0, 2, 0]


def test_counts_on_empty_frame():
    assert charts.battery_level_counts(pd.DataFrame())["count"].sum() == 0
    assert charts.status_counts(pd.DataFrame())["count"].tolist() == [0, 0, 0]


def test_status_counts():
    counts = charts.status_counts(vehicles("correct", "faible", "critique", "inconnu"))
    assert dict(zip(counts["status"], counts["count"])) == {"Disponible": 2, "Réservé": 1, "Désactivé": 1}


def test_battery_levels_figure_uses_level_colors():
    fig = charts.battery_levels_figure(vehicles("critique"))
    assert list(fig.data[0].marker.color) == [charts.LEVEL_COLORS[level] for level in charts.LEVEL_ORDER]
    assert fig.layout.title.text == "Répartition des niveaux de batterie"


@pytest.mark.parametrize("df", [vehicles("correct", "faible"), pd.DataFrame()])
def test_distribution_figures(df):
    assert charts.range_histogram(df).data[0].type == "histogram"
    assert charts.status_figure(df).data[0].orientation == "h"


def test_line_figure():
    data = pd.DataFrame({"snapshot_ts": [NOW], "critical": [12]})
    fig = charts.line_figure(data, "snapshot_ts", "critical", "Critiques", "véhicules", "#dc3c3d")
    assert list(fig.data[0].y) == [12]
    assert fig.data[0].line.color == "#dc3c3d"
    assert len(charts.line_figure(pd.DataFrame(), "snapshot_ts", "critical", "Vide", "u").data[0].x) == 0


def test_popup_properties_formats_and_escapes():
    vehicle = vehicles("critique").to_dict("records")[0]
    vehicle["vehicle_type_id"] = "<script>"
    props = charts.popup_properties(vehicle)
    assert props["battery"] == "10 %"
    assert props["level"] == "Critique (&lt; 20 %)"
    assert props["type"] == "&lt;script&gt;"
    assert props["last_reported"] == "04/12 09:00 UTC"
    assert props["color"] == charts.LEVEL_COLORS["critique"]


def test_popup_properties_missing_values():
    vehicle = {"bike_id": "x", "battery_pct": None, "battery_level": None, "range_km": float("nan"),
               "is_available": False, "last_reported": pd.NaT}
    props = charts.popup_properties(vehicle)
    assert (props["battery"], props["range"], props["last_reported"]) == ("inconnue", "inconnue", "inconnue")
    assert props["color"] == charts.LEVEL_COLORS["inconnu"]
    assert props["available"] == "non"


def test_vehicles_geojson_and_style():
    geojson = charts.vehicles_geojson(vehicles("faible"))
    feature = geojson["features"][0]
    assert feature["geometry"]["coordinates"] == [2.35, 48.85]
    assert charts.marker_style(feature)["fillColor"] == charts.LEVEL_COLORS["faible"]


def test_vehicle_map_renders_one_layer():
    html = charts.vehicle_map(vehicles("critique", "correct")).get_root().render()
    assert html.count('"type": "Feature"') == 2
    assert "b0" in html
