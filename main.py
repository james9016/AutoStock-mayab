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
from sqlalchemy import func, text
from sqlalchemy.orm import Session, selectinload

import database
import models
import security
import utils
from routers import analitica_caja, taller_suite

app = FastAPI(title="AutoStock Mayab")
app.add_middleware(GZipMiddleware, minimum_size=500)
app.include_router(taller_suite.router)
app.include_router(analitica_caja.router)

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
DUMMY_HASH = "$2b$12$eImiTXuWVxfM37uY4JANjQ.1n5g5.5g5.5g5.5g5.5g5.5g5.5g5."

def _es_origen_valido(request: Request) -> bool:
    host_header = (request.headers.get("host") or "").lower()
    if not host_header:
        return False
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    fuente = origin or referer
    if not fuente:
        return request.headers.get("x-requested-with") == "XMLHttpRequest"
    parsed = urllib.parse.urlparse(fuente)
    netloc = (parsed.netloc or "").lower()
    return netloc == host_header and parsed.scheme in ("http", "https")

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

@app.get("/health")
def health_check():
    return {"status": "ok", "service": "AutoStock Mayab"}


@app.on_event("startup")
def on_startup():
    import seed

    models.Base.metadata.create_all(bind=database.engine)
    with database.engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE usuarios "
                "ADD COLUMN IF NOT EXISTS plan_membresia VARCHAR(30) NOT NULL DEFAULT 'gratuito', "
                "ADD COLUMN IF NOT EXISTS membresia_hasta TIMESTAMPTZ NULL;"
            )
        )
        conn.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS sku VARCHAR(40) NULL;"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_productos_sku ON productos (sku);"))
        conn.execute(text("UPDATE perfiles_taller SET margen_porcentaje = 13.50 WHERE margen_porcentaje != 13.50;"))
        conn.execute(text("ALTER TABLE historial_ventas ADD COLUMN IF NOT EXISTS metodo_pago VARCHAR(30) NOT NULL DEFAULT 'Efectivo';"))
        conn.execute(
            text(
                "ALTER TABLE recepciones_taller "
                "ADD COLUMN IF NOT EXISTS token_qr VARCHAR(24) NULL, "
                "ADD COLUMN IF NOT EXISTS estado VARCHAR(40) NOT NULL DEFAULT 'Recibido', "
                "ADD COLUMN IF NOT EXISTS notas_avance VARCHAR(1500) NULL, "
                "ADD COLUMN IF NOT EXISTS cotizacion_json TEXT NULL, "
                "ADD COLUMN IF NOT EXISTS proximo_servicio_fecha VARCHAR(20) NULL, "
                "ADD COLUMN IF NOT EXISTS proximo_servicio_nota VARCHAR(200) NULL;"
            )
        )
        conn.execute(
            text(
                "UPDATE recepciones_taller SET token_qr = 'ASM-' || UPPER(SUBSTRING(MD5(id::text || folio), 1, 6)) "
                "WHERE token_qr IS NULL OR token_qr = '';"
            )
        )
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_recepciones_token_qr ON recepciones_taller (token_qr);"))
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
    plan_membresia_actual = getattr(usuario, "plan_membresia", "gratuito") if usuario else "gratuito"
    f_mem = a_utc_aware(getattr(usuario, "membresia_hasta", None)) if usuario else None
    es_suite_activa = bool(
        es_admin
        or (usuario and plan_membresia_actual == "vitalicio")
        or (usuario and f_mem and f_mem > ahora)
    )
    membresia_vence_str = (
        "Vitalicio — Un solo pago"
        if plan_membresia_actual == "vitalicio"
        else (formatear_cancun(f_mem, "%d/%m/%Y") if (f_mem and f_mem > ahora) else "")
    )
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
    productos_sanitizados = []
    for prod in productos_raw:
        precio_publico = a_decimal(prod.precio_sugerido)
        costo_dueno = a_decimal(prod.precio_real)
        ganancia = max(Decimal("0.00"), precio_publico - costo_dueno)

        tarifa_taller = (
            a_decimal(prod.precio_taller)
            if prod.precio_taller is not None
            else (precio_publico - (ganancia * Decimal("0.15"))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
        tarifa_afiliado = (
            a_decimal(prod.precio_afiliado)
            if prod.precio_afiliado is not None
            else (costo_dueno + (ganancia * Decimal("0.35"))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )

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
            "sku": prod.sku or "",
            "categoria": cat_val,
            "nombre_refaccion": prod.nombre_refaccion,
            "marca": prod.marca,
            "modelo": prod.modelo,
            "ano_grupo": prod.ano_grupo,
            "compatibilidad": prod.compatibilidad or "",
            "condicion": prod.condicion or "Original Usada - Excelente",
            "cantidad_disponible": (
                prod.cantidad_disponible
                if (es_operador or es_mecanico)
                else (1 if prod.cantidad_disponible > 0 else 0)
            ),
            "dias_almacen": dias_almacen,
            "apartado": bool(f_ap and f_ap > ahora),
            "precio_publico_original": float(precio_publico),
            "precio_sugerido": float(precio_final),
            "tiene_descuento_taller": tiene_descuento_taller,
            "dueno_id": prod.dueno_id if es_operador else None,
            "dueno_nombre": (dueno_obj.nombre if dueno_obj else "Bodega") if es_operador else "",
            "precio_real": float(costo_dueno) if es_operador else None,
            "precio_afiliado": float(tarifa_afiliado) if es_admin else None,
            "precio_taller": float(tarifa_taller) if es_admin else None,
            "ubicacion_fisica": prod.ubicacion_fisica
            if es_operador
            else "Disponible en Bodega Central",
            "imagenes": [img.url_imagen for img in prod.imagenes] if prod.imagenes else [],
            "imagenes_objs": [{"id": img.id, "url": img.url_imagen} for img in prod.imagenes]
            if es_admin
            else [],
            "procedencia_nota": proc_info["nota"] if es_admin else "",
            "procedencia_url": proc_info["url"] if es_admin else "",
        })

    solicitudes_ids = []
    if es_admin:
        regs = (
            db.query(models.BitacoraAuditoria.usuario_id)
            .filter(models.BitacoraAuditoria.accion_realizada == "SOLICITUD_VERIFICACION_ESPECIAL")
            .all()
        )
        solicitudes_ids = [r[0] for r in regs]
    anuncios_mercado = []
    for a in anuncios_raw:
        autor = usuarios_map.get(a.usuario_id)
        ganador = usuarios_map.get(a.ganador_id) if a.ganador_id else None
        cat_texto = a.categoria.value if hasattr(a.categoria, "value") else str(a.categoria)
        rol_autor = (
            (autor.rol.value if hasattr(autor.rol, "value") else str(autor.rol))
            if autor
            else "Publico_General"
        )

        fotos_anuncio = []
        if a.url_imagen:
            if a.url_imagen.startswith("["):
                try:
                    fotos_anuncio = json.loads(a.url_imagen)
                except Exception:
                    fotos_anuncio = [a.url_imagen]
            else:
                fotos_anuncio = [a.url_imagen]

        fin_sub = a_utc_aware(a.subasta_fin)
        subasta_expirada = bool(a.es_subasta and fin_sub and fin_sub <= ahora)

        historial_pujas = []
        if a.es_subasta:
            pujas_ordenadas = sorted(a.pujas, key=lambda x: x.monto, reverse=True)[:5]
            for pj in pujas_ordenadas:
                u_pj = usuarios_map.get(pj.usuario_id)
                historial_pujas.append({
                    "usuario_id": pj.usuario_id,
                    "nombre": u_pj.nombre if u_pj else "Postor",
                    "monto": float(a_decimal(pj.monto)),
                    "strikes": strikes_map.get(pj.usuario_id, 0),
                    "hora": formatear_cancun(pj.fecha_puja, "%d/%m %H:%M"),
                })

        puede_ver_tel_ganador = bool(
            ganador and usuario and (usuario.id == a.usuario_id or es_admin)
        )
        puede_ver_tel_autor = bool(autor and usuario and a.mostrar_whatsapp)

        anuncios_mercado.append({
            "id": a.id,
            "titulo": a.titulo,
            "categoria": cat_texto,
            "precio": float(a_decimal(a.precio)),
            "imagenes": fotos_anuncio,
            "descripcion": a.descripcion,
            "zona_cancun": a.zona_cancun,
            "vendido": bool(a.vendido),
            "es_subasta": bool(a.es_subasta),
            "subasta_fin": fin_sub.isoformat() if fin_sub else None,
            "subasta_expirada": subasta_expirada,
            "puja_actual": float(a_decimal(a.puja_actual or a.precio)),
            "ganador_id": a.ganador_id,
            "ganador_nombre": ganador.nombre if ganador else None,
            "ganador_telefono": ganador.telefono_celular if puede_ver_tel_ganador else "",
            "historial_pujas": historial_pujas,
            "usuario_id": a.usuario_id,
            "mostrar_whatsapp": bool(a.mostrar_whatsapp),
            "autor_nombre": autor.nombre if autor else "Usuario Cancún",
            "autor_telefono": autor.telefono_celular if puede_ver_tel_autor else "",
            "autor_rol": rol_autor,
            "fecha": formatear_cancun(a.fecha_publicacion, "%d/%m/%Y"),
        })
    liquidaciones_pendientes = {}
    ventas_detalle = []
    ventas_pendientes = []
    mis_ventas_socio = []
    resumen_caja_hoy = {"efectivo": 0.0, "transferencia": 0.0, "total": 0.0}
    total_caja_hoy_dec = Decimal("0.00")
    hoy_cancun_str = ahora.astimezone(TZ_CANCUN).strftime("%d/%m/%Y")

    if es_operador:
        ultimas_ventas = (
            db.query(models.HistorialVenta)
            .options(selectinload(models.HistorialVenta.producto))
            .order_by(models.HistorialVenta.id.desc())
            .limit(80)
            .all()
        )
        ids_extra_ventas = set()
        for v in ultimas_ventas:
            ids_extra_ventas.add(v.vendedor_id)
            if v.producto:
                ids_extra_ventas.add(v.producto.dueno_id)
        faltantes = ids_extra_ventas - set(usuarios_map.keys())
        if faltantes:
            for u_ext in db.query(models.Usuario).filter(models.Usuario.id.in_(faltantes)).all():
                usuarios_map[u_ext.id] = u_ext

        if es_admin:
            inicio_dia_cancun = datetime.now(TZ_CANCUN).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            inicio_dia_utc = inicio_dia_cancun.astimezone(timezone.utc)
            fin_dia_utc = inicio_dia_utc + timedelta(days=1)

            suma_hoy = (
                db.query(func.coalesce(func.sum(models.HistorialVenta.precio_venta_publico), 0))
                .filter(
                    models.HistorialVenta.estado_venta == models.EstadoVentaEnum.Completada,
                    models.HistorialVenta.fecha_venta >= inicio_dia_utc,
                    models.HistorialVenta.fecha_venta < fin_dia_utc,
                )
                .scalar()
            )
            total_caja_hoy_dec = a_decimal(suma_hoy)

            pendientes_raw = (
                db.query(models.HistorialVenta)
                .options(selectinload(models.HistorialVenta.producto))
                .filter(
                    models.HistorialVenta.liquidado_al_dueno == False,
                    models.HistorialVenta.estado_venta == models.EstadoVentaEnum.Completada,
                )
                .all()
            )
            for v in pendientes_raw:
                prod = v.producto
                dueno = usuarios_map.get(prod.dueno_id) if prod else None
                if prod and dueno:
                    if dueno.id not in liquidaciones_pendientes:
                        liquidaciones_pendientes[dueno.id] = {
                            "dueno": dueno.nombre,
                            "saldo_dec": Decimal("0.00"),
                            "items": [],
                        }
                    liquidaciones_pendientes[dueno.id]["saldo_dec"] += a_decimal(
                        v.saldo_por_cobrar
                    )
                    liquidaciones_pendientes[dueno.id]["items"].append(v.id)
            for d_id, data_liq in liquidaciones_pendientes.items():
                data_liq["saldo"] = float(data_liq.pop("saldo_dec"))

        for v in ultimas_ventas:
            prod = v.producto
            vendedor = usuarios_map.get(v.vendedor_id)
            dueno = usuarios_map.get(prod.dueno_id) if prod else None
            estado_val = (
                v.estado_venta.value if hasattr(v.estado_venta, "value") else str(v.estado_venta)
            )
            fecha_str = formatear_cancun(v.fecha_venta)

            item_venta = {
                "id": v.id,
                "producto_id": v.producto_id,
                "pieza": prod.nombre_refaccion if prod else f"Pieza #{v.producto_id}",
                "vehiculo": f"{prod.marca} {prod.modelo}" if prod else "",
                "ubicacion": prod.ubicacion_fisica if prod else "",
                "vendedor": vendedor.nombre if vendedor else "Sistema",
                "vendedor_tel": vendedor.telefono_celular if es_admin and vendedor else "",
                "vendedor_id": v.vendedor_id,
                "dueno": dueno.nombre if dueno else "Bodega",
                "dueno_id": prod.dueno_id if prod else None,
                "precio_venta": float(a_decimal(v.precio_venta_publico)),
                "costo_dueno": float(a_decimal(v.precio_costo_dueno)),
                "saldo_por_cobrar": float(a_decimal(v.saldo_por_cobrar)),
                "estado": estado_val,
                "fecha": fecha_str,
                "liquidado": bool(v.liquidado_al_dueno),
            }
            if es_admin:
                ventas_detalle.append(item_venta)
                if estado_val == "Pendiente":
                    ventas_pendientes.append(item_venta)
            if usuario and ((prod and prod.dueno_id == usuario.id) or v.vendedor_id == usuario.id):
                mis_ventas_socio.append(item_venta)

        resumen_caja_hoy["total"] = float(total_caja_hoy_dec)
    mi_garaje = (
        db.query(models.GarajeUsuario).filter(models.GarajeUsuario.usuario_id == usuario.id).all()
        if usuario
        else []
    )
    mi_taller = (
        db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == usuario.id).first()
        if usuario
        else None
    )
    recepciones_taller = []
    if usuario and (es_suite_activa or es_mecanico or es_admin):
        recs_raw = (
            db.query(models.RecepcionTaller)
            .filter(models.RecepcionTaller.usuario_id == usuario.id)
            .order_by(models.RecepcionTaller.id.desc())
            .limit(50)
            .all()
        )
        for rec in recs_raw:
            try:
                fotos_rec = json.loads(rec.fotos_urls) if rec.fotos_urls else []
            except Exception:
                fotos_rec = []
            recepciones_taller.append({
                "id": rec.id,
                "folio": rec.folio,
                "token_qr": rec.token_qr or "",
                "estado": rec.estado or "Recibido",
                "notas_avance": rec.notas_avance or "",
                "cliente_nombre": rec.cliente_nombre,
                "cliente_telefono": rec.cliente_telefono or "",
                "vehiculo": rec.vehiculo,
                "placas": rec.placas or "",
                "kilometraje": rec.kilometraje or "",
                "nivel_gasolina": rec.nivel_gasolina or "1/2",
                "motivo_ingreso": rec.motivo_ingreso,
                "inventario_unidad": rec.inventario_unidad or "",
                "danos_carroceria": rec.danos_carroceria or "",
                "observaciones": rec.observaciones or "",
                "fotos": fotos_rec,
                "firma_cliente": rec.firma_cliente or "",
                "fecha": formatear_cancun(rec.fecha_recepcion),
            })

    talleres_directorio = []
    for t in talleres_raw:
        u_taller = usuarios_map.get(t.usuario_id)
        if u_taller:
            talleres_directorio.append({
                "id": t.id,
                "nombre_taller": t.nombre_taller,
                "colonia_region": t.colonia_region,
                "especialidad": t.especialidad,
                "telefono": u_taller.telefono_celular if usuario else "",
                "encargado": u_taller.nombre,
            })

    solicitudes_urgentes = []
    for s in solicitudes_raw:
        u_sol = usuarios_map.get(s.usuario_id)
        resps = [
            {
                "id": r.id,
                "autor": usuarios_map[r.usuario_id].nombre
                if r.usuario_id in usuarios_map
                else "Usuario",
                "telefono": (
                    usuarios_map[r.usuario_id].telefono_celular
                    if (r.usuario_id in usuarios_map and usuario)
                    else ""
                ),
                "mensaje": r.mensaje,
                "precio_ofrecido": float(a_decimal(r.precio_ofrecido))
                if r.precio_ofrecido is not None
                else None,
            }
            for r in s.respuestas
        ]
        solicitudes_urgentes.append({
            "id": s.id,
            "usuario_id": s.usuario_id,
            "autor": u_sol.nombre if u_sol else "Usuario",
            "titulo": s.titulo,
            "vehiculo": s.vehiculo,
            "detalles": s.detalles,
            "zona_cancun": s.zona_cancun,
            "url_imagen": s.url_imagen,
            "resuelto": bool(s.resuelto),
            "respuestas": resps,
        })

    diagnosticos_foro = []
    for f in foros_raw:
        u_foro = usuarios_map.get(f.usuario_id)
        coms = []
        for c in f.comentarios:
            u_com = usuarios_map.get(c.usuario_id)
            rol_com = (
                (u_com.rol.value if hasattr(u_com.rol, "value") else str(u_com.rol))
                if u_com
                else ""
            )
            coms.append({
                "id": c.id,
                "autor": u_com.nombre if u_com else "Usuario",
                "es_mecanico": rol_com in ["Mecanico", "Administrador"],
                "comentario": c.comentario,
            })
        diagnosticos_foro.append({
            "id": f.id,
            "usuario_id": f.usuario_id,
            "autor": u_foro.nombre if u_foro else "Usuario",
            "vehiculo": f.vehiculo,
            "sintoma": f.sintoma,
            "descripcion": f.descripcion,
            "solucionado": bool(f.solucionado),
            "comentarios": coms,
        })

    og_meta = {
        "title": "AutoStock Mayab - Cancún",
        "description": "Catálogo de refacciones verificadas y mercado automotriz en Cancún, Q. Roo.",
        "image": f"{str(request.base_url).rstrip('/')}/static/logo.png",
        "url": f"{str(request.base_url).rstrip('/')}{request.url.path}",
    }
    pieza_param = request.query_params.get("pieza", "").strip()
    if pieza_param.isdigit():
        p_og = next(
            (item for item in productos_sanitizados if item["id"] == int(pieza_param)), None
        )
        if p_og:
            auto_txt = (
                "Universal / Multimarca"
                if p_og["marca"].lower() == "universal"
                else f"{p_og['marca']} {p_og['modelo']} ({p_og['ano_grupo']})"
            )
            og_meta["title"] = (
                f"#{p_og['id']} {p_og['nombre_refaccion']} - ${p_og['precio_publico_original']:,.0f} MXN"
            )
            og_meta["description"] = (
                f"{auto_txt} • {p_og['condicion']} • AutoStock Mayab Cancún"
            )
            if p_og["imagenes"] and p_og["imagenes"][0].startswith("http"):
                og_meta["image"] = p_og["imagenes"][0]

    return templates.TemplateResponse(
        "mostrador.html",
        {
            "request": request,
            "usuario": usuario,
            "productos": productos_sanitizados,
            "usuarios": usuarios_admin_lista,
            "solicitudes_ids": solicitudes_ids,
            "anuncios_mercado": anuncios_mercado,
            "anuncios_json": json.dumps(anuncios_mercado, ensure_ascii=False),
            "liquidaciones": liquidaciones_pendientes,
            "ventas_detalle": ventas_detalle,
            "ventas_pendientes": ventas_pendientes,
            "mis_ventas_socio": mis_ventas_socio,
            "resumen_caja_hoy": resumen_caja_hoy,
            "bitacora": bitacora_lista,
            "mi_garaje": mi_garaje,
            "mi_taller": mi_taller,
            "talleres_directorio": talleres_directorio,
            "solicitudes_urgentes": solicitudes_urgentes,
            "diagnosticos_foro": diagnosticos_foro,
            "whatsapp_mostrador": WHATSAPP_MOSTRADOR,
            "mis_strikes": strikes_map.get(usuario.id, 0) if usuario else 0,
            "og_meta": og_meta,
            "es_suite_activa": es_suite_activa,
            "plan_membresia_actual": plan_membresia_actual,
            "membresia_vence_str": membresia_vence_str,
            "recepciones_taller": recepciones_taller,
            "diagramas_tecnicos": [
                {
                    "id": d.id,
                    "marca": d.marca,
                    "modelo": d.modelo,
                    "ano_rango": d.ano_rango,
                    "motor": d.motor or "",
                    "sistema": d.sistema,
                    "titulo": d.titulo,
                    "url_recurso": d.url_recurso,
                }
                for d in db.query(models.DiagramaTecnico)
                .order_by(models.DiagramaTecnico.id.desc())
                .limit(100)
                .all()
            ],
            "tiene_licencia_suite": es_suite_activa,
            "csrf_token": security.generar_token_csrf(str(usuario.id) if usuario else "anon"),
        },
    )
    
@app.post("/auth/login")
def login(
    request: Request,
    usuario: str = Form(...),
    contrasena: str = Form(...),
    db: Session = Depends(database.get_db),
):
    ahora_ts = datetime.now(timezone.utc).timestamp()
    _limpiar_rate_limit_si_crece(INTENTOS_LOGIN_FALLIDOS, 300, ahora_ts)
    ip_directa = request.client.host if request.client else "anon"
    xff = request.headers.get("x-forwarded-for")
    ip_cliente = (
        xff.split(",")[-1].strip()
        if (xff and ip_directa in ("127.0.0.1", "::1"))
        else ip_directa
    )
    clave_intento = f"{ip_cliente}:{usuario.strip().lower()[:60]}"
    recientes = [t for t in INTENTOS_LOGIN_FALLIDOS.get(clave_intento, []) if ahora_ts - t < 300]
    INTENTOS_LOGIN_FALLIDOS[clave_intento] = recientes
    if len(recientes) >= 5:
        return RedirectResponse(
            url="/mostrador?error=Demasiados+intentos.+Espera+5+minutos+e+intenta+de+nuevo",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    identificador = usuario.strip().lstrip("@").lower()
    user = (
        db.query(models.Usuario)
        .filter(
            (func.lower(models.Usuario.usuario) == identificador)
            | (models.Usuario.telefono_celular == usuario.strip())
        )
        .first()
    )
    hash_a_verificar = user.contrasena_hash if user else DUMMY_HASH
    password_ok = security.verificar_password(contrasena.strip(), hash_a_verificar)
    if not user or not password_ok:
        INTENTOS_LOGIN_FALLIDOS.setdefault(clave_intento, []).append(ahora_ts)
        return RedirectResponse(
            url="/mostrador?error=Usuario+o+clave+incorrectos",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    INTENTOS_LOGIN_FALLIDOS.pop(clave_intento, None)
    token = security.crear_token_acceso(data={"sub": user.usuario}, usuario=user)
    response = RedirectResponse(
        url="/mostrador?msg=Bienvenido+de+nuevo", status_code=status.HTTP_303_SEE_OTHER
    )
    response.set_cookie(
        key="access_token",
        value=f"Bearer {token}",
        httponly=True,
        secure=security.es_entorno_seguro(request),
        samesite="lax",
        max_age=security.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    return response

@app.post("/auth/registro")
def registrar_usuario_publico(
    request: Request,
    nombre: str = Form(...),
    usuario: str = Form(...),
    telefono_celular: str = Form(...),
    contrasena: str = Form(...),
    solicitar_especial: str = Form(None),
    db: Session = Depends(database.get_db),
):
    user_norm = re.sub(r"[^a-z0-9._-]", "", usuario.strip().lower())[:60]
    tel_limpio = re.sub(r"[^\d+]", "", telefono_celular.strip())[:25]
    if len(user_norm) < 3:
        return RedirectResponse(
            url="/mostrador?error=El+usuario+debe+tener+al+menos+3+caracteres",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if len(contrasena) < 8:
        return RedirectResponse(
            url="/mostrador?error=La+contraseña+debe+tener+mínimo+8+caracteres",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if len(re.sub(r"\D", "", tel_limpio)) < 10:
        return RedirectResponse(
            url="/mostrador?error=Ingresa+un+número+celular+válido+a+10+dígitos",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if db.query(models.Usuario).filter(models.Usuario.usuario == user_norm).first():
        return RedirectResponse(
            url="/mostrador?error=Ese+nombre+de+usuario+ya+está+en+uso",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    nuevo_usuario = models.Usuario(
        nombre=nombre.strip()[:120],
        usuario=user_norm,
        contrasena_hash=security.obtener_password_hash(contrasena),
        rol=models.RolEnum.Publico_General,
        telefono_celular=tel_limpio,
    )
    db.add(nuevo_usuario)
    db.commit()
    db.refresh(nuevo_usuario)
    if solicitar_especial == "si":
        db.add(
            models.BitacoraAuditoria(
                usuario_id=nuevo_usuario.id, accion_realizada="SOLICITUD_VERIFICACION_ESPECIAL"
            )
        )
        db.commit()
    token = security.crear_token_acceso(data={"sub": nuevo_usuario.usuario}, usuario=nuevo_usuario)
    response = RedirectResponse(
        url="/mostrador?msg=Cuenta+creada+exitosamente", status_code=status.HTTP_303_SEE_OTHER
    )
    response.set_cookie(
        key="access_token",
        value=f"Bearer {token}",
        httponly=True,
        secure=security.es_entorno_seguro(request),
        samesite="lax",
        max_age=security.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    return response


@app.get("/auth/logout")
def logout():
    response = RedirectResponse(url="/mostrador", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie("access_token")
    return response
@app.post("/usuarios/aprobar/{user_id}")
def aprobar_usuario(
    user_id: int,
    nuevo_rol: str = Form(...),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    user_target = db.query(models.Usuario).filter(models.Usuario.id == user_id).first()
    if not user_target:
        return RedirectResponse(
            url="/mostrador?tab=afiliados&error=Usuario+no+encontrado",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if nuevo_rol in ["Vendedor", "Mecanico", "Administrador", "Publico_General"]:
        user_target.rol = getattr(models.RolEnum, nuevo_rol)
    db.query(models.BitacoraAuditoria).filter(
        models.BitacoraAuditoria.usuario_id == user_target.id,
        models.BitacoraAuditoria.accion_realizada == "SOLICITUD_VERIFICACION_ESPECIAL",
    ).delete()
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[ROL] Asignación de rol {nuevo_rol} a @{user_target.usuario}",
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=afiliados&msg=Rol+actualizado", status_code=status.HTTP_303_SEE_OTHER
    )

@app.post("/usuarios/activar-plan/{user_id}")
def activar_plan_suite_admin(
    user_id: int,
    tipo_plan: str = Form(...),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    user_target = db.query(models.Usuario).filter(models.Usuario.id == user_id).first()
    if not user_target:
        return RedirectResponse(
            url="/mostrador?tab=afiliados&error=Usuario+no+encontrado",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    ahora = ahora_utc()
    f_actual = a_utc_aware(getattr(user_target, "membresia_hasta", None))
    base_tiempo = f_actual if (f_actual and f_actual > ahora) else ahora

    planes_dias = {
        "mensual": (30, "Mensual (30 días)"),
        "trimestral": (90, "Trimestral (90 días)"),
        "semestral": (180, "Semestral (180 días)"),
        "anual": (365, "Anual (365 días)"),
    }

    if tipo_plan == "revocar":
        user_target.plan_membresia = "gratuito"
        user_target.membresia_hasta = None
        detalle_log = f"[LICENCIA] Suite Taller pausada a @{user_target.usuario}"
    elif tipo_plan == "vitalicio":
        user_target.plan_membresia = "vitalicio"
        user_target.membresia_hasta = None
        if user_target.rol == models.RolEnum.Publico_General:
            user_target.rol = models.RolEnum.Mecanico
        detalle_log = f"[LICENCIA] Suite Taller Vitalicio (Un solo pago) activada a @{user_target.usuario}"
    elif tipo_plan in planes_dias:
        dias, etiqueta = planes_dias[tipo_plan]
        nueva_fecha = base_tiempo + timedelta(days=dias)
        user_target.plan_membresia = tipo_plan
        user_target.membresia_hasta = nueva_fecha
        if user_target.rol == models.RolEnum.Publico_General:
            user_target.rol = models.RolEnum.Mecanico
        vence_txt = formatear_cancun(nueva_fecha, "%d/%m/%Y")
        detalle_log = f"[LICENCIA] Suite Taller {etiqueta} activada a @{user_target.usuario} (Vence: {vence_txt})"
    else:
        return RedirectResponse(
            url="/mostrador?tab=afiliados&error=Plan+no+válido",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=detalle_log[:500]))
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=afiliados&msg=Licencia+Suite+Taller+actualizada",
        status_code=status.HTTP_303_SEE_OTHER,
    )

@app.post("/usuarios/reset-password/{user_id}")
def resetear_password_admin(
    user_id: int,
    nueva_clave: str = Form(...),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    if len(nueva_clave.strip()) < 8:
        return RedirectResponse(
            url="/mostrador?tab=afiliados&error=La+clave+temporal+debe+tener+mínimo+8+caracteres",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    user_target = db.query(models.Usuario).filter(models.Usuario.id == user_id).first()
    if user_target:
        user_target.contrasena_hash = security.obtener_password_hash(nueva_clave.strip())
        db.add(
            models.BitacoraAuditoria(
                usuario_id=admin.id,
                accion_realizada=f"[SEGURIDAD] Reseteo de contraseña a @{user_target.usuario}",
            )
        )
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=afiliados&msg=Contraseña+temporal+asignada",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/auth/cambiar-clave")
def cambiar_clave_propia(
    request: Request,
    clave_actual: str = Form(...),
    nueva_clave: str = Form(...),
    confirmar_clave: str = Form(...),
    db: Session = Depends(database.get_db),
    usuario: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not usuario:
        return RedirectResponse(
            url="/mostrador?error=Inicia+sesion+primero", status_code=status.HTTP_303_SEE_OTHER
        )
    if not security.verificar_password(clave_actual, usuario.contrasena_hash):
        return RedirectResponse(
            url="/mostrador?error=La+clave+actual+es+incorrecta",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    nueva_limpia = nueva_clave.strip()
    if len(nueva_limpia) < 8:
        return RedirectResponse(
            url="/mostrador?error=La+nueva+clave+debe+tener+al+menos+8+caracteres",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if nueva_limpia != confirmar_clave.strip():
        return RedirectResponse(
            url="/mostrador?error=Las+nuevas+claves+no+coinciden",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    usuario.contrasena_hash = security.obtener_password_hash(nueva_limpia)
    db.add(
        models.BitacoraAuditoria(
            usuario_id=usuario.id,
            accion_realizada=f"[SEGURIDAD] @{usuario.usuario} actualizó su propia contraseña",
        )
    )
    db.commit()
    nuevo_token = security.crear_token_acceso(data={"sub": usuario.usuario}, usuario=usuario)
    resp = RedirectResponse(
        url="/mostrador?msg=Clave+actualizada+correctamente", status_code=status.HTTP_303_SEE_OTHER
    )
    resp.set_cookie(
        key="access_token",
        value=f"Bearer {nuevo_token}",
        httponly=True,
        secure=security.es_entorno_seguro(request),
        samesite="lax",
        max_age=security.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    return resp


@app.post("/usuarios/quitar-strikes/{user_id}")
def quitar_strikes_admin(
    user_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    db.query(models.BitacoraAuditoria).filter(
        models.BitacoraAuditoria.usuario_id == user_id,
        models.BitacoraAuditoria.accion_realizada == "INCUMPLIMIENTO_SUBASTA",
    ).delete()
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[SUBASTA] Strikes limpiados al usuario #{user_id}",
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=afiliados&msg=Strikes+restablecidos",
        status_code=status.HTTP_303_SEE_OTHER,
        )
@app.post("/productos/crear")
def registrar_producto(
    sku: str = Form(""),
    categoria: str = Form(...),
    nombre_refaccion: str = Form(...),
    marca: str = Form(...),
    modelo: str = Form(...),
    ano_grupo: str = Form(...),
    compatibilidad: str = Form(None),
    condicion: str = Form("Original Usada • Pieza Probada"),
    cantidad_disponible: int = Form(1),
    ubicacion_fisica: str = Form(...),
    dueno_id: int = Form(...),
    precio_real: float = Form(...),
    precio_afiliado: str = Form(""),
    precio_taller: str = Form(""),
    precio_sugerido: float = Form(...),
    url_imagen: str = Form(None),
    procedencia_nota: str = Form(""),
    procedencia_archivo: str = Form(""),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    costo_dec = a_decimal(precio_real)
    pub_dec = a_decimal(precio_sugerido)
    if costo_dec < Decimal("0.00") or pub_dec <= Decimal("0.00") or cantidad_disponible < 1:
        return RedirectResponse(
            url="/mostrador?error=Verifica+precios+y+cantidad+válidos",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    dueno = db.query(models.Usuario).filter(models.Usuario.id == dueno_id).first()
    if not dueno:
        return RedirectResponse(
            url="/mostrador?error=El+afiliado+dueño+no+existe",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    val_afil = a_decimal(precio_afiliado) if precio_afiliado.strip() else None
    val_tall = a_decimal(precio_taller) if precio_taller.strip() else None

    nuevo_prod = models.Producto(
        sku=sku.strip().upper()[:40] or None,
        categoria=categoria,
        nombre_refaccion=nombre_refaccion.strip()[:180],
        marca=marca.strip()[:80],
        modelo=modelo.strip()[:80],
        ano_grupo=ano_grupo.strip()[:40],
        compatibilidad=compatibilidad.strip()[:300] if compatibilidad else None,
        condicion=(condicion.strip() or "Original Usada")[:180],
        cantidad_disponible=cantidad_disponible,
        ubicacion_fisica=ubicacion_fisica.strip()[:150],
        dueno_id=dueno_id,
        precio_real=costo_dec,
        precio_afiliado=val_afil,
        precio_taller=val_tall,
        precio_sugerido=pub_dec,
    )
    db.add(nuevo_prod)
    db.commit()
    db.refresh(nuevo_prod)

    for u_img in subir_fotos_a_storage(url_imagen, "piezas", 6):
        db.add(models.ImagenesPieza(producto_id=nuevo_prod.id, url_imagen=u_img))
    url_doc = subir_archivo_a_storage(procedencia_archivo, "procedencia") if procedencia_archivo else ""
    if procedencia_nota.strip() or url_doc:
        db.add(
            models.BitacoraAuditoria(
                usuario_id=admin.id,
                accion_realizada=f"[PROCEDENCIA #{nuevo_prod.id}] {procedencia_nota.strip()} | URL:{url_doc or ''}"[:500],
            )
        )
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[ALTA] Pieza #{nuevo_prod.id} ({nuevo_prod.nombre_refaccion}) | Ubicación: {nuevo_prod.ubicacion_fisica} | Dueño: {dueno.nombre} | Costo: ${costo_dec:,.2f} / Público: ${pub_dec:,.2f}"[:500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Refacción+registrada+en+bodega", status_code=status.HTTP_303_SEE_OTHER
    )
@app.post("/productos/editar/{prod_id}")
def editar_producto(
    prod_id: int,
    sku: str = Form(""),
    categoria: str = Form(...),
    nombre_refaccion: str = Form(...),
    marca: str = Form(...),
    modelo: str = Form(...),
    ano_grupo: str = Form(...),
    compatibilidad: str = Form(""),
    ubicacion_fisica: str = Form(...),
    condicion: str = Form("Original Usada"),
    cantidad_disponible: int = Form(1),
    dueno_id: int = Form(...),
    precio_real: float = Form(...),
    precio_afiliado: str = Form(""),
    precio_taller: str = Form(""),
    precio_sugerido: float = Form(...),
    fotos_eliminar: str = Form(""),
    nuevas_fotos: str = Form(""),
    procedencia_nota: str = Form(""),
    procedencia_archivo: str = Form(""),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    prod = db.query(models.Producto).filter(models.Producto.id == prod_id).with_for_update().first()
    if not prod:
        return RedirectResponse(
            url="/mostrador?error=Pieza+no+encontrada", status_code=status.HTTP_303_SEE_OTHER
        )

    costo_dec = max(Decimal("0.00"), a_decimal(precio_real))
    pub_dec = max(Decimal("1.00"), a_decimal(precio_sugerido))
    cambios = []
    if prod.ubicacion_fisica != ubicacion_fisica.strip():
        cambios.append(f"Ubicación ({prod.ubicacion_fisica} -> {ubicacion_fisica.strip()})")
    if a_decimal(prod.precio_sugerido) != pub_dec:
        cambios.append(f"Precio (${a_decimal(prod.precio_sugerido):,.2f} -> ${pub_dec:,.2f})")
    if a_decimal(prod.precio_real) != costo_dec:
        cambios.append(f"Costo (${a_decimal(prod.precio_real):,.2f} -> ${costo_dec:,.2f})")

    prod.sku = sku.strip().upper()[:40] or None
    prod.categoria = categoria
    prod.nombre_refaccion = nombre_refaccion.strip()[:180]
    prod.marca = marca.strip()[:80]
    prod.modelo = modelo.strip()[:80]
    prod.ano_grupo = ano_grupo.strip()[:40]
    prod.compatibilidad = compatibilidad.strip()[:300] or None
    prod.ubicacion_fisica = ubicacion_fisica.strip()[:150]
    prod.condicion = condicion.strip()[:180]
    dueno_nuevo = db.query(models.Usuario).filter(models.Usuario.id == dueno_id).first()
    if not dueno_nuevo:
        return RedirectResponse(
            url="/mostrador?error=El+afiliado+dueño+seleccionado+no+existe",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    prod.cantidad_disponible = max(0, cantidad_disponible)
    prod.dueno_id = dueno_id
    prod.precio_real = costo_dec
    prod.precio_sugerido = pub_dec
    prod.precio_afiliado = a_decimal(precio_afiliado) if precio_afiliado.strip() else None
    prod.precio_taller = a_decimal(precio_taller) if precio_taller.strip() else None

    if fotos_eliminar:
        ids_borrar = [int(x) for x in fotos_eliminar.split(",") if x.strip().isdigit()]
        if ids_borrar:
            db.query(models.ImagenesPieza).filter(
                models.ImagenesPieza.producto_id == prod.id,
                models.ImagenesPieza.id.in_(ids_borrar),
            ).delete(synchronize_session=False)
            cambios.append(f"{len(ids_borrar)} foto(s) eliminada(s)")
    if nuevas_fotos:
        for u_img in subir_fotos_a_storage(nuevas_fotos, "piezas", 6):
            db.add(models.ImagenesPieza(producto_id=prod.id, url_imagen=u_img))
        cambios.append("Fotos nuevas agregadas")
    url_doc = subir_archivo_a_storage(procedencia_archivo, "procedencia") if procedencia_archivo else ""
    if procedencia_nota.strip() or url_doc:
        db.add(
            models.BitacoraAuditoria(
                usuario_id=admin.id,
                accion_realizada=f"[PROCEDENCIA #{prod.id}] {procedencia_nota.strip()} | URL:{url_doc or ''}"[:500],
            )
        )
        cambios.append("Procedencia actualizada")
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[EDICIÓN] Pieza #{prod.id} ({prod.nombre_refaccion}): {', '.join(cambios) if cambios else 'Actualización general'}"[:500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Refacción+actualizada+correctamente",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/productos/eliminar/{prod_id}")
def eliminar_producto_admin(
    prod_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    prod = db.query(models.Producto).filter(models.Producto.id == prod_id).with_for_update().first()
    if prod:
        nombre_p = prod.nombre_refaccion
        if db.query(models.HistorialVenta).filter(models.HistorialVenta.producto_id == prod.id).first():
            prod.cantidad_disponible = 0
        else:
            db.delete(prod)
        db.add(
            models.BitacoraAuditoria(
                usuario_id=admin.id,
                accion_realizada=f"[BAJA] Pieza #{prod_id} ({nombre_p}) dada de baja"[:500],
            )
        )
        db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Refacción+dada+de+baja", status_code=status.HTTP_303_SEE_OTHER
    )
@app.post("/productos/apartar/{prod_id}")
def apartar_producto(
    prod_id: int,
    db: Session = Depends(database.get_db),
    operador: models.Usuario = Depends(security.PermisoRol(["Administrador", "Vendedor"])),
):
    prod = db.query(models.Producto).filter(models.Producto.id == prod_id).with_for_update().first()
    if prod:
        ahora = ahora_utc()
        f_ap = a_utc_aware(prod.apartado_hasta)
        rol_op = operador.rol.value if hasattr(operador.rol, "value") else str(operador.rol)
        if f_ap and f_ap > ahora:
            if prod.apartado_por_id and prod.apartado_por_id != operador.id and rol_op != "Administrador":
                return RedirectResponse(
                    url="/mostrador?error=Pieza+apartada+por+otro+operador",
                    status_code=status.HTTP_303_SEE_OTHER,
                )
            prod.apartado_hasta = None
            prod.apartado_por_id = None
            msg = "Apartado+liberado"
            accion_txt = f"[LIBERADO] Pieza #{prod.id} ({prod.nombre_refaccion}) disponible"
        else:
            prod.apartado_hasta = ahora + timedelta(hours=2)
            prod.apartado_por_id = operador.id
            msg = "Pieza+apartada+por+2+horas"
            accion_txt = f"[APARTADO] Pieza #{prod.id} ({prod.nombre_refaccion}) apartada 2h"
        db.add(models.BitacoraAuditoria(usuario_id=operador.id, accion_realizada=accion_txt[:500]))
        db.commit()
        return RedirectResponse(url=f"/mostrador?msg={msg}", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url="/mostrador", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/productos/vender/{prod_id}")
def procesar_venta_producto(
    prod_id: int,
    background_tasks: BackgroundTasks,
    metodo_pago: str = Form("Efectivo"),
    tipo_cliente: str = Form("Publico"),
    db: Session = Depends(database.get_db),
    vendedor: models.Usuario = Depends(security.PermisoRol(["Administrador", "Vendedor"])),
):
    prod = db.query(models.Producto).filter(models.Producto.id == prod_id).with_for_update().first()
    if not prod or prod.cantidad_disponible <= 0:
        return RedirectResponse(
            url="/mostrador?error=Pieza+agotada+o+no+disponible",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    rol_v = vendedor.rol.value if hasattr(vendedor.rol, "value") else str(vendedor.rol)
    es_admin_v = rol_v == "Administrador"
    ahora = ahora_utc()
    f_ap = a_utc_aware(prod.apartado_hasta)
    if (
        prod.cantidad_disponible == 1
        and f_ap
        and f_ap > ahora
        and prod.apartado_por_id
        and prod.apartado_por_id != vendedor.id
        and not es_admin_v
    ):
        return RedirectResponse(
            url="/mostrador?error=Pieza+apartada+actualmente+por+otro+operador",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    precio_pub = a_decimal(prod.precio_sugerido)
    costo_dueno = a_decimal(prod.precio_real)
    ganancia = max(Decimal("0.00"), precio_pub - costo_dueno)

    if tipo_cliente == "Taller":
        precio_final = (
            a_decimal(prod.precio_taller)
            if prod.precio_taller is not None
            else (precio_pub - (ganancia * Decimal("0.15"))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
    elif not es_admin_v:
        precio_final = (
            a_decimal(prod.precio_afiliado)
            if prod.precio_afiliado is not None
            else (costo_dueno + (ganancia * Decimal("0.35"))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
    else:
        precio_final = precio_pub

    prod.cantidad_disponible -= 1
    prod.apartado_hasta = None
    prod.apartado_por_id = None
    estado_inicial = (
        models.EstadoVentaEnum.Completada if es_admin_v else models.EstadoVentaEnum.Pendiente
    )

    nueva_venta = models.HistorialVenta(
        producto_id=prod.id,
        vendedor_id=vendedor.id,
        estado_venta=estado_inicial,
        precio_costo_dueno=costo_dueno,
        precio_venta_publico=precio_final,
        ganancia_comision=max(Decimal("0.00"), precio_final - costo_dueno),
        liquidado_al_dueno=False,
        saldo_por_cobrar=costo_dueno,
    )
    db.add(nueva_venta)
    etq_estado = "VENTA" if es_admin_v else "SOLICITUD VENTA PENDIENTE"
    db.add(
        models.BitacoraAuditoria(
            usuario_id=vendedor.id,
            accion_realizada=f"[{etq_estado}] Pieza #{prod.id} ({prod.nombre_refaccion}) | {metodo_pago} | {tipo_cliente} | ${precio_final:,.2f}"[:500],
        )
    )
    db.commit()
    dueno = db.query(models.Usuario).filter(models.Usuario.id == prod.dueno_id).first()
    if dueno and dueno.telefono_celular:
        background_tasks.add_task(
            enviar_alerta_whatsapp_task, dueno.telefono_celular, prod.id, prod.nombre_refaccion
        )
    msg_ok = (
        "Venta+registrada+en+caja"
        if es_admin_v
        else "Solicitud+enviada+al+Administrador+para+confirmar+pago"
    )
    return RedirectResponse(url=f"/mostrador?msg={msg_ok}", status_code=status.HTTP_303_SEE_OTHER)
@app.post("/ventas/confirmar/{venta_id}")
def confirmar_venta_pendiente(
    venta_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    venta = (
        db.query(models.HistorialVenta)
        .filter(models.HistorialVenta.id == venta_id)
        .with_for_update()
        .first()
    )
    if not venta or venta.estado_venta != models.EstadoVentaEnum.Pendiente:
        return RedirectResponse(
            url="/mostrador?error=Venta+no+encontrada+o+ya+procesada",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    venta.estado_venta = models.EstadoVentaEnum.Completada
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[VENTA CONFIRMADA] Venta #{venta.id} (Pieza #{venta.producto_id}) aprobada"[:500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Venta+confirmada+y+agregada+a+caja",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/ventas/rechazar/{venta_id}")
def rechazar_venta_pendiente(
    venta_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    venta = (
        db.query(models.HistorialVenta)
        .filter(models.HistorialVenta.id == venta_id)
        .with_for_update()
        .first()
    )
    if not venta or venta.estado_venta != models.EstadoVentaEnum.Pendiente:
        return RedirectResponse(
            url="/mostrador?error=Venta+no+encontrada+o+ya+procesada",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    prod = (
        db.query(models.Producto)
        .filter(models.Producto.id == venta.producto_id)
        .with_for_update()
        .first()
    )
    if prod:
        prod.cantidad_disponible += 1
    venta.estado_venta = models.EstadoVentaEnum.Cancelada_Devuelta
    venta.saldo_por_cobrar = Decimal("0.00")
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[VENTA RECHAZADA] Venta #{venta.id} rechazada; pieza #{venta.producto_id} devuelta a stock"[:500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Solicitud+rechazada+y+pieza+devuelta+a+bodega",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/ventas/devolver/{venta_id}")
def devolver_venta(
    venta_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    venta = (
        db.query(models.HistorialVenta)
        .filter(models.HistorialVenta.id == venta_id)
        .with_for_update()
        .first()
    )
    if not venta or venta.estado_venta != models.EstadoVentaEnum.Completada:
        return RedirectResponse(
            url="/mostrador?tab=ventas&error=Venta+no+válida+para+devolución",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    prod = (
        db.query(models.Producto)
        .filter(models.Producto.id == venta.producto_id)
        .with_for_update()
        .first()
    )
    if prod:
        prod.cantidad_disponible += 1
    venta.estado_venta = models.EstadoVentaEnum.Cancelada_Devuelta
    if venta.liquidado_al_dueno:
        venta.liquidado_al_dueno = False
        venta.saldo_por_cobrar = -abs(a_decimal(venta.precio_costo_dueno))
        nota_liq = "Se generó cargo por pieza ya liquidada"
    else:
        venta.saldo_por_cobrar = Decimal("0.00")
        nota_liq = "Saldo pendiente anulado"
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[DEVOLUCIÓN] Venta #{venta.id} (Pieza #{venta.producto_id}) reingresada. {nota_liq}"[:500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=ventas&msg=Devolución+procesada+y+stock+restaurado",
        status_code=status.HTTP_303_SEE_OTHER,
)
@app.post("/liquidaciones/procesar/{dueno_id}")
def procesar_liquidacion(
    dueno_id: int,
    ids_ventas: str = Form(""),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    ids_lista = [int(x) for x in ids_ventas.split(",") if x.strip().isdigit()]
    if not ids_lista:
        return RedirectResponse(
            url="/mostrador?tab=ventas&error=No+se+seleccionaron+movimientos+válidos",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    ventas = (
        db.query(models.HistorialVenta)
        .join(models.Producto, models.HistorialVenta.producto_id == models.Producto.id)
        .filter(
            models.HistorialVenta.id.in_(ids_lista),
            models.Producto.dueno_id == dueno_id,
            models.HistorialVenta.liquidado_al_dueno == False,
            models.HistorialVenta.saldo_por_cobrar != Decimal("0.00"),
            models.HistorialVenta.estado_venta.in_(
                [models.EstadoVentaEnum.Completada, models.EstadoVentaEnum.Cancelada_Devuelta]
            ),
        )
        .with_for_update(of=models.HistorialVenta)
        .all()
    )

    if not ventas:
        return RedirectResponse(
            url="/mostrador?tab=ventas&error=Sin+partidas+elegibles+para+liquidar",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    saldo_neto = sum((a_decimal(v.saldo_por_cobrar) for v in ventas), Decimal("0.00"))
    if saldo_neto < Decimal("0.00"):
        return RedirectResponse(
            url="/mostrador?tab=ventas&error=El+socio+tiene+saldo+deudor+negativo+pendiente+de+cubrir",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    for v in ventas:
        v.liquidado_al_dueno = True
        v.saldo_por_cobrar = Decimal("0.00")

    dueno = db.query(models.Usuario).filter(models.Usuario.id == dueno_id).first()
    db.add(
        models.BitacoraAuditoria(
            usuario_id=admin.id,
            accion_realizada=f"[LIQUIDACIÓN] Corte liquidado a {dueno.nombre if dueno else f'Socio #{dueno_id}'} por ${saldo_neto:,.2f} ({len(ventas)} movs)"[:500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=ventas&msg=Liquidación+registrada+en+bitácora",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/inventario/exportar/csv")
def exportar_inventario_excel(
    dueno_id: str = "todos",
    db: Session = Depends(database.get_db),
    operador: models.Usuario = Depends(security.PermisoRol(["Administrador", "Vendedor"])),
):
    rol_op = operador.rol.value if hasattr(operador.rol, "value") else str(operador.rol)
    es_admin_op = rol_op == "Administrador"
    query = db.query(models.Producto).filter(models.Producto.cantidad_disponible > 0)

    if not es_admin_op or dueno_id == "mio":
        query = query.filter(models.Producto.dueno_id == operador.id)
    elif dueno_id.isdigit():
        query = query.filter(models.Producto.dueno_id == int(dueno_id))

    productos = query.order_by(models.Producto.id.asc()).all()
    usuarios_map = {u.id: u.nombre for u in db.query(models.Usuario).all()}

    wb = Workbook()
    ws = wb.active
    ws.title = "Inventario"
    ws.append([
        "Folio #ID",
        "Categoría",
        "Refacción",
        "Marca",
        "Modelo",
        "Años",
        "Cantidad",
        "Ubicación",
        "Propietario",
        "Costo ($)",
        "Público ($)",
    ])
    for p in productos:
        cat_txt = p.categoria.value if hasattr(p.categoria, "value") else str(p.categoria)
        ws.append([
            p.id,
            cat_txt,
            p.nombre_refaccion,
            p.marca,
            p.modelo,
            p.ano_grupo,
            p.cantidad_disponible,
            p.ubicacion_fisica,
            usuarios_map.get(p.dueno_id, "Bodega"),
            float(a_decimal(p.precio_real)) if es_admin_op else 0,
            float(a_decimal(p.precio_sugerido)),
        ])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    headers = {"Content-Disposition": 'attachment; filename="Inventario_AutoStock_Mayab.xlsx"'}
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )
@app.get("/inventario/reporte/pdf", response_class=HTMLResponse)
def exportar_inventario_pdf(
    dueno_id: str = "todos",
    db: Session = Depends(database.get_db),
    operador: models.Usuario = Depends(security.PermisoRol(["Administrador", "Vendedor"])),
):
    rol_op = operador.rol.value if hasattr(operador.rol, "value") else str(operador.rol)
    es_admin_op = rol_op == "Administrador"
    query = db.query(models.Producto).filter(models.Producto.cantidad_disponible > 0)

    titulo_dueno = "Inventario General"
    if not es_admin_op or dueno_id == "mio":
        query = query.filter(models.Producto.dueno_id == operador.id)
        titulo_dueno = operador.nombre
    elif dueno_id.isdigit():
        query = query.filter(models.Producto.dueno_id == int(dueno_id))
        u_d = db.query(models.Usuario).filter(models.Usuario.id == int(dueno_id)).first()
        titulo_dueno = u_d.nombre if u_d else f"Afiliado #{dueno_id}"

    productos = query.order_by(models.Producto.id.asc()).all()
    total_costo = sum((a_decimal(p.precio_real) * p.cantidad_disponible for p in productos), Decimal("0.00"))
    total_pub = sum((a_decimal(p.precio_sugerido) * p.cantidad_disponible for p in productos), Decimal("0.00"))
    filas = "".join([
        f"<tr><td>#{p.id}</td><td>{html.escape(p.nombre_refaccion)}</td><td>{html.escape(p.marca)} {html.escape(p.modelo)} ({html.escape(p.ano_grupo)})</td><td>{p.cantidad_disponible}</td><td>{html.escape(p.ubicacion_fisica)}</td><td>${a_decimal(p.precio_real):,.2f}</td><td>${a_decimal(p.precio_sugerido):,.2f}</td></tr>"
        for p in productos
    ])
    fecha_gen = formatear_cancun(ahora_utc())
    return HTMLResponse(
        f"<!DOCTYPE html><html><head><meta charset='UTF-8'><title>Inventario AutoStock Mayab</title><style>body{{font-family:Arial,sans-serif;padding:20px;color:#0f172a}}table{{width:100%;border-collapse:collapse;margin-top:14px;font-size:12px}}th,td{{border:1px solid #cbd5e1;padding:7px;text-align:left}}th{{background:#0f172a;color:#fff}}</style></head><body onload='window.print()'><h2>AutoStock Mayab Cancún — {html.escape(titulo_dueno)}</h2><p>Generado: {fecha_gen} (Hora Cancún) | Piezas: {len(productos)} | Valuación Costo: <b>${total_costo:,.2f}</b> | Valuación Público: <b>${total_pub:,.2f}</b></p><table><thead><tr><th>Folio</th><th>Refacción</th><th>Vehículo</th><th>Cant.</th><th>Ubicación</th><th>Costo</th><th>Público</th></tr></thead><tbody>{filas}</tbody></table></body></html>"
    )

@app.post("/taller/guardar-perfil")
def guardar_perfil_taller(
    nombre_taller: str = Form(...),
    colonia_region: str = Form(...),
    especialidad: str = Form("Mecánica General"),
    margen_porcentaje: float = Form(15.0),
    pin_seguridad: str = Form(""),
    logo_taller: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Mecanico", "Administrador"])),
):
    perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
    pin_limpio = re.sub(r"\D", "", pin_seguridad)[:4]

    if not perfil and len(pin_limpio) != 4:
        return RedirectResponse(
            url="/mostrador?error=Debes+definir+un+PIN+numérico+de+4+dígitos",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if pin_limpio and len(pin_limpio) != 4:
        return RedirectResponse(
            url="/mostrador?error=El+PIN+debe+ser+de+exactamente+4+dígitos",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    url_logo = subir_archivo_a_storage(logo_taller, "talleres") if logo_taller else None
    margen_dec = Decimal(str(max(0.0, min(200.0, margen_porcentaje)))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    if perfil:
        perfil.nombre_taller = nombre_taller.strip()[:150]
        perfil.colonia_region = colonia_region.strip()[:150]
        perfil.especialidad = especialidad.strip()[:100]
        perfil.margen_porcentaje = margen_dec
        if len(pin_limpio) == 4:
            perfil.pin_hash = security.obtener_password_hash(pin_limpio)
        if url_logo:
            perfil.logo_taller = url_logo
    else:
        db.add(
            models.PerfilTaller(
                usuario_id=u.id,
                nombre_taller=nombre_taller.strip()[:150],
                colonia_region=colonia_region.strip()[:150],
                especialidad=especialidad.strip()[:100],
                margen_porcentaje=margen_dec,
                pin_hash=security.obtener_password_hash(pin_limpio),
                logo_taller=url_logo,
            )
        )
    db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Perfil+de+taller+actualizado", status_code=status.HTTP_303_SEE_OTHER
    )


@app.post("/taller/verificar-pin")
def verificar_pin_taller(
    data: dict,
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Mecanico", "Administrador"])),
):
    ahora_ts = datetime.now(timezone.utc).timestamp()
    _limpiar_rate_limit_si_crece(INTENTOS_PIN_FALLIDOS, 300, ahora_ts)
    recientes = [t for t in INTENTOS_PIN_FALLIDOS.get(u.id, []) if ahora_ts - t < 300]
    INTENTOS_PIN_FALLIDOS[u.id] = recientes
    if len(recientes) >= 5:
        return JSONResponse(
            {"ok": False, "error": "Demasiados intentos de PIN. Espera 5 minutos."},
            status_code=429,
        )

    pin_ingresado = str(data.get("pin", "")).strip() if isinstance(data, dict) else ""
    perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
    if not perfil or not perfil.pin_hash:
        return JSONResponse(
            {"ok": False, "error": "Configura primero tu PIN de 4 dígitos en Mi Taller."},
            status_code=400,
        )

    if len(pin_ingresado) == 4 and security.verificar_password(pin_ingresado, perfil.pin_hash):
        INTENTOS_PIN_FALLIDOS.pop(u.id, None)
        return JSONResponse({"ok": True})

    INTENTOS_PIN_FALLIDOS.setdefault(u.id, []).append(ahora_ts)
    return JSONResponse({"ok": False, "error": "PIN incorrecto"}, status_code=401)
        
@app.post("/auth/foto-perfil")
def actualizar_foto_perfil(
    foto_perfil: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?error=Inicia+sesion", status_code=status.HTTP_303_SEE_OTHER
        )
    url_foto = subir_archivo_a_storage(foto_perfil, "perfiles")
    if url_foto:
        u.foto_perfil = url_foto
        db.commit()
    return RedirectResponse(
        url="/mostrador?msg=Foto+de+perfil+actualizada", status_code=status.HTTP_303_SEE_OTHER
    )


@app.post("/garaje/agregar")
def agregar_auto_garaje(
    marca: str = Form(...),
    modelo: str = Form(...),
    ano: str = Form(...),
    apodo: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?error=Inicia+sesión", status_code=status.HTTP_303_SEE_OTHER
        )
    db.add(
        models.GarajeUsuario(
            usuario_id=u.id,
            marca=marca.strip()[:80],
            modelo=modelo.strip()[:80],
            ano=ano.strip()[:20],
            apodo=apodo.strip()[:100] or None,
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=garaje&msg=Vehículo+guardado+en+Mi+Garaje",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/garaje/eliminar/{garaje_id}")
def eliminar_auto_garaje(
    garaje_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador", status_code=status.HTTP_303_SEE_OTHER)
    item = (
        db.query(models.GarajeUsuario)
        .filter(models.GarajeUsuario.id == garaje_id, models.GarajeUsuario.usuario_id == u.id)
        .first()
    )
    if item:
        db.delete(item)
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=garaje&msg=Vehículo+eliminado", status_code=status.HTTP_303_SEE_OTHER
    )


@app.post("/mercado/publicar")
def publicar_en_mercado(
    titulo: str = Form(...),
    categoria: str = Form(...),
    precio: float = Form(...),
    zona_cancun: str = Form("Cancún Centro"),
    descripcion: str = Form(...),
    es_subasta: str = Form("no"),
    mostrar_whatsapp: str = Form("no"),
    url_imagen: str = Form(None),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=mercado&error=Inicia+sesión",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    precio_dec = a_decimal(precio)
    if precio_dec <= Decimal("0.00"):
        return RedirectResponse(
            url="/mostrador?tab=mercado&error=El+precio+debe+ser+mayor+a+0",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    es_sub = es_subasta == "si"
    urls_subidas = subir_fotos_a_storage(url_imagen, "mercado", 10)
    nuevo = models.AnuncioMercado(
        titulo=titulo.strip()[:160],
        categoria=categoria,
        precio=precio_dec,
        zona_cancun=zona_cancun.strip()[:120] or "Cancún Centro",
        descripcion=descripcion.strip()[:2000],
        mostrar_whatsapp=(mostrar_whatsapp == "si"),
        url_imagen=json.dumps(urls_subidas) if urls_subidas else None,
        es_subasta=es_sub,
        subasta_fin=(ahora_utc() + timedelta(hours=24)) if es_sub else None,
        puja_actual=precio_dec,
        usuario_id=u.id,
    )
    db.add(nuevo)
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&msg=Publicación+activa+en+Cancún",
        status_code=status.HTTP_303_SEE_OTHER,
)
@app.post("/mercado/pujar/{anuncio_id}")
def pujar_subasta(
    anuncio_id: int,
    monto: float = Form(...),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=mercado&error=Inicia+sesión",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    strikes = (
        db.query(models.BitacoraAuditoria)
        .filter(
            models.BitacoraAuditoria.usuario_id == u.id,
            models.BitacoraAuditoria.accion_realizada == "INCUMPLIMIENTO_SUBASTA",
        )
        .count()
    )
    if strikes >= 3:
        return RedirectResponse(
            url="/mostrador?tab=mercado&error=Cuenta+suspendida+para+subastas+(3+strikes)",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    anuncio = (
        db.query(models.AnuncioMercado)
        .filter(models.AnuncioMercado.id == anuncio_id)
        .with_for_update()
        .first()
    )
    ahora = ahora_utc()
    fin_sub = a_utc_aware(anuncio.subasta_fin) if anuncio else None
    monto_dec = a_decimal(monto)
    min_requerido = (a_decimal(anuncio.puja_actual) + Decimal("50.00")) if anuncio else Decimal("0.00")

    if (
        anuncio
        and anuncio.es_subasta
        and not anuncio.vendido
        and fin_sub
        and fin_sub > ahora
        and anuncio.usuario_id != u.id
        and monto_dec >= min_requerido
    ):
        anuncio.puja_actual = monto_dec
        anuncio.ganador_id = u.id
        db.add(models.PujaSubasta(anuncio_id=anuncio.id, usuario_id=u.id, monto=monto_dec))
        db.commit()
        return RedirectResponse(
            url="/mostrador?tab=mercado&msg=Puja+registrada+con+éxito",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url="/mostrador?tab=mercado&error=Subasta+finalizada+o+puja+menor+al+mínimo",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/mercado/subasta-incumplida/{anuncio_id}")
def subasta_incumplida(
    anuncio_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador?tab=mercado", status_code=status.HTTP_303_SEE_OTHER)
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    anuncio = (
        db.query(models.AnuncioMercado)
        .filter(models.AnuncioMercado.id == anuncio_id)
        .with_for_update()
        .first()
    )
    fin_sub = a_utc_aware(anuncio.subasta_fin) if anuncio else None
    if (
        anuncio
        and anuncio.es_subasta
        and anuncio.ganador_id
        and (anuncio.usuario_id == u.id or rol_u == "Administrador")
        and (fin_sub is None or fin_sub <= ahora_utc())
    ):
        incumplido_id = anuncio.ganador_id
        db.add(
            models.BitacoraAuditoria(
                usuario_id=incumplido_id, accion_realizada="INCUMPLIMIENTO_SUBASTA"
            )
        )
        db.query(models.PujaSubasta).filter(
            models.PujaSubasta.anuncio_id == anuncio.id,
            models.PujaSubasta.usuario_id == incumplido_id,
        ).delete()
        siguiente_puja = (
            db.query(models.PujaSubasta)
            .filter(models.PujaSubasta.anuncio_id == anuncio.id)
            .order_by(models.PujaSubasta.monto.desc())
            .first()
        )
        if siguiente_puja:
            anuncio.ganador_id = siguiente_puja.usuario_id
            anuncio.puja_actual = siguiente_puja.monto
            msg = "Strike+aplicado+y+subasta+asignada+al+segundo+postor"
        else:
            anuncio.ganador_id = None
            anuncio.puja_actual = anuncio.precio
            anuncio.subasta_fin = ahora_utc() + timedelta(hours=24)
            msg = "Strike+aplicado+y+subasta+reactivada+24h"
        db.commit()
        return RedirectResponse(
            url=f"/mostrador?tab=mercado&msg={msg}", status_code=status.HTTP_303_SEE_OTHER
        )
    return RedirectResponse(
        url="/mostrador?tab=mercado&error=Aún+no+vence+el+plazo+de+la+subasta",
        status_code=status.HTTP_303_SEE_OTHER,
)
@app.post("/mercado/editar/{anuncio_id}")
def editar_anuncio_mercado(
    anuncio_id: int,
    titulo: str = Form(...),
    categoria: str = Form(...),
    precio: float = Form(...),
    zona_cancun: str = Form(...),
    descripcion: str = Form(...),
    nuevas_fotos: str = Form(""),
    reemplazar_fotos: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador?tab=mercado", status_code=status.HTTP_303_SEE_OTHER)
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    anuncio = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
    if anuncio and (anuncio.usuario_id == u.id or rol_u == "Administrador"):
        anuncio.titulo = titulo.strip()[:160]
        anuncio.categoria = categoria
        anuncio.precio = max(Decimal("0.00"), a_decimal(precio))
        anuncio.zona_cancun = zona_cancun.strip()[:120]
        anuncio.descripcion = descripcion.strip()[:2000]
        if nuevas_fotos:
            urls_nuevas = subir_fotos_a_storage(nuevas_fotos, "mercado", 10)
            if urls_nuevas:
                if reemplazar_fotos == "si" or not anuncio.url_imagen:
                    anuncio.url_imagen = json.dumps(urls_nuevas)
                else:
                    actuales = (
                        json.loads(anuncio.url_imagen)
                        if anuncio.url_imagen.startswith("[")
                        else [anuncio.url_imagen]
                    )
                    anuncio.url_imagen = json.dumps((actuales + urls_nuevas)[:10])
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&msg=Publicación+actualizada",
        status_code=status.HTTP_303_SEE_OTHER,
    )

@app.post("/mercado/vendido/{anuncio_id}")
def marcar_anuncio_vendido(
    anuncio_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador?tab=mercado", status_code=status.HTTP_303_SEE_OTHER)
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    anuncio = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
    if anuncio and (anuncio.usuario_id == u.id or rol_u == "Administrador"):
        anuncio.vendido = True
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&msg=Anuncio+marcado+como+vendido",
        status_code=status.HTTP_303_SEE_OTHER,
    )

@app.post("/mercado/eliminar/{anuncio_id}")
def eliminar_anuncio_mercado(
    anuncio_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador?tab=mercado", status_code=status.HTTP_303_SEE_OTHER)
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    anuncio = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
    if anuncio and (anuncio.usuario_id == u.id or rol_u == "Administrador"):
        db.delete(anuncio)
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&msg=Publicación+eliminada",
        status_code=status.HTTP_303_SEE_OTHER,
        )
@app.get("/mercado/mensajes/bandeja")
def bandeja_mensajes_mercado(
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return JSONResponse({"ok": False, "hilos": [], "no_leidos": 0})
    msgs = (
        db.query(models.MensajeMercado)
        .filter(
            (models.MensajeMercado.remitente_id == u.id)
            | (models.MensajeMercado.destinatario_id == u.id)
        )
        .order_by(models.MensajeMercado.id.desc())
        .limit(200)
        .all()
    )
    ids_u = {u.id}
    ids_a = set()
    for m in msgs:
        ids_u.update([m.remitente_id, m.destinatario_id])
        ids_a.add(m.anuncio_id)
    usuarios_map = {
        x.id: x.nombre
        for x in db.query(models.Usuario).filter(models.Usuario.id.in_(ids_u)).all()
    }
    anuncios_map = {
        x.id: x.titulo
        for x in db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id.in_(ids_a)).all()
    }

    hilos = {}
    no_leidos = 0
    for m in msgs:
        if m.destinatario_id == u.id and not m.leido:
            no_leidos += 1
        otro_id = m.destinatario_id if m.remitente_id == u.id else m.remitente_id
        clave = f"{m.anuncio_id}_{otro_id}"
        if clave not in hilos:
            hilos[clave] = {
                "anuncio_id": m.anuncio_id,
                "anuncio_titulo": anuncios_map.get(m.anuncio_id, f"Publicación #{m.anuncio_id}"),
                "otro_id": otro_id,
                "otro_nombre": usuarios_map.get(otro_id, "Usuario"),
                "ultimo_texto": m.texto,
                "sin_leer": bool(m.destinatario_id == u.id and not m.leido),
                "fecha": formatear_cancun(m.fecha_envio, "%d/%m %H:%M"),
            }
    return JSONResponse({"ok": True, "hilos": list(hilos.values()), "no_leidos": no_leidos})

@app.get("/mercado/mensajes/hilo/{anuncio_id}/{otro_id}")
def obtener_hilo_mercado(
    anuncio_id: int,
    otro_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return JSONResponse({"ok": False, "mensajes": []})
    msgs = (
        db.query(models.MensajeMercado)
        .filter(
            models.MensajeMercado.anuncio_id == anuncio_id,
            (
                (models.MensajeMercado.remitente_id == u.id)
                & (models.MensajeMercado.destinatario_id == otro_id)
            )
            | (
                (models.MensajeMercado.remitente_id == otro_id)
                & (models.MensajeMercado.destinatario_id == u.id)
            ),
        )
        .order_by(models.MensajeMercado.id.asc())
        .limit(100)
        .all()
    )
    hubo_cambios = False
    for m in msgs:
        if m.destinatario_id == u.id and not m.leido:
            m.leido = True
            hubo_cambios = True
    if hubo_cambios:
        db.commit()
    return JSONResponse({
        "ok": True,
        "mensajes": [
            {
                "id": m.id,
                "es_mio": m.remitente_id == u.id,
                "texto": m.texto,
                "hora": formatear_cancun(m.fecha_envio, "%d/%m %H:%M"),
            }
            for m in msgs
        ],
    })


@app.post("/mercado/mensajes/enviar")
def enviar_mensaje_mercado(
    data: dict,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return JSONResponse({"ok": False}, status_code=401)
    if not isinstance(data, dict):
        return JSONResponse({"ok": False, "error": "Payload inválido"}, status_code=400)

    try:
        anuncio_id = int(data.get("anuncio_id", 0))
        dest_id = int(data.get("destinatario_id", 0))
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "IDs inválidos"}, status_code=400)

    texto = str(data.get("texto", "")).strip()[:500]
    if not texto or dest_id == u.id:
        return JSONResponse({"ok": False}, status_code=400)

    anuncio = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
    if not anuncio:
        return JSONResponse({"ok": False, "error": "Anuncio no encontrado"}, status_code=404)

    if u.id != anuncio.usuario_id and dest_id != anuncio.usuario_id:
        return JSONResponse({"ok": False, "error": "Destinatario no válido"}, status_code=403)

    dest_user = db.query(models.Usuario).filter(models.Usuario.id == dest_id).first()
    if not dest_user:
        return JSONResponse({"ok": False, "error": "Usuario no existe"}, status_code=404)

    db.add(
        models.MensajeMercado(
            anuncio_id=anuncio_id, remitente_id=u.id, destinatario_id=dest_id, texto=texto
        )
    )
    db.commit()
    return JSONResponse({"ok": True})

@app.post("/urgente/crear")
def crear_solicitud_urgente(
    titulo: str = Form(...),
    vehiculo: str = Form(...),
    detalles: str = Form(...),
    zona_cancun: str = Form("Cancún"),
    url_imagen: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=mercado&sub=busco&error=Inicia+sesión",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    url_foto = subir_archivo_a_storage(url_imagen, "urgentes") if url_imagen else None
    db.add(
        models.SolicitudUrgente(
            usuario_id=u.id,
            titulo=titulo.strip()[:160],
            vehiculo=vehiculo.strip()[:120],
            detalles=detalles.strip()[:1000],
            zona_cancun=zona_cancun.strip()[:120] or "Cancún",
            url_imagen=url_foto,
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&sub=busco&msg=Solicitud+publicada",
        status_code=status.HTTP_303_SEE_OTHER,
    )

@app.post("/urgente/responder/{sol_id}")
def responder_solicitud_urgente(
    sol_id: int,
    mensaje: str = Form(...),
    precio_ofrecido: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=mercado&sub=busco&error=Inicia+sesión",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    sol = db.query(models.SolicitudUrgente).filter(models.SolicitudUrgente.id == sol_id).first()
    if not sol or sol.resuelto:
        return RedirectResponse(
            url="/mostrador?tab=mercado&sub=busco&error=Solicitud+cerrada+o+inexistente",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    precio_val = a_decimal(precio_ofrecido) if precio_ofrecido.strip() else None
    if precio_val is not None and precio_val < Decimal("0.00"):
        precio_val = None

    db.add(
        models.RespuestaUrgente(
            solicitud_id=sol_id,
            usuario_id=u.id,
            mensaje=mensaje.strip()[:500],
            precio_ofrecido=precio_val,
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&sub=busco&msg=Respuesta+enviada",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/urgente/cerrar/{sol_id}")
def cerrar_solicitud_urgente(
    sol_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=mercado&sub=busco", status_code=status.HTTP_303_SEE_OTHER
        )
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    sol = db.query(models.SolicitudUrgente).filter(models.SolicitudUrgente.id == sol_id).first()
    if sol and (sol.usuario_id == u.id or rol_u == "Administrador"):
        sol.resuelto = True
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&sub=busco&msg=Solicitud+marcada+como+conseguida",
        status_code=status.HTTP_303_SEE_OTHER,
    )
@app.post("/diagnostico/crear")
def crear_diagnostico_foro(
    vehiculo: str = Form(...),
    sintoma: str = Form(...),
    descripcion: str = Form(...),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=comunidad&error=Inicia+sesión",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    db.add(
        models.DiagnosticoForo(
            usuario_id=u.id,
            vehiculo=vehiculo.strip()[:120],
            sintoma=sintoma.strip()[:200],
            descripcion=descripcion.strip()[:1500],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=comunidad&msg=Consulta+publicada",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/diagnostico/comentar/{foro_id}")
def comentar_diagnostico_foro(
    foro_id: int,
    comentario: str = Form(...),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?tab=comunidad&error=Inicia+sesión",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    foro = db.query(models.DiagnosticoForo).filter(models.DiagnosticoForo.id == foro_id).first()
    if not foro:
        return RedirectResponse(
            url="/mostrador?tab=comunidad&error=Consulta+no+encontrada",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    db.add(
        models.ComentarioDiagnostico(
            diagnostico_id=foro_id,
            usuario_id=u.id,
            comentario=comentario.strip()[:1000],
        )
    )
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=comunidad&msg=Aporte+publicado",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/diagnostico/solucionado/{foro_id}")
def marcar_diagnostico_solucionado(
    foro_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador?tab=comunidad", status_code=status.HTTP_303_SEE_OTHER)
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    foro = db.query(models.DiagnosticoForo).filter(models.DiagnosticoForo.id == foro_id).first()
    if foro and (foro.usuario_id == u.id or rol_u == "Administrador"):
        foro.solucionado = True
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=comunidad&msg=Marcado+como+solucionado",
        status_code=status.HTTP_303_SEE_OTHER,
    )

@app.post("/diagnostico/eliminar/{foro_id}")
def eliminar_diagnostico_foro(
    foro_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    foro = db.query(models.DiagnosticoForo).filter(models.DiagnosticoForo.id == foro_id).first()
    if foro:
        db.delete(foro)
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=comunidad&msg=Consulta+eliminada",
        status_code=status.HTTP_303_SEE_OTHER,
    )
@app.post("/cotizacion/pdf")
def generar_pdf_cotizacion(
    data: dict,
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Vendedor", "Mecanico"])),
):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Payload JSON inválido")

    items = data.get("items") or data.get("partidas") or []
    if not isinstance(items, list) or len(items) > 50:
        raise HTTPException(status_code=400, detail="Máximo 50 partidas por cotización")

    folio_cot = (
        str(data.get("folio", "")).strip()[:30]
        or f"COT-{datetime.now(TZ_CANCUN).strftime('%m%d')}-{uuid.uuid4().hex[:3].upper()}"
    )
    cliente = str(data.get("cliente", "Público en General")).strip()[:100] or "Público en General"
    vehiculo = str(data.get("vehiculo", "No especificado")).strip()[:100] or "No especificado"
    con_iva = bool(data.get("con_iva", False))

    nombre_negocio = u.nombre
    subtitulo_negocio = f"Cancún, Quintana Roo • Tel: {u.telefono_celular}"

    perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
    if perfil:
        nombre_negocio = perfil.nombre_taller
        subtitulo_negocio = f"{perfil.colonia_region} • {perfil.especialidad} • Tel: {u.telefono_celular}"

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()

    elementos = [
        Paragraph(f"<b>{html.escape(nombre_negocio.upper())}</b>", styles["Title"]),
        Paragraph(html.escape(subtitulo_negocio), styles["Normal"]),
        Spacer(1, 10),
    ]

    t_banner = Table(
        [["COTIZACIÓN DE SERVICIO Y REFACCIONES", f"FOLIO: {html.escape(folio_cot)}"]],
        colWidths=[370, 150],
    )
    t_banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f172a")),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    elementos.extend([t_banner, Spacer(1, 8)])

    datos_cli = [
        ["CLIENTE:", html.escape(cliente), "FECHA:", formatear_cancun(ahora_utc(), "%d/%m/%Y")],
        ["VEHÍCULO:", html.escape(vehiculo), "VIGENCIA:", "5 días naturales"],
    ]
    t_cli = Table(datos_cli, colWidths=[80, 210, 115, 115])
    t_cli.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([t_cli, Spacer(1, 12)])

    tabla_datos = [["Cant.", "Descripción de Concepto / Refacción", "P. Unitario", "Importe"]]
    subtotal_general = Decimal("0.00")

    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            cant = max(1, min(999, int(it.get("cantidad") or it.get("cant") or 1)))
        except (ValueError, TypeError):
            cant = 1
        precio_u = max(Decimal("0.00"), a_decimal(it.get("precio") or it.get("unitario") or 0))
        nombre_it = str(it.get("nombre") or it.get("desc") or "Servicio / Refacción").strip()[:90]
        importe = (precio_u * cant).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        subtotal_general += importe
        tabla_datos.append([str(cant), html.escape(nombre_it), f"${precio_u:,.2f}", f"${importe:,.2f}"])

    if con_iva:
        iva_monto = (subtotal_general * Decimal("0.16")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total_final = subtotal_general + iva_monto
        tabla_datos.append(["", "", "SUBTOTAL:", f"${subtotal_general:,.2f}"])
        tabla_datos.append(["", "", "IVA (16%):", f"${iva_monto:,.2f}"])
        tabla_datos.append(["", "", "TOTAL MXN:", f"${total_final:,.2f}"])
        fila_inicio_resumen = -3
    else:
        tabla_datos.append(["", "", "TOTAL MXN:", f"${subtotal_general:,.2f}"])
        fila_inicio_resumen = -1

    t = Table(tabla_datos, colWidths=[45, 295, 90, 90])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, fila_inicio_resumen - 1), 0.5, colors.HexColor("#cbd5e1")),
        ("FONTNAME", (2, fila_inicio_resumen), (-1, -1), "Helvetica-Bold"),
        ("BACKGROUND", (2, -1), (-1, -1), colors.HexColor("#0f172a")),
        ("TEXTCOLOR", (2, -1), (-1, -1), colors.white),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([t, Spacer(1, 14)])

    terminos_tabla = [
        ["TÉRMINOS Y CONDICIONES DE LA COTIZACIÓN"],
        [
            "1. Esta cotización tiene una validez de cinco (5) días naturales a partir de su fecha de expedición.\n"
            "2. Si durante el desarme o revisión se detectan daños ocultos adicionales, se notificará al cliente para su previa autorización.\n"
            "3. Los precios de refacciones están sujetos a disponibilidad al momento de confirmar el anticipo."
        ],
    ]
    t_term = Table(terminos_tabla, colWidths=[520])
    t_term.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#f1f5f9")),
        ("FONTNAME", (0, 0), (0, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (0, 0), 8),
        ("FONTSIZE", (0, 1), (0, 1), 7.5),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#334155")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([t_term, Spacer(1, 26)])

    t_firmas_cot = Table(
        [
            ["________________________________________", "________________________________________"],
            ["FIRMA DE AUTORIZACIÓN DEL CLIENTE", "SELLO Y FIRMA DEL TALLER"],
        ],
        colWidths=[260, 260],
    )
    t_firmas_cot.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 1), (-1, 1), 8),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.HexColor("#475569")),
    ]))
    elementos.append(t_firmas_cot)

    doc.build(elementos)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Cotizacion_{folio_cot}.pdf"'},
    )
def _validar_licencia_suite(usuario: models.Usuario) -> bool:
    rol_u = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    if rol_u == "Administrador":
        return True
    if getattr(usuario, "plan_membresia", "gratuito") == "vitalicio":
        return True
    f_mem = a_utc_aware(getattr(usuario, "membresia_hasta", None))
    return bool(f_mem and f_mem > ahora_utc())


@app.post("/suite/recepcion/crear")
def crear_recepcion_taller(
    folio: str = Form(""),
    cliente_nombre: str = Form(...),
    cliente_telefono: str = Form(""),
    vehiculo: str = Form(...),
    placas: str = Form(""),
    kilometraje: str = Form(""),
    nivel_gasolina: str = Form("1/2"),
    motivo_ingreso: str = Form(...),
    inventario_unidad: str = Form(""),
    danos_carroceria: str = Form(""),
    observaciones: str = Form(""),
    fotos_json: str = Form(""),
    firma_data_url: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    if not _validar_licencia_suite(u):
        return RedirectResponse(
            url="/mostrador?tab=suite&error=Activa+tu+licencia+Suite+Taller+para+guardar+recepciones",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    folio_limpio = (
        folio.strip()[:30]
        or f"REC-{datetime.now(TZ_CANCUN).strftime('%m%d')}-{uuid.uuid4().hex[:3].upper()}"
    )
    urls_fotos = subir_fotos_a_storage(fotos_json, "recepciones", 6)
    url_firma = subir_archivo_a_storage(firma_data_url, "firmas") if firma_data_url else None

    nueva_rec = models.RecepcionTaller(
        usuario_id=u.id,
        folio=folio_limpio,
        cliente_nombre=cliente_nombre.strip()[:120],
        cliente_telefono=re.sub(r"[^\d+]", "", cliente_telefono.strip())[:25] or None,
        vehiculo=vehiculo.strip()[:120],
        placas=placas.strip().upper()[:30] or None,
        kilometraje=kilometraje.strip()[:30] or None,
        nivel_gasolina=nivel_gasolina.strip()[:20] or "1/2",
        motivo_ingreso=motivo_ingreso.strip()[:500],
        inventario_unidad=inventario_unidad.strip()[:1000] or None,
        danos_carroceria=danos_carroceria.strip()[:1500] or None,
        observaciones=observaciones.strip()[:1000] or None,
        fotos_urls=json.dumps(urls_fotos) if urls_fotos else None,
        firma_cliente=url_firma,
    )
    db.add(nueva_rec)
    db.commit()
    return RedirectResponse(
        url="/mostrador?tab=suite&sub=historial&msg=Recepción+guardada+correctamente",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/suite/recepcion/{rec_id}/pdf")
def generar_pdf_recepcion(
    rec_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    rec = (
        db.query(models.RecepcionTaller)
        .filter(models.RecepcionTaller.id == rec_id, models.RecepcionTaller.usuario_id == u.id)
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Orden de recepción no encontrada")

    nombre_negocio = u.nombre
    subtitulo_negocio = f"Tel: {u.telefono_celular}"
    perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
    if perfil:
        nombre_negocio = perfil.nombre_taller
        subtitulo_negocio = f"{perfil.colonia_region} • {perfil.especialidad} • Tel: {u.telefono_celular}"

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()

    elementos = [
        Paragraph(f"<b>{html.escape(nombre_negocio.upper())}</b>", styles["Title"]),
        Paragraph(html.escape(subtitulo_negocio), styles["Normal"]),
        Spacer(1, 10),
        Paragraph(
            f"<b>ORDEN DE RECEPCIÓN Y CHECKLIST DE UNIDAD — FOLIO: {html.escape(rec.folio)}</b>",
            styles["Heading3"],
        ),
        Spacer(1, 8),
    ]

    datos_unidad = [
        ["PROPIETARIO:", html.escape(rec.cliente_nombre), "FECHA INGRESO:", formatear_cancun(rec.fecha_recepcion)],
        ["TELÉFONO:", html.escape(rec.cliente_telefono or "No registrado"), "PLACAS:", html.escape(rec.placas or "N/A")],
        ["VEHÍCULO:", html.escape(rec.vehiculo), "KILOMETRAJE:", html.escape(rec.kilometraje or "N/A")],
        ["COMBUSTIBLE:", html.escape(rec.nivel_gasolina), "ESTATUS:", "RECIBIDO EN TALLER"],
    ]
    t_info = Table(datos_unidad, colWidths=[95, 180, 105, 140])
    t_info.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([t_info, Spacer(1, 12)])

    detalles_tabla = [
        ["MOTIVO DE INGRESO / FALLA REPORTADA"],
        [Paragraph(html.escape(rec.motivo_ingreso), styles["Normal"])],
        ["INVENTARIO DE ACCESORIOS Y PERTENENCIAS"],
        [Paragraph(html.escape(rec.inventario_unidad or "Sin accesorios marcados"), styles["Normal"])],
        ["INSPECCIÓN EXTERIOR / ZONAS CON OBSERVACIÓN PREVIA"],
        [Paragraph(html.escape(rec.danos_carroceria or "Sin daños exteriores reportados al ingreso"), styles["Normal"])],
        ["OBSERVACIONES ADICIONALES / TESTIGOS EN TABLERO"],
        [Paragraph(html.escape(rec.observaciones or "Ninguna"), styles["Normal"])],
    ]
    t_det = Table(detalles_tabla, colWidths=[520])
    t_det.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#0f172a")),
        ("BACKGROUND", (0, 2), (0, 2), colors.HexColor("#0f172a")),
        ("BACKGROUND", (0, 4), (0, 4), colors.HexColor("#0f172a")),
        ("BACKGROUND", (0, 6), (0, 6), colors.HexColor("#0f172a")),
        ("TEXTCOLOR", (0, 0), (0, 0), colors.white),
        ("TEXTCOLOR", (0, 2), (0, 2), colors.white),
        ("TEXTCOLOR", (0, 4), (0, 4), colors.white),
        ("TEXTCOLOR", (0, 6), (0, 6), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    elementos.extend([t_det, Spacer(1, 24)])

    t_firmas = Table(
        [
            ["________________________________________", "________________________________________"],
            ["FIRMA DE CONFORMIDAD DEL CLIENTE", "FIRMA DE RECEPCIÓN DEL TALLER"],
        ],
        colWidths=[260, 260],
    )
    t_firmas.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 1), (-1, 1), 8),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.HexColor("#475569")),
    ]))
    elementos.append(t_firmas)

    doc.build(elementos)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Recepcion_{rec.folio}.pdf"'},
    )

@app.post("/api/analytics/ping")
def analytics_ping_actividad(
    data: dict,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not isinstance(data, dict):
        return JSONResponse({"ok": False}, status_code=400)
    token = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("token", "")))[:80]
    vista = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("vista", "inicio")))[:40] or "inicio"
    if len(token) < 8:
        return JSONResponse({"ok": False}, status_code=400)

    ahora = ahora_utc()
    rol_str = (
        (u.rol.value if hasattr(u.rol, "value") else str(u.rol))
        if u
        else "Publico"
    )
    sesion = (
        db.query(models.SesionActiva)
        .filter(models.SesionActiva.session_token == token)
        .first()
    )
    if sesion:
        delta = int((ahora - a_utc_aware(sesion.ultimo_latido)).total_seconds())
        if 0 < delta <= 120:
            sesion.segundos_actividad += delta
        sesion.ultimo_latido = ahora
        sesion.vista_actual = vista
        if u:
            sesion.usuario_id = u.id
            sesion.rol = rol_str
    else:
        db.add(
            models.SesionActiva(
                session_token=token,
                usuario_id=u.id if u else None,
                rol=rol_str,
                vista_actual=vista,
                inicio_sesion=ahora,
                ultimo_latido=ahora,
                segundos_actividad=15,
            )
        )
    db.commit()
    return JSONResponse({"ok": True})


@app.post("/api/analytics/busqueda")
def analytics_registrar_busqueda(
    data: dict,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not isinstance(data, dict):
        return JSONResponse({"ok": False}, status_code=400)
    termino = str(data.get("termino", "")).strip()[:120]
    marca = str(data.get("marca", "")).strip()[:60]
    modelo = str(data.get("modelo", "")).strip()[:60]
    ano = str(data.get("ano", "")).strip()[:20]
    if not (termino or marca or modelo):
        return JSONResponse({"ok": True})

    try:
        resultados = max(0, int(data.get("resultados", 0)))
    except (ValueError, TypeError):
        resultados = 0

    rol_str = (
        (u.rol.value if hasattr(u.rol, "value") else str(u.rol))
        if u
        else "Publico"
    )
    db.add(
        models.BusquedaLog(
            termino=termino.lower() or None,
            marca=marca or None,
            modelo=modelo or None,
            ano=ano or None,
            resultados=resultados,
            rol_usuario=rol_str,
        )
    )
    db.commit()
    return JSONResponse({"ok": True})


@app.get("/api/analytics/dashboard")
def analytics_dashboard_admin(
    rango: str = "30d",
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    ahora = ahora_utc()
    dias_map = {"7d": 7, "30d": 30, "max": 3650}
    dias = dias_map.get(rango, 30)
    desde = ahora - timedelta(days=dias)

    # 1. Usuarios en línea (latido en los últimos 90 segundos) y tiempo promedio
    limite_online = ahora - timedelta(seconds=90)
    sesiones_online = (
        db.query(models.SesionActiva)
        .filter(models.SesionActiva.ultimo_latido >= limite_online)
        .all()
    )
    por_rol_online = {"Mecanico": 0, "Vendedor": 0, "Publico_General": 0, "Publico": 0, "Administrador": 0}
    for s in sesiones_online:
        por_rol_online[s.rol] = por_rol_online.get(s.rol, 0) + 1

    sesiones_periodo = (
        db.query(models.SesionActiva)
        .filter(models.SesionActiva.ultimo_latido >= desde)
        .all()
    )
    total_sesiones = len(sesiones_periodo)
    seg_prom = (
        int(sum(s.segundos_actividad for s in sesiones_periodo) / total_sesiones)
        if total_sesiones
        else 0
    )

    # 2. Lo más buscado y demanda insatisfecha (0 resultados)
    busquedas_raw = (
        db.query(models.BusquedaLog)
        .filter(models.BusquedaLog.fecha >= desde)
        .order_by(models.BusquedaLog.id.desc())
        .limit(1500)
        .all()
    )
    conteo_busquedas: dict[str, int] = {}
    conteo_sin_res: dict[str, int] = {}
    for b in busquedas_raw:
        etiqueta = " ".join(filter(None, [b.termino, b.marca, b.modelo, b.ano])).strip()
        if not etiqueta:
            continue
        conteo_busquedas[etiqueta] = conteo_busquedas.get(etiqueta, 0) + 1
        if b.resultados == 0:
            conteo_sin_res[etiqueta] = conteo_sin_res.get(etiqueta, 0) + 1

    top_buscados = [
        {"consulta": k, "total": v}
        for k, v in sorted(conteo_busquedas.items(), key=lambda x: x[1], reverse=True)[:8]
    ]
    top_oportunidades = [
        {"consulta": k, "total": v}
        for k, v in sorted(conteo_sin_res.items(), key=lambda x: x[1], reverse=True)[:8]
    ]

    # 3. Ventas e ingresos en el rango + Más vendido vs Menos vendido (estancado)
    ventas_periodo = (
        db.query(models.HistorialVenta)
        .options(selectinload(models.HistorialVenta.producto))
        .filter(
            models.HistorialVenta.estado_venta == models.EstadoVentaEnum.Completada,
            models.HistorialVenta.fecha_venta >= desde,
        )
        .all()
    )
    ingresos_brutos = sum((a_decimal(v.precio_venta_publico) for v in ventas_periodo), Decimal("0.00"))
    ganancia_neta = sum((a_decimal(v.ganancia_comision) for v in ventas_periodo), Decimal("0.00"))

    ventas_por_cat: dict[str, int] = {}
    ventas_por_pieza: dict[str, int] = {}
    serie_diaria: dict[str, dict[str, float]] = {}
    for v in ventas_periodo:
        dia_k = formatear_cancun(v.fecha_venta, "%d/%m")
        if dia_k not in serie_diaria:
            serie_diaria[dia_k] = {"ingresos": 0.0, "ganancia": 0.0}
        serie_diaria[dia_k]["ingresos"] += float(a_decimal(v.precio_venta_publico))
        serie_diaria[dia_k]["ganancia"] += float(a_decimal(v.ganancia_comision))

        if v.producto:
            cat_n = v.producto.categoria.value if hasattr(v.producto.categoria, "value") else str(v.producto.categoria)
            ventas_por_cat[cat_n] = ventas_por_cat.get(cat_n, 0) + 1
            nom_p = f"{v.producto.nombre_refaccion} ({v.producto.marca})"
            ventas_por_pieza[nom_p] = ventas_por_pieza.get(nom_p, 0) + 1

    top_vendidos = [
        {"pieza": k, "ventas": v}
        for k, v in sorted(ventas_por_pieza.items(), key=lambda x: x[1], reverse=True)[:6]
    ]
    top_categorias = [
        {"categoria": k, "ventas": v}
        for k, v in sorted(ventas_por_cat.items(), key=lambda x: x[1], reverse=True)[:6]
    ]

    # Piezas menos vendidas (mayor tiempo en bodega sin rotación)
    activos_raw = (
        db.query(models.Producto)
        .filter(models.Producto.cantidad_disponible > 0)
        .order_by(models.Producto.fecha_ingreso.asc())
        .limit(6)
        .all()
    )
    menos_vendidos = [
        {
            "id": p.id,
            "sku": p.sku or f"#{p.id}",
            "pieza": f"{p.nombre_refaccion} ({p.marca} {p.modelo})",
            "dias": max(0, (ahora - a_utc_aware(p.fecha_ingreso)).days),
            "precio": float(a_decimal(p.precio_sugerido)),
        }
        for p in activos_raw
    ]

    return JSONResponse({
        "ok": True,
        "online_total": len(sesiones_online),
        "online_roles": por_rol_online,
        "sesiones_periodo": total_sesiones,
        "tiempo_promedio_seg": seg_prom,
        "ventas_count": len(ventas_periodo),
        "ingresos_brutos": float(ingresos_brutos),
        "ganancia_neta": float(ganancia_neta),
        "top_buscados": top_buscados,
        "top_oportunidades": top_oportunidades,
        "top_vendidos": top_vendidos,
        "top_categorias": top_categorias,
        "menos_vendidos": menos_vendidos,
        "serie_diaria": [{"fecha": k, **val} for k, val in list(serie_diaria.items())[-14:]],
    })
        
