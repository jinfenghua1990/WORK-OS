"""Loopback queue endpoint for an already running 8086 instance."""
import os
os.environ["DB_POOL_SIZE"] = "2"
os.environ["DB_MAX_OVERFLOW"] = "0"
os.environ["RAW_DB_POOL_SIZE"] = "1"
os.environ["RAW_DB_MAX_OVERFLOW"] = "0"
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import Response
from app.main import app

origins = ("http://127.0.0.1:8086", "http://localhost:8086")
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                   allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type"])

@app.middleware("http")
async def limit_access(request, call_next):
    if (request.headers.get("origin") not in origins or
        request.headers.get("host") not in ("127.0.0.1:18086", "localhost:18086") or
        request.url.path not in ("/api/v1/treasury/invoice-queue/input",
                                 "/api/v1/treasury/invoice-queue/output")
        and not request.url.path.startswith("/api/v1/treasury/invoice-queue/jobs/")):
        return Response(status_code=403)
    return await call_next(request)
