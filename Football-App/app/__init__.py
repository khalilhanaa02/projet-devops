"""Application factory for Football Center."""

import os

from flask import Flask

from app.config import Config
from app.routes.api import api_bp
from app.routes.pages import pages_bp
from app.services.sportapi import configure_shared_cache
from app.telemetry import configure_telemetry


def create_app(config_class: type[Config] = Config) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(config_class)

    # Read the key from the environment so missing/empty values are handled safely.
    app.config["SPORTAPI_KEY"] = os.getenv("SPORTAPI_KEY", "")
    configure_shared_cache(app.config.get("CACHE_MAX_ENTRIES", Config.CACHE_MAX_ENTRIES))

    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp)
    configure_telemetry(app)

    return app
