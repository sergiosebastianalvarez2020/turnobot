"""Local entry point for TurnoBot's isolated commercial demo.

Run with ``python run_demo.py``. The process deliberately removes integration
credentials from its environment before importing the application.
"""

import os
import secrets
from pathlib import Path

_OUTBOUND_SECRET_PREFIXES = (
    "SMTP_",
    "EMAIL_",
    "WHATSAPP_",
    "META_",
    "TWILIO_",
    "GOOGLE_",
    "GEMINI_",
    "OPENAI_",
    "GROQ_",
    "OPENROUTER_",
    "CEREBRAS_",
    "STRIPE_",
    "MERCADOPAGO_",
    "PAYMENT_",
    "TURNOBOT_METRICS_",
)


def prepare_demo_environment() -> None:
    """Select the local SQLite demo and remove inherited integration config."""
    os.environ["DEMO_MODE"] = "1"
    os.environ["DB_BACKEND"] = "sqlite"
    os.environ.pop("DATABASE_URL", None)
    os.environ["FLASK_ENV"] = "development"
    os.environ["COOKIE_SECURE"] = "1"
    os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)
    os.environ.pop("ADMIN_PASSWORD", None)
    os.environ.pop("ADMIN_PASSWORD_HASH", None)
    os.environ.pop("TRUSTED_PROXY_COUNT", None)
    os.environ["PUBLIC_BASE_URL"] = "http://localhost:5050"
    for key in list(os.environ):
        if key.startswith(_OUTBOUND_SECRET_PREFIXES):
            os.environ.pop(key, None)
    (Path(__file__).resolve().parent / "var" / "demo").mkdir(parents=True, exist_ok=True)


def main() -> None:
    prepare_demo_environment()
    from application import create_app

    application = create_app()
    application.run(host="127.0.0.1", port=5050, debug=False, threaded=True)


if __name__ == "__main__":
    main()
