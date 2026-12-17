"""FastAPI REST layer exposing domain analytics services."""

from __future__ import annotations

from termometro_inflacao.api.app import (
    PersonalInflationRequest,
    ShockSimulationRequest,
    app,
    create_app,
)

__all__ = [
    "PersonalInflationRequest",
    "ShockSimulationRequest",
    "app",
    "create_app",
]
