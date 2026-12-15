"""Add to Wardrobe: API plus the web app, at http://127.0.0.1:8000"""
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from config import FRONTEND_DIR, HOST, PORT, STORAGE_DIR
from database import init_db
from routes import avatar, outfits, tryon, wardrobe

app = FastAPI(title="Add to Wardrobe API")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

OWN_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
EXTENSION_SCHEMES = ("chrome-extension://", "moz-extension://")


@app.middleware("http")
async def only_our_own_pages(request: Request, call_next):
    """Stop other websites open in the browser from changing the wardrobe."""
    origin = request.headers.get("origin")
    if origin and origin not in OWN_ORIGINS and not origin.startswith(EXTENSION_SCHEMES):
        return JSONResponse({"detail": "Requests from other websites are not allowed."}, status_code=403)
    response = await call_next(request)
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if not request.url.path.startswith("/storage/"):
        response.headers["Cache-Control"] = "no-cache"  # pick up app updates right away
    return response


init_db()
for module in (avatar, wardrobe, tryon, outfits):
    app.include_router(module.router)

# Static mounts go last: "/" would otherwise swallow the API routes above.
app.mount("/storage", StaticFiles(directory=STORAGE_DIR), name="storage")
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, access_log=False)
