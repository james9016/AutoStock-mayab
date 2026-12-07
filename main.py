import base64
import html
import io
import json
import os
import re
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request, status
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

import database
import models
import security

app = FastAPI(title="AutoStock Mayab")
app.add_middleware(GZipMiddleware, minimum_size=500)

TZ_CANCUN = ZoneInfo("America/Cancun")
WHATSAPP_MOSTRADOR = re.sub(r"\D", "", os.getenv("WHATSAPP_MOSTRADOR", "529980000000"))

INTENTOS_LOGIN_FALLIDOS: dict[str, list[float]] = {}
INTENTOS_PIN_FALLIDOS: dict[int, list[float]] = {}
MAX_ENTRADAS_RATE_LIMIT = 5000


def _limpiar_rate_limit_si_crece(diccionario: dict, ventana_seg: int, ahora_ts: float):
    if len(diccionario) > MAX_ENTRADAS_RATE_LIMIT:
        expiradas = [
            k
            for k, ts_list in diccionario.items()
            if not ts_list or (ahora_ts - max(ts_list)) > ventana_seg
        ]
        for k in expiradas:
            diccionario.pop(k, None)


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def a_utc_aware(dt: datetime | None) -> datetime | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def formatear_cancun(dt: datetime | None, fmt: str = "%d/%m/%Y %H:%M") -> str:
    aware = a_utc_aware(dt)
    if not aware:
        return "Reciente"
    return aware.astimezone(TZ_CANCUN).strftime(fmt)


def a_decimal(valor, default: str = "0.00") -> Decimal:
    if valor is None:
        return Decimal(default)
    if isinstance(valor, Decimal):
        return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    try:
        return Decimal(str(valor).strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return Decimal(default)
def _es_origen_valido(request: Request) -> bool:
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if not host:
        return False
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    fuente = origin or referer
    if not fuente:
        return not bool(request.cookies.get("access_token"))
    parsed = urllib.parse.urlparse(fuente)
    return (parsed.hostname or "").lower() == host


@app.middleware("http")
async def agregar_cabeceras_seguridad(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if not _es_origen_valido(request):
            return JSONResponse(
                {"detail": "Origen de petición no autorizado (CSRF)"}, status_code=403
            )
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(self), microphone=(self)"
    if security.es_entorno_seguro(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/static/manifest.json")
def get_manifest():
    ruta = os.path.join(os.path.dirname(__file__), "static", "manifest.json")
    if os.path.exists(ruta):
        return FileResponse(ruta, media_type="application/json")
    return JSONResponse(
        {
            "name": "AutoStock Mayab",
            "short_name": "AutoStock",
            "start_url": "/mostrador",
            "display": "standalone",
            "background_color": "#0f172a",
            "theme_color": "#0f172a",
        }
    )


@app.get("/static/sw.js")
def get_serviceworker():
    ruta = os.path.join(os.path.dirname(__file__), "static", "sw.js")
    if os.path.exists(ruta):
        return FileResponse(ruta, media_type="application/javascript")
    return HTMLResponse(
        "self.addEventListener('fetch', () => {});", media_type="application/javascript"
    )


@app.on_event("startup")
def on_startup():
    import seed

    models.Base.metadata.create_all(bind=database.engine)
    db = database.SessionLocal()
    try:
        seed.seed_database(db)
    finally:
        db.close()


STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

templates = Jinja2Templates(directory="templates")


@app.get("/api/vehiculos.json")
def obtener_catalogo_vehiculos():
    import seed

    return JSONResponse(
        content={"vehiculos": seed.DICCIONARIO_VEHICULOS, "rangos": seed.RANGOS_MODELOS_MX},
        headers={"Cache-Control": "public, max-age=86400"},
)
