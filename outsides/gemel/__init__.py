"""Live Gemel coding being outside: polls GitHub issues, triages with repo context, and reports to Matrix."""
from .service import GemelOutsideService, main

__all__ = ["GemelOutsideService", "main"]
