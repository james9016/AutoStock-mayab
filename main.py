import base64
import html
import io
import json
import os
import re
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request, status
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy.orm import Session

app = FastAPI(title="AutoStock Mayab")
app.add_middleware(GZipMiddleware, minimum_size=500)

TZ_CANCUN = ZoneInfo("America/Cancun")
WHATSAPP_MOSTRADOR = re.sub(r"\D", "", os.getenv("WHATSAPP_MOSTRADOR", "529980000000"))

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

INTENTOS_LOGIN_FALLIDOS: dict[str, list[float]] = {}
INTENTOS_PIN_FALLIDOS: dict[int, list[float]] = {}

@app.middleware("http")
async def agregar_cabeceras_seguridad(request: Request, call_next):
    if request.method == "POST":
        origin = request.headers.get("origin")
        host = request.headers.get("host")
        if origin and host and not origin.endswith(f"://{host}"):
            return JSONResponse({"detail": "Origen de petición no autorizado"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

@app.get("/static/manifest.json")
def get_manifest():
    ruta = os.path.join(os.path.dirname(__file__), "static", "manifest.json")
    if os.path.exists(ruta):
        return FileResponse(ruta, media_type="application/json")
    return JSONResponse({
        "name": "AutoStock Mayab",
        "short_name": "AutoStock",
        "start_url": "/mostrador",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#0f172a"
    })

@app.get("/static/sw.js")
def get_serviceworker():
    ruta = os.path.join(os.path.dirname(__file__), "static", "sw.js")
    if os.path.exists(ruta):
        return FileResponse(ruta, media_type="application/javascript")
    return HTMLResponse("self.addEventListener('fetch', () => {});", media_type="application/javascript")
                                
@app.on_event("startup")
def on_startup():
    import database
    import models
    import seed
    from sqlalchemy import text

    models.Base.metadata.create_all(bind=database.engine)
    with database.engine.begin() as conn:
        conn.execute(text("ALTER TABLE solicitudes_urgentes ADD COLUMN IF NOT EXISTS url_imagen VARCHAR;"))
        conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS foto_perfil VARCHAR;"))
        conn.execute(text("ALTER TABLE perfiles_taller ADD COLUMN IF NOT EXISTS logo_taller VARCHAR;"))
        conn.execute(text("ALTER TABLE anuncios_mercado ADD COLUMN IF NOT EXISTS mostrar_whatsapp BOOLEAN NOT NULL DEFAULT TRUE;"))
        conn.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS precio_afiliado FLOAT;"))
        conn.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS precio_taller FLOAT;"))
    db = next(database.get_db())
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
        headers={"Cache-Control": "public, max-age=86400"}
    )

def subir_archivo_a_storage(data_url: str, carpeta: str) -> str | None:
    if not data_url:
        return None
    if data_url.startswith("https://"):
        return data_url

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_KEY", "")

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
            "application/pdf": "pdf"
        }
        if mime not in permitidos:
            return None

        raw_bytes = base64.b64decode(b64_data)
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
        lista_items = json.loads(url_imagen_raw) if url_imagen_raw.startswith("[") else [url_imagen_raw]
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
def vista_mostrador(request: Request):
    import database
    import models
    import security

    db = next(database.get_db())
    try:
        usuario = security.obtener_usuario_actual(request, db)
        ahora = ahora_utc()

        rol_str = (usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)) if usuario else "Publico"
        es_admin = (rol_str == "Administrador")
        es_vendedor = (rol_str == "Vendedor")
        es_mecanico = (rol_str == "Mecanico")
        es_operador = (es_admin or es_vendedor)

        todos_usuarios = db.query(models.Usuario).all()
        usuarios_map = {u.id: u for u in todos_usuarios}
        usuarios_admin_lista = todos_usuarios if es_admin else []

        bitacora_lista = []
        procedencias_map = {}
        if es_admin:
            regs_bitacora = db.query(models.BitacoraAuditoria).order_by(models.BitacoraAuditoria.id.desc()).limit(150).all()
            for b in regs_bitacora:
                u_b = usuarios_map.get(b.usuario_id)
                bitacora_lista.append({
                    "id": b.id,
                    "usuario": u_b.nombre if u_b else "Sistema",
                    "accion": b.accion_realizada,
                    "fecha": formatear_cancun(b.fecha_hora)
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

        strikes_regs = db.query(models.BitacoraAuditoria).filter(
            models.BitacoraAuditoria.accion_realizada == "INCUMPLIMIENTO_SUBASTA"
        ).all()
        strikes_map = {}
        for st in strikes_regs:
            strikes_map[st.usuario_id] = strikes_map.get(st.usuario_id, 0) + 1

        productos_raw = db.query(models.Producto).filter(models.Producto.cantidad_disponible > 0).order_by(models.Producto.id.desc()).all()
        productos_sanitizados = []
        for prod in productos_raw:
            precio_publico = float(prod.precio_sugerido)
            costo_dueno = float(prod.precio_real)
            ganancia = max(0.0, precio_publico - costo_dueno)

            tarifa_taller = float(prod.precio_taller) if prod.precio_taller else round(precio_publico - (ganancia * 0.15), 2)
            tarifa_afiliado = float(prod.precio_afiliado) if prod.precio_afiliado else round(costo_dueno + (ganancia * 0.35), 2)

            precio_final = precio_publico
            tiene_descuento_taller = False

            if es_mecanico:
                precio_final = tarifa_taller
                tiene_descuento_taller = True
            elif es_vendedor:
                precio_final = tarifa_afiliado
                tiene_descuento_taller = True

            f_ing = a_utc_aware(prod.fecha_ingreso)
            dias_almacen = max(0, (ahora - f_ing).days) if f_ing else 0
            f_ap = a_utc_aware(prod.apartado_hasta)
            dueno_obj = usuarios_map.get(prod.dueno_id)
            cat_val = prod.categoria.value if hasattr(prod.categoria, "value") else str(prod.categoria)
            proc_info = procedencias_map.get(prod.id, {"nota": "", "url": ""})

            productos_sanitizados.append({
                "id": prod.id,
                "categoria": cat_val,
                "nombre_refaccion": prod.nombre_refaccion,
                "marca": prod.marca,
                "modelo": prod.modelo,
                "ano_grupo": prod.ano_grupo,
                "compatibilidad": prod.compatibilidad or "",
                "condicion": prod.condicion or "Original Usada - Excelente",
                "cantidad_disponible": prod.cantidad_disponible,
                "dias_almacen": dias_almacen,
                "apartado": bool(f_ap and f_ap > ahora),
                "precio_publico_original": precio_publico,
                "precio_sugerido": precio_final,
                "tiene_descuento_taller": tiene_descuento_taller,
                "dueno_id": prod.dueno_id if es_operador else None,
                "dueno_nombre": (dueno_obj.nombre if dueno_obj else "Bodega") if es_operador else "",
                "precio_real": costo_dueno if es_admin else None,
                "precio_afiliado": tarifa_afiliado if es_admin else None,
                "precio_taller": tarifa_taller if es_admin else None,
                "ubicacion_fisica": prod.ubicacion_fisica if es_operador else "Disponible en Bodega Central",
                "imagenes": [img.url_imagen for img in prod.imagenes] if prod.imagenes else [],
                "imagenes_objs": [{"id": img.id, "url": img.url_imagen} for img in prod.imagenes] if es_admin else [],
                "procedencia_nota": proc_info["nota"] if es_admin else "",
                "procedencia_url": proc_info["url"] if es_admin else ""
            })
         
