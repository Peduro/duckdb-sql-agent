# Entry point for Vercel, which looks for a FastAPI `app` in index.py at the project root.
# Locally, run the same app with: uvicorn api.main:app
from api.main import app  # noqa: F401
