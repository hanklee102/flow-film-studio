"""Modular Starlette route builders for Flow Film Studio."""

from ._helpers import err_data, ok_data, v3_err
from .companion_engines import build_companion_engine_routes
from .ecosystem_studios import build_ecosystem_studio_routes
from .spatial_memory import build_spatial_memory_routes
from .studio_floor import build_studio_floor_routes
from .v3_studio import build_v3_studio_routes
from .v4_cinematography import build_v4_cinematography_routes

__all__ = [
    "v3_err",
    "ok_data",
    "err_data",
    "build_v3_studio_routes",
    "build_v4_cinematography_routes",
    "build_ecosystem_studio_routes",
    "build_companion_engine_routes",
    "build_spatial_memory_routes",
    "build_studio_floor_routes",
]
