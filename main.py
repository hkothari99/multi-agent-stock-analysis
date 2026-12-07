"""
Cloud / Container Entrypoint for Indian Stock Analysis & Multi-Agent Terminal
Listens on PORT environment variable and binds to 0.0.0.0.
Portable across Embarko, Render, Railway, Fly.io, AWS, or VPS.
"""
import os
from app import app, init_db, start_background_daemons, logger

if __name__ == "__main__":
    init_db()
    # Safe idempotent daemon guard (avoids duplicate scanner threads on import)
    start_background_daemons()
    port = int(os.environ.get("PORT", 5000))
    logger.info(f"Starting server on port {port}...")

    # Cloud binding: 0.0.0.0 and PORT, debug=False
    app.run(host="0.0.0.0", port=port, debug=False)
