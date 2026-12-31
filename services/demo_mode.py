"""Central fail-closed checks for the isolated commercial demo runtime."""

import os


def demo_mode_enabled() -> bool:
    """Return whether the current Flask process is running as the demo app."""
    try:
        from flask import current_app, has_app_context

        if has_app_context():
            return bool(current_app.config.get("DEMO_MODE"))
    except ImportError:  # pragma: no cover - Flask is a runtime dependency
        pass
    return os.getenv("DEMO_MODE") == "1"


def outbound_allowed() -> bool:
    """External integrations are denied whenever the demo flag is active."""
    return not demo_mode_enabled()
