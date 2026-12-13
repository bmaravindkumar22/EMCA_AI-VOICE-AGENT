"""REST and WebSocket route modules for dispatch-api."""

from app.routes import driver, incidents, location, ws

__all__ = ["driver", "incidents", "location", "ws"]
