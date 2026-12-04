"""Extraction des données brutes depuis Dott GBFS et Open-Meteo, avec nouvelles tentatives."""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, TypeVar

from starter.api.dott_api import GBFSError, get_vehicles
from starter.api.weather_api import WeatherAPIError, get_current_weather

logger = logging.getLogger(__name__)
T = TypeVar("T")


def with_retry(
    func: Callable[[], T],
    attempts: int = 3,
    delay: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Exécute func et la relance après une erreur d'API, avec une attente croissante."""
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except (GBFSError, WeatherAPIError) as exc:
            if attempt == attempts:
                raise
            logger.warning("Tentative %d/%d échouée : %s", attempt, attempts, exc)
            sleep(delay * attempt)
    raise ValueError("attempts doit être supérieur ou égal à 1")


def extract_vehicles() -> list[dict[str, Any]]:
    """Récupère la liste brute des véhicules libres Dott."""
    return with_retry(get_vehicles)


def extract_weather(latitude: float, longitude: float) -> dict[str, Any]:
    """Récupère la réponse brute Open-Meteo pour la position donnée."""
    return with_retry(lambda: get_current_weather(latitude=latitude, longitude=longitude))
