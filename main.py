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
def subir_archivo_a_storage(data_url: str, carpeta: str) -> str | None:
    if not data_url:
        return None
    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_KEY", "")

    if data_url.startswith("https://"):
        if supabase_url and data_url.startswith(f"{supabase_url}/storage/v1/object/public/"):
            return data_url
        return None

    if not (supabase_url and supabase_key):
        print("[STORAGE ERROR] Faltan SUPABASE_URL o SUPABASE_KEY en variables de entorno.")
        return None

    if not (data_url.startswith("data:") and ";base64," in data_url):
        return None

    try:
        encabezado, b64_data = data_url.split(";base64,", 1)
        mime = encabezado.replace("data:", "").strip().lower()
        permitidos = {
            "image/jpeg": "jpg",
            "image/jpg": "jpg",
            "image/png": "png",
            "image/webp": "webp",
            "application/pdf": "pdf",
        }
        if mime not in permitidos:
            return None

        raw_bytes = base64.b64decode(b64_data, validate=True)
        if len(raw_bytes) > 5 * 1024 * 1024:
            return None

        ext = permitidos[mime]
        nombre_archivo = f"{carpeta}/{uuid.uuid4().hex}.{ext}"
        endpoint = f"{supabase_url}/storage/v1/object/fotos-autostock/{nombre_archivo}"

        req = urllib.request.Request(endpoint, data=raw_bytes, method="POST")
        req.add_header("Authorization", f"Bearer {supabase_key}")
        req.add_header("apikey", supabase_key)
        req.add_header("Content-Type", mime)

        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status in (200, 201):
                return f"{supabase_url}/storage/v1/object/public/fotos-autostock/{nombre_archivo}"
    except Exception as e:
        print(f"[STORAGE ERROR] No se pudo subir archivo: {e}")
    return None


def subir_fotos_a_storage(url_imagen_raw: str | None, carpeta: str, limite: int) -> list[str]:
    if not url_imagen_raw:
        return []
    try:
        lista_items = (
            json.loads(url_imagen_raw) if url_imagen_raw.startswith("[") else [url_imagen_raw]
        )
    except Exception:
        lista_items = [url_imagen_raw]

    urls_finales = []
    for item in lista_items[:limite]:
        if not item:
            continue
        url_subida = subir_archivo_a_storage(str(item), carpeta)
        if url_subida:
            urls_finales.append(url_subida)
    return urls_finales


async def enviar_alerta_whatsapp_task(telefono: str, producto_id: int, nombre_pieza: str):
    print(f"[NOTIFICACION] Afiliado ({telefono}): Refacción #{producto_id} ({nombre_pieza}) vendida.")


@app.get("/", response_class=HTMLResponse)
@app.get("/mostrador", response_class=HTMLResponse)
def vista_mostrador(
    request: Request,
    db: Session = Depends(database.get_db),
    usuario: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    ahora = ahora_utc()
    rol_str = (
        (usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol))
        if usuario
        else "Publico"
    )
    es_admin = rol_str == "Administrador"
    es_vendedor = rol_str == "Vendedor"
    es_mecanico = rol_str == "Mecanico"
    es_operador = es_admin or es_vendedor
    productos_raw = (
        db.query(models.Producto)
        .options(selectinload(models.Producto.imagenes))
        .filter(models.Producto.cantidad_disponible > 0)
        .order_by(models.Producto.id.desc())
        .all()
    )
    anuncios_raw = (
        db.query(models.AnuncioMercado)
        .options(selectinload(models.AnuncioMercado.pujas))
        .order_by(models.AnuncioMercado.id.desc())
        .limit(60)
        .all()
    )
    solicitudes_raw = (
        db.query(models.SolicitudUrgente)
        .options(selectinload(models.SolicitudUrgente.respuestas))
        .order_by(models.SolicitudUrgente.id.desc())
        .limit(40)
        .all()
    )
    foros_raw = (
        db.query(models.DiagnosticoForo)
        .options(selectinload(models.DiagnosticoForo.comentarios))
        .order_by(models.DiagnosticoForo.id.desc())
        .limit(40)
        .all()
    )
    talleres_raw = db.query(models.PerfilTaller).all()

    ids_usuarios: set[int] = {usuario.id} if usuario else set()
    for p in productos_raw:
        ids_usuarios.add(p.dueno_id)
    for a in anuncios_raw:
        ids_usuarios.add(a.usuario_id)
        if a.ganador_id:
            ids_usuarios.add(a.ganador_id)
        for pj in a.pujas:
            ids_usuarios.add(pj.usuario_id)
    for s in solicitudes_raw:
        ids_usuarios.add(s.usuario_id)
        for r in s.respuestas:
            ids_usuarios.add(r.usuario_id)
    for f in foros_raw:
        ids_usuarios.add(f.usuario_id)
        for c in f.comentarios:
            ids_usuarios.add(c.usuario_id)
    for t in talleres_raw:
        ids_usuarios.add(t.usuario_id)

    regs_bitacora = []
    if es_admin:
        usuarios_admin_lista = db.query(models.Usuario).order_by(models.Usuario.id.desc()).all()
        usuarios_map = {u.id: u for u in usuarios_admin_lista}
        regs_bitacora = (
            db.query(models.BitacoraAuditoria)
            .order_by(models.BitacoraAuditoria.id.desc())
            .limit(150)
            .all()
        )
    else:
        usuarios_admin_lista = []
        usuarios_relevantes = (
            db.query(models.Usuario).filter(models.Usuario.id.in_(ids_usuarios)).all()
            if ids_usuarios
            else []
        )
        usuarios_map = {u.id: u for u in usuarios_relevantes}

    bitacora_lista, procedencias_map = [], {}
    if es_admin:
        for b in regs_bitacora:
            u_b = usuarios_map.get(b.usuario_id)
            bitacora_lista.append({
                "id": b.id,
                "usuario": u_b.nombre if u_b else "Sistema",
                "accion": b.accion_realizada,
                "fecha": formatear_cancun(b.fecha_hora),
            })
            if b.accion_realizada.startswith("[PROCEDENCIA #"):
                try:
                    cabecera, resto = b.accion_realizada.split("]", 1)
                    pid = int(cabecera.replace("[PROCEDENCIA #", "").strip())
                    if pid not in procedencias_map:
                        nota_p, url_p = (resto.split("| URL:", 1) + [""])[:2]
                        procedencias_map[pid] = {"nota": nota_p.strip(), "url": url_p.strip()}
                except Exception:
                    pass

    strikes_regs = (
        db.query(models.BitacoraAuditoria.usuario_id, func.count(models.BitacoraAuditoria.id))
        .filter(models.BitacoraAuditoria.accion_realizada == "INCUMPLIMIENTO_SUBASTA")
        .group_by(models.BitacoraAuditoria.usuario_id)
        .all()
    )
    strikes_map = {uid: cnt for uid, cnt in strikes_regs}
    
