"""RERA INSIGHT - Backend Server Launcher.

Run this script from the project root:
    python run_backend.py
"""
import os
import sys
from pathlib import Path

# Add project root and backend directory to Python sys.path
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
SCRAPER_DIR = BACKEND_DIR / "scraper"

for p in (str(PROJECT_ROOT), str(BACKEND_DIR), str(SCRAPER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

if __name__ == "__main__":
    import socket
    import uvicorn

    # Report if port 8000 is already occupied instead of terminating unrelated processes
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", 8000)) == 0:
            print("ERROR: Port 8000 is already in use on 127.0.0.1. Stop the existing process and retry.")
            sys.exit(1)

    print("=" * 60)
    print("  RERA INSIGHT - Starting FastAPI Backend Server")
    print(f"  Project Root: {PROJECT_ROOT}")
    print(f"  Backend Dir:  {BACKEND_DIR}")
    print("  API Docs:     http://127.0.0.1:8000/docs")
    print("  Health Check: http://127.0.0.1:8000/api/health")
    print("=" * 60)

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        app_dir=str(BACKEND_DIR),
        log_level="info",
    )

