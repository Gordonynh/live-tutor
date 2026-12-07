"""REST surface of the tutor service (MVP-ARCH §5)."""

from .routes import build_router

__all__ = ["build_router"]
