from __future__ import annotations

import os
import sys
from pathlib import Path

# Include bundled packages directory if deployed on Catalyst AppSail
PKG_DIR = Path(__file__).resolve().parent / "packages"
if PKG_DIR.exists() and str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

import uvicorn  # noqa: E402

if __name__ == "__main__":
    port = int(
        os.environ.get("X_ZOHO_CATALYST_LISTEN_PORT")
        or os.environ.get("PORT")
        or "8000"
    )
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
