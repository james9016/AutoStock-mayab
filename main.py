import io
import json
import logging
import os
import re
import html
import urllib.parse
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
from sqlalchemy import func, or_, text
from sqlalchemy.exc import DataError, IntegrityError, StatementError
from sqlalchemy.orm import Session, selectinload

import database
import models
import security
import utils
from utils import metricas_sistema
from routers import analitica_caja, catalogo, taller_suite

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("autostock")

app = FastAPI(title="AutoStock Mayab")
app.add_middleware(GZipMiddleware, minimum_size=500)
app.include_router(taller_suite.router)


def _dato_invalido(request: Request, exc: Exception):
    """En POST convierte datos mal capturados en un aviso. En lecturas deja el error real en el log."""
    if request.method != "POST":
        raise exc
    mensaje = "Revisa los datos capturados: hay un valor no válido o demasiado largo."
    if "form" in request.headers.get("content-type", ""):
        return RedirectResponse("/mostrador?msg=" + urllib.parse.quote(mensaje), status_code=303)
    return JSONResponse({"ok": False, "detail": mensaje, "error": mensaje}, status_code=400)


def _error_sql(request: Request, exc: StatementError):
    if isinstance(exc, DataError) or isinstance(exc.orig, LookupError):
        return _dato_invalido(request, exc)
    raise exc


app.add_exception_handler(InvalidOperation, _dato_invalido)


app.add_exception_handler(StatementError, _error_sql)
app.add_exception_handler(DataError, _error_sql)
app.add_exception_handler(IntegrityError, _dato_invalido)
app.include_router(analitica_caja.router)
app.include_router(catalogo.router)
app.include_router(catalogo.paginas)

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
    if str(valor).strip().lower().lstrip("+-").startswith(("nan", "inf", "snan")):
        raise InvalidOperation("Importe inválido")
    try:
        return Decimal(str(valor).strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return Decimal(default)
DUMMY_HASH = "$2b$12$eImiTXuWVxfM37uY4JANjQ.1n5g5.5g5.5g5.5g5.5g5.5g5.5g5."

def _host_normalizado(netloc: str, esquema: str) -> str:
    netloc = netloc.lower()
    puerto = ":443" if esquema == "https" else ":80"
    return netloc.removesuffix(puerto)


def _es_origen_valido(request: Request) -> bool:
    host = request.headers.get("host") or ""
    fuente = request.headers.get("origin") or request.headers.get("referer")
    if not host or not fuente:
        return False
    partes = urllib.parse.urlsplit(fuente)
    if partes.scheme not in ("http", "https"):
        return False
    return _host_normalizado(partes.netloc, partes.scheme) == _host_normalizado(host, partes.scheme)


MAX_BYTES_PETICION = 20 * 1024 * 1024


class LimiteCuerpo:
    """Rechaza peticiones enormes, con o sin Content-Length."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declarado = dict(scope["headers"]).get(b"content-length", b"0")
        if declarado.isdigit() and int(declarado) > MAX_BYTES_PETICION:
            return await JSONResponse({"detail": "Archivo demasiado grande"}, status_code=413)(scope, receive, send)
        leido = 0

        async def recibir():
            nonlocal leido
            mensaje = await receive()
            leido += len(mensaje.get("body", b""))
            if leido > MAX_BYTES_PETICION:
                return {"type": "http.disconnect"}
            return mensaje

        await self.app(scope, recibir, send)


@app.middleware("http")
async def agregar_cabeceras_seguridad(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if not _es_origen_valido(request):
            return JSONResponse(
                {"detail": "Origen de petición no autorizado (CSRF)"}, status_code=403
            )
    response = await call_next(request)
    if request.cookies.get("access_token") and not request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(self), microphone=(self)"
    if security.es_entorno_seguro(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

app.add_middleware(LimiteCuerpo)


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

@app.get("/sw.js")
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


def _sincronizar_enums() -> None:
    """Agrega a PostgreSQL los valores de enum que le falten a una base antigua."""
    columnas = (
        models.Usuario.__table__.c.rol,
        models.Producto.__table__.c.categoria,
        models.HistorialVenta.__table__.c.estado_venta,
        models.AnuncioMercado.__table__.c.categoria,
    )
    with database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
        for columna in columnas:
            tipo = columna.type.name
            if not con.execute(text("SELECT 1 FROM pg_type WHERE typname = :t"), {"t": tipo}).first():
                continue
            for valor in columna.type.enums:
                seguro = valor.replace("'", "''")
                con.execute(text(f"ALTER TYPE {tipo} ADD VALUE IF NOT EXISTS '{seguro}'"))


def _normalizar_categorias_mercado(conn) -> None:
    """Anuncios heredados: nombre interno -> etiqueta; cualquier otro valor -> 'Otros'."""
    tipo = conn.execute(text(
        "SELECT udt_name FROM information_schema.columns WHERE table_schema = current_schema() "
        "AND table_name = 'anuncios_mercado' AND column_name = 'categoria'"
    )).scalar()
    casos = " ".join(f"WHEN '{c.name}' THEN '{c.value}'" for c in models.CategoriaMercadoEnum)
    validos = ", ".join(f"'{c.value}'" for c in models.CategoriaMercadoEnum)
    nuevo = f"CASE categoria::text {casos} ELSE 'Otros' END"
    if tipo == "categoriamercadoenum":
        nuevo = f"CAST({nuevo} AS categoriamercadoenum)"
    conn.execute(text(f"UPDATE anuncios_mercado SET categoria = {nuevo} WHERE categoria::text NOT IN ({validos})"))


@app.on_event("startup")
def on_startup():
    import seed

    models.Base.metadata.create_all(bind=database.engine)
    _sincronizar_enums()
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
                "UPDATE recepciones_taller SET token_qr = 'ASM-' || UPPER(SUBSTRING(MD5(id::text || folio || random()::text), 1, 16)) "
                "WHERE token_qr IS NULL OR token_qr = '';"
            )
        )
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_recepciones_token_qr ON recepciones_taller (token_qr);"))
        conn.execute(
            text(
                "ALTER TABLE solicitudes_urgentes "
                "ADD COLUMN IF NOT EXISTS titulo VARCHAR(180) NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS vehiculo VARCHAR(180) NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS detalles VARCHAR(1000) NULL, "
                "ADD COLUMN IF NOT EXISTS zona_cancun VARCHAR(120) NOT NULL DEFAULT 'Cancún', "
                "ADD COLUMN IF NOT EXISTS url_imagen TEXT NULL, "
                "ADD COLUMN IF NOT EXISTS resuelto BOOLEAN NOT NULL DEFAULT FALSE, "
                "ADD COLUMN IF NOT EXISTS fecha TIMESTAMPTZ NOT NULL DEFAULT NOW();"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE anuncios_mercado "
                "ADD COLUMN IF NOT EXISTS zona_cancun VARCHAR(120) NOT NULL DEFAULT 'Cancún Centro', "
                "ADD COLUMN IF NOT EXISTS url_imagen TEXT NULL, "
                "ADD COLUMN IF NOT EXISTS mostrar_whatsapp BOOLEAN NOT NULL DEFAULT TRUE, "
                "ADD COLUMN IF NOT EXISTS es_subasta BOOLEAN NOT NULL DEFAULT FALSE, "
                "ADD COLUMN IF NOT EXISTS subasta_fin TIMESTAMPTZ NULL, "
                "ADD COLUMN IF NOT EXISTS puja_actual NUMERIC(12,2) NULL;"
            )
        )  
        conn.execute(
            text(
                "ALTER TABLE respuestas_urgentes "
                "ADD COLUMN IF NOT EXISTS mensaje VARCHAR(500) NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS precio_ofrecido NUMERIC(12,2) NULL, "
                "ADD COLUMN IF NOT EXISTS fecha TIMESTAMPTZ NOT NULL DEFAULT NOW();"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE diagnosticos_foro "
                "ADD COLUMN IF NOT EXISTS solucionado BOOLEAN NOT NULL DEFAULT FALSE, "
                "ADD COLUMN IF NOT EXISTS fecha TIMESTAMPTZ NOT NULL DEFAULT NOW();"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE comentarios_diagnostico "
                "ADD COLUMN IF NOT EXISTS fecha TIMESTAMPTZ NOT NULL DEFAULT NOW();"
            )
        )        
    with database.engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_mensajes_destino_leido ON mensajes_mercado (destinatario_id, leido);"))
        largo = conn.execute(text(
            "SELECT character_maximum_length FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'productos' AND column_name = 'compatibilidad'"
        )).scalar()
        if largo and largo < 1500:
            conn.execute(text("ALTER TABLE productos ALTER COLUMN compatibilidad TYPE VARCHAR(1500);"))
        conn.execute(text(
            "DO $$ BEGIN ALTER TABLE movimientos_caja ADD CONSTRAINT ck_caja_monto_positivo "
            "CHECK (monto > 0) NOT VALID; EXCEPTION WHEN duplicate_object THEN NULL; END $$;"
        ))
    limite = ahora_utc() - timedelta(days=90)
    with database.engine.begin() as conn:
        _normalizar_categorias_mercado(conn)
    db = database.SessionLocal()
    try:
        db.query(models.SesionActiva).filter(models.SesionActiva.ultimo_latido < limite).delete(synchronize_session=False)
        db.query(models.BusquedaLog).filter(models.BusquedaLog.fecha < limite).delete(synchronize_session=False)
        db.commit()
        seed.seed_database(db)
    finally:
        db.close()
        

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

templates = Jinja2Templates(directory="templates")
templates.env.filters["tel_mx"] = utils.normalizar_telefono_mx

@app.get("/api/vehiculos.json")
def obtener_catalogo_vehiculos():
    import seed

    return JSONResponse(
        content={"vehiculos": seed.DICCIONARIO_VEHICULOS, "rangos": seed.RANGOS_MODELOS_MX},
        headers={"Cache-Control": "public, max-age=86400"},
    )
async def enviar_alerta_whatsapp_task(telefono: str, producto_id: int, nombre_pieza: str):
    log.info(f"Afiliado ({telefono}): Refacción #{producto_id} ({nombre_pieza}) vendida.")

def resumen_caja_dia(db: Session, desde: datetime, hasta: datetime) -> dict:
    """Ventas completadas + ingresos - egresos del día, por método de pago."""
    saldos = {"Efectivo": Decimal("0.00"), "Transferencia": Decimal("0.00")}
    ventas = Decimal("0.00")

    def clave(metodo: str | None) -> str:
        return "Transferencia" if (metodo or "").startswith("Transferencia") else "Efectivo"

    H = models.HistorialVenta
    for metodo, total in (
        db.query(H.metodo_pago, func.sum(H.precio_venta_publico))
        .filter(H.estado_venta == models.EstadoVentaEnum.Completada, H.fecha_venta >= desde, H.fecha_venta < hasta)
        .group_by(H.metodo_pago)
    ):
        saldos[clave(metodo)] += a_decimal(total)
        ventas += a_decimal(total)

    C = models.MovimientoCaja
    movimientos = db.query(C).filter(C.fecha >= desde, C.fecha < hasta).order_by(C.id.desc()).all()
    for m in movimientos:
        saldos[clave(m.metodo)] += a_decimal(m.monto) * (1 if m.tipo == "Ingreso" else -1)

    return {
        "ventas": float(ventas),
        "efectivo": float(saldos["Efectivo"]),
        "transferencia": float(saldos["Transferencia"]),
        "total": float(saldos["Efectivo"] + saldos["Transferencia"]),
        "movimientos": [
            {"tipo": m.tipo, "concepto": m.concepto, "monto": float(m.monto), "metodo": m.metodo,
             "hora": formatear_cancun(m.fecha, "%H:%M")}
            for m in movimientos
        ],
    }


def _pagina(request: Request, nombre: str) -> int:
    valor = request.query_params.get(nombre, "1")
    return min(int(valor), 10000) if valor.isdecimal() and int(valor) > 0 else 1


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
    liberados = (
        db.query(models.Producto)
        .filter(models.Producto.apartado_hasta < ahora)
        .update({"apartado_hasta": None, "apartado_por_id": None}, synchronize_session=False)
    )
    if liberados:
        db.commit()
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
        consulta_bit = db.query(models.BitacoraAuditoria)
        bit_q = request.query_params.get("bit_q", "").strip()[:80]
        if bit_q:
            consulta_bit = consulta_bit.filter(models.BitacoraAuditoria.accion_realizada.icontains(bit_q, autoescape=True))
        regs_bitacora = (
            consulta_bit.order_by(models.BitacoraAuditoria.id.desc())
            .offset((_pagina(request, "bit_p") - 1) * 100)
            .limit(101)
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
    hay_mas_bitacora = len(regs_bitacora) > 100
    if es_admin:
        for b in regs_bitacora[:100]:
            u_b = usuarios_map.get(b.usuario_id)
            bitacora_lista.append({
                "id": b.id,
                "usuario": u_b.nombre if u_b else "Sistema",
                "accion": b.accion_realizada,
                "fecha": formatear_cancun(b.fecha_hora),
            })
        procedencias = (
            db.query(models.BitacoraAuditoria.accion_realizada)
            .filter(models.BitacoraAuditoria.accion_realizada.startswith("[PROCEDENCIA #"))
            .order_by(models.BitacoraAuditoria.id.desc())
        )
        for (accion,) in procedencias:
            hallado = re.match(r"\[PROCEDENCIA #(\d+)\](.*)", accion, re.S)
            if hallado and int(hallado.group(1)) not in procedencias_map:
                nota_p, url_p = (hallado.group(2).split("| URL:", 1) + [""])[:2]
                procedencias_map[int(hallado.group(1))] = {"nota": nota_p.strip(), "url": url_p.strip()}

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
            else utils.precio_taller(precio_publico, costo_dueno)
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
            precio_final = costo_dueno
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
            "precio_taller_fijo": float(prod.precio_taller) if es_admin and prod.precio_taller is not None else None,
            "ubicacion_fisica": prod.ubicacion_fisica
            if es_operador or (usuario and usuario.rol.value == "Almacen")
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
            pujas_ordenadas = sorted(a.pujas, key=lambda x: (-x.monto, x.id))[:5]
            for pj in pujas_ordenadas:
                u_pj = usuarios_map.get(pj.usuario_id)
                historial_pujas.append({
                    "usuario_id": pj.usuario_id,
                    "nombre": u_pj.nombre if u_pj else "Postor",
                    "monto": float(a_decimal(pj.monto)),
                    "strikes": strikes_map.get(pj.usuario_id, 0),
                    "hora": formatear_cancun(pj.fecha_puja, "%d/%m %H:%M"),
                })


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
            "historial_pujas": historial_pujas,
            "usuario_id": a.usuario_id,
            "mostrar_whatsapp": bool(a.mostrar_whatsapp),
            "autor_nombre": autor.nombre if autor else "Usuario Cancún",
            "autor_rol": rol_autor,
            "fecha": formatear_cancun(a.fecha_publicacion, "%d/%m/%Y"),
        })
    liquidaciones_pendientes = {}
    ventas_detalle = []
    ventas_pendientes = []
    mis_ventas_socio = []
    resumen_caja_hoy = {}
    mi_saldo = mi_cobrado = 0.0
    hay_mas_ventas = False

    if es_operador:
        H, P = models.HistorialVenta, models.Producto
        base = db.query(H).join(P, P.id == H.producto_id).options(selectinload(H.producto))
        consulta_ventas = base
        if not es_admin:
            consulta_ventas = base.filter(or_(P.dueno_id == usuario.id, H.vendedor_id == usuario.id))
        ven_q = request.query_params.get("ven_q", "").strip()[:80]
        if ven_q:
            consulta_ventas = consulta_ventas.filter(P.nombre_refaccion.icontains(ven_q, autoescape=True))
        ultimas_ventas = (
            consulta_ventas.order_by(H.id.desc())
            .offset((_pagina(request, "ven_p") - 1) * 80)
            .limit(81)
            .all()
        )
        hay_mas_ventas = len(ultimas_ventas) > 80
        ultimas_ventas = ultimas_ventas[:80]
        pendientes_confirmar = (
            base.filter(H.estado_venta == models.EstadoVentaEnum.Pendiente).order_by(H.id.desc()).all()
            if es_admin
            else []
        )

        propias = [P.dueno_id == usuario.id]
        mi_saldo = float(a_decimal(
            db.query(func.sum(H.saldo_por_cobrar)).join(P, P.id == H.producto_id)
            .filter(*propias, H.liquidado_al_dueno.is_(False), H.estado_venta.in_([
                models.EstadoVentaEnum.Completada,
                models.EstadoVentaEnum.Devuelta,
                models.EstadoVentaEnum.Cancelada_Devuelta,
            ])).scalar()
        ))
        mi_cobrado = float(a_decimal(
            db.query(func.sum(H.precio_costo_dueno)).join(P, P.id == H.producto_id)
            .filter(*propias, H.liquidado_al_dueno.is_(True), H.estado_venta == models.EstadoVentaEnum.Completada)
            .scalar()
        ))

        ids_extra_ventas = set()
        for v in ultimas_ventas + pendientes_confirmar:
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

            resumen_caja_hoy = resumen_caja_dia(db, inicio_dia_utc, fin_dia_utc)

            pendientes_raw = (
                db.query(models.HistorialVenta)
                .options(selectinload(models.HistorialVenta.producto))
                .filter(
                    models.HistorialVenta.liquidado_al_dueno == False,
                    models.HistorialVenta.saldo_por_cobrar != 0,
                    models.HistorialVenta.estado_venta.in_([models.EstadoVentaEnum.Completada, models.EstadoVentaEnum.Cancelada_Devuelta, models.EstadoVentaEnum.Devuelta]),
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

        def detalle_venta(v):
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
            return item_venta

        for v in ultimas_ventas:
            item = detalle_venta(v)
            (ventas_detalle if es_admin else mis_ventas_socio).append(item)
        ventas_pendientes = [detalle_venta(v) for v in pendientes_confirmar]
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
                "proximo_servicio_fecha": rec.proximo_servicio_fecha or "",
                "fecha": formatear_cancun(rec.fecha_recepcion),
                "cotizacion_json": rec.cotizacion_json or "",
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
            "liquidaciones": liquidaciones_pendientes,
            "ventas_detalle": ventas_detalle,
            "ventas_pendientes": ventas_pendientes,
            "mis_ventas_socio": mis_ventas_socio,
            "resumen_caja_hoy": resumen_caja_hoy,
            "mi_saldo": mi_saldo,
            "mi_cobrado": mi_cobrado,
            "hay_mas_ventas": hay_mas_ventas,
            "hay_mas_bitacora": hay_mas_bitacora,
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
            "js_version": int(os.path.getmtime("static/js/mostrador.js")),
            "csrf_token": security.generar_token_csrf(str(usuario.id) if usuario else "anon"),
        },
    )
    
def _variantes_telefono(texto: str) -> list[str]:
    digitos = re.sub(r"\D", "", texto)
    if len(digitos) < 10:
        return [texto.strip()]
    normal = utils.normalizar_telefono_mx(digitos)
    return list({texto.strip(), digitos, normal, f"+{normal}", digitos[-10:]})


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
            | (models.Usuario.telefono_celular.in_(_variantes_telefono(usuario)))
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
    tel_limpio = utils.normalizar_telefono_mx(telefono_celular)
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
    response.headers["Clear-Site-Data"] = '"cache", "storage"'
    return response
@app.post("/usuarios/aprobar/{user_id}", dependencies=[Depends(security.exigir_csrf)])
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
    if nuevo_rol in ["Vendedor", "Mecanico", "Administrador", "Publico_General", "Almacen", "Supervisor"]:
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

@app.post("/usuarios/activar-plan/{user_id}", dependencies=[Depends(security.exigir_csrf)])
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
        if user_target.rol not in (models.RolEnum.Administrador, models.RolEnum.Vendedor):
            user_target.rol = models.RolEnum.Publico_General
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

@app.post("/usuarios/reset-password/{user_id}", dependencies=[Depends(security.exigir_csrf)])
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


@app.post("/auth/cambiar-clave", dependencies=[Depends(security.exigir_csrf)])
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


@app.post("/usuarios/quitar-strikes/{user_id}", dependencies=[Depends(security.exigir_csrf)])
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
def _compatibilidad(valor: str | None) -> str | None:
    limpio = (valor or "").strip()
    if len(limpio) > 1500:
        raise HTTPException(status_code=422, detail="Demasiados vehículos compatibles; quita algunos.")
    return limpio or None


@app.post("/productos/crear", dependencies=[Depends(security.exigir_csrf)])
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
        compatibilidad=_compatibilidad(compatibilidad),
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

    for u_img in utils.subir_fotos_paralelo(url_imagen, "piezas", 6):
        db.add(models.ImagenesPieza(producto_id=nuevo_prod.id, url_imagen=u_img))
    url_doc = utils.subir_archivo_a_storage(procedencia_archivo, "procedencia") if procedencia_archivo else ""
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
@app.post("/productos/editar/{prod_id}", dependencies=[Depends(security.exigir_csrf)])
def editar_producto(
    prod_id: int,
    background_tasks: BackgroundTasks,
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
    prod.compatibilidad = _compatibilidad(compatibilidad)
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
    prod.precio_taller = a_decimal(precio_taller) if precio_taller.strip() else None

    if fotos_eliminar:
        ids_borrar = [int(x) for x in fotos_eliminar.split(",") if x.strip().isdigit()]
        if ids_borrar:
            sobrantes = db.query(models.ImagenesPieza).filter(
                models.ImagenesPieza.producto_id == prod.id,
                models.ImagenesPieza.id.in_(ids_borrar),
            )
            for img in sobrantes:
                background_tasks.add_task(utils.eliminar_archivo_storage, img.url_imagen)
            sobrantes.delete(synchronize_session=False)
            cambios.append(f"{len(ids_borrar)} foto(s) eliminada(s)")
    if nuevas_fotos:
        for u_img in utils.subir_fotos_paralelo(nuevas_fotos, "piezas", 6):
            db.add(models.ImagenesPieza(producto_id=prod.id, url_imagen=u_img))
        cambios.append("Fotos nuevas agregadas")
    url_doc = utils.subir_archivo_a_storage(procedencia_archivo, "procedencia") if procedencia_archivo else ""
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


@app.post("/productos/eliminar/{prod_id}", dependencies=[Depends(security.exigir_csrf)])
def eliminar_producto_admin(
    prod_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    prod = db.query(models.Producto).filter(models.Producto.id == prod_id).with_for_update().first()
    if prod:
        nombre_p = prod.nombre_refaccion
        if db.query(models.HistorialVenta).filter(models.HistorialVenta.producto_id == prod.id).first():
            prod.cantidad_disponible = 0
        else:
            for img in prod.imagenes:
                background_tasks.add_task(utils.eliminar_archivo_storage, img.url_imagen)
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
@app.post("/productos/apartar/{prod_id}", dependencies=[Depends(security.exigir_csrf)])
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


@app.post("/productos/vender/{prod_id}", dependencies=[Depends(security.exigir_csrf)])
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

    if not es_admin_v and prod.dueno_id == vendedor.id:
        db.rollback()
        return RedirectResponse(
            url="/mostrador?error=" + urllib.parse.quote("No puedes vender tu propia pieza. Solicita al Administrador el retiro de mercancía."),
            status_code=303,
        )
    if not es_admin_v:
        precio_final = costo_dueno
    elif tipo_cliente == "Taller":
        precio_final = (
            a_decimal(prod.precio_taller)
            if prod.precio_taller is not None
            else utils.precio_taller(precio_pub, costo_dueno)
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
        metodo_pago="Transferencia" if metodo_pago == "Transferencia" else "Efectivo",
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
@app.post("/ventas/confirmar/{venta_id}", dependencies=[Depends(security.exigir_csrf)])
def confirmar_venta_pendiente(
    venta_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador", "Supervisor"])),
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


@app.post("/ventas/rechazar/{venta_id}", dependencies=[Depends(security.exigir_csrf)])
def rechazar_venta_pendiente(
    venta_id: int,
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador", "Supervisor"])),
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
    venta.estado_venta = models.EstadoVentaEnum.Cancelada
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


@app.post("/ventas/devolver/{venta_id}", dependencies=[Depends(security.exigir_csrf)])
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
    venta.estado_venta = models.EstadoVentaEnum.Devuelta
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
@app.post("/liquidaciones/procesar/{dueno_id}", dependencies=[Depends(security.exigir_csrf)])
def procesar_liquidacion(
    dueno_id: int,
    ids_ventas: str = Form(""),
    metodo: str = Form("Efectivo"),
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
                [models.EstadoVentaEnum.Completada, models.EstadoVentaEnum.Cancelada_Devuelta, models.EstadoVentaEnum.Devuelta]
            ),
        )
        .order_by(models.HistorialVenta.id.asc())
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
    if saldo_neto > 0:
        db.add(models.MovimientoCaja(
            usuario_id=admin.id, tipo="Egreso", monto=saldo_neto,
            concepto=f"Liquidación corte socio {dueno.nombre if dueno else dueno_id}"[:250],
            metodo="Transferencia" if metodo.strip().lower() == "transferencia" else "Efectivo",
        ))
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
    ve_bodega = rol_op in ("Administrador", "Vendedor")
    query = db.query(models.Producto).filter(models.Producto.cantidad_disponible > 0)

    if not ve_bodega or dueno_id == "mio":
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
        ws.append([utils.limpiar_celda_excel(valor) for valor in (
            p.id,
            cat_txt,
            p.nombre_refaccion,
            p.marca,
            p.modelo,
            p.ano_grupo,
            p.cantidad_disponible,
            p.ubicacion_fisica,
            usuarios_map.get(p.dueno_id, "Bodega"),
            float(a_decimal(p.precio_real)) if ve_bodega else 0,
            float(a_decimal(p.precio_sugerido)),
        )])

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
    ve_bodega = rol_op in ("Administrador", "Vendedor")
    query = db.query(models.Producto).filter(models.Producto.cantidad_disponible > 0)

    titulo_dueno = "Inventario General"
    if not ve_bodega or dueno_id == "mio":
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

@app.post("/taller/guardar-perfil", dependencies=[Depends(security.exigir_csrf)])
def guardar_perfil_taller(
    nombre_taller: str = Form(...),
    colonia_region: str = Form(...),
    especialidad: str = Form("Mecánica General"),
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

    url_logo = utils.subir_archivo_a_storage(logo_taller, "talleres") if logo_taller else None
    margen_dec = utils.MARGEN_TALLER_PCT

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


@app.post("/taller/verificar-pin", dependencies=[Depends(security.exigir_csrf_json)])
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
        
@app.post("/auth/foto-perfil", dependencies=[Depends(security.exigir_csrf)])
def actualizar_foto_perfil(
    background_tasks: BackgroundTasks,
    foto_perfil: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(
            url="/mostrador?error=Inicia+sesion", status_code=status.HTTP_303_SEE_OTHER
        )
    url_foto = utils.subir_archivo_a_storage(foto_perfil, "perfiles")
    if url_foto:
        anterior, u.foto_perfil = u.foto_perfil, url_foto
        db.commit()
        if anterior and anterior != url_foto:
            background_tasks.add_task(utils.eliminar_archivo_storage, anterior)
    return RedirectResponse(
        url="/mostrador?msg=Foto+de+perfil+actualizada", status_code=status.HTTP_303_SEE_OTHER
    )


@app.post("/garaje/agregar", dependencies=[Depends(security.exigir_csrf)])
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


@app.post("/garaje/eliminar/{garaje_id}", dependencies=[Depends(security.exigir_csrf)])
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


def _fotos_de_anuncio(anuncio: models.AnuncioMercado) -> list[str]:
    valor = anuncio.url_imagen
    if not valor:
        return []
    try:
        return json.loads(valor) if valor.startswith("[") else [valor]
    except ValueError:
        return [valor]


def _subasta_con_pujas(anuncio: models.AnuncioMercado, rol: str) -> bool:
    return bool(anuncio.es_subasta and anuncio.pujas and rol != "Administrador")


ERROR_SUBASTA_ACTIVA = "/mostrador?tab=mercado&error=Una+subasta+con+pujas+no+se+puede+editar+ni+eliminar"


@app.get("/mercado/contacto/{anuncio_id}")
def contacto_anuncio(
    anuncio_id: int,
    tipo: str = "autor",
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
    _=security.limitar("contacto", 20),
):
    if not u:
        raise HTTPException(status_code=401, detail="Inicia sesión")
    a = db.get(models.AnuncioMercado, anuncio_id)
    if not a:
        raise HTTPException(status_code=404, detail="Anuncio no encontrado")
    if tipo == "ganador":
        permitido = a.ganador_id and (u.id == a.usuario_id or u.rol == models.RolEnum.Administrador)
        destino = a.ganador_id if permitido else None
    else:
        destino = a.usuario_id if a.mostrar_whatsapp else None
    persona = db.get(models.Usuario, destino) if destino else None
    if not persona:
        raise HTTPException(status_code=403, detail="Contacto no disponible")
    return {"telefono": utils.normalizar_telefono_mx(persona.telefono_celular)}


@app.post("/mercado/publicar", dependencies=[Depends(security.exigir_csrf)])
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
    urls_subidas = utils.subir_fotos_paralelo(url_imagen, "mercado", 10)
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
@app.post("/mercado/pujar/{anuncio_id}", dependencies=[Depends(security.exigir_csrf)])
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


@app.post("/mercado/subasta-incumplida/{anuncio_id}", dependencies=[Depends(security.exigir_csrf)])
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
            .order_by(models.PujaSubasta.monto.desc(), models.PujaSubasta.id.asc())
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
@app.post("/mercado/editar/{anuncio_id}", dependencies=[Depends(security.exigir_csrf)])
def editar_anuncio_mercado(
    anuncio_id: int,
    background_tasks: BackgroundTasks,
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
    if anuncio and anuncio.usuario_id == u.id and _subasta_con_pujas(anuncio, rol_u):
        return RedirectResponse(url=ERROR_SUBASTA_ACTIVA, status_code=status.HTTP_303_SEE_OTHER)
    if anuncio and (anuncio.usuario_id == u.id or rol_u == "Administrador"):
        anuncio.titulo = titulo.strip()[:160]
        anuncio.categoria = categoria
        anuncio.precio = max(Decimal("0.00"), a_decimal(precio))
        anuncio.zona_cancun = zona_cancun.strip()[:120]
        anuncio.descripcion = descripcion.strip()[:2000]
        if nuevas_fotos:
            urls_nuevas = utils.subir_fotos_paralelo(nuevas_fotos, "mercado", 10)
            if urls_nuevas:
                actuales = _fotos_de_anuncio(anuncio)
                finales = urls_nuevas if reemplazar_fotos == "si" else (actuales + urls_nuevas)[:10]
                for url in set(actuales + urls_nuevas) - set(finales):
                    background_tasks.add_task(utils.eliminar_archivo_storage, url)
                anuncio.url_imagen = json.dumps(finales)
        db.commit()
    return RedirectResponse(
        url="/mostrador?tab=mercado&msg=Publicación+actualizada",
        status_code=status.HTTP_303_SEE_OTHER,
    )

@app.post("/mercado/vendido/{anuncio_id}", dependencies=[Depends(security.exigir_csrf)])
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

@app.post("/mercado/eliminar/{anuncio_id}", dependencies=[Depends(security.exigir_csrf)])
def eliminar_anuncio_mercado(
    anuncio_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    if not u:
        return RedirectResponse(url="/mostrador?tab=mercado", status_code=status.HTTP_303_SEE_OTHER)
    rol_u = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    anuncio = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
    if anuncio and anuncio.usuario_id == u.id and _subasta_con_pujas(anuncio, rol_u):
        return RedirectResponse(url=ERROR_SUBASTA_ACTIVA, status_code=status.HTTP_303_SEE_OTHER)
    if anuncio and (anuncio.usuario_id == u.id or rol_u == "Administrador"):
        for url in _fotos_de_anuncio(anuncio):
            background_tasks.add_task(utils.eliminar_archivo_storage, url)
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


@app.post("/mercado/mensajes/enviar", dependencies=[Depends(security.exigir_csrf_json), security.limitar("mensajes", 30)])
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

@app.post("/urgente/crear", dependencies=[Depends(security.exigir_csrf), security.limitar("urgente", 5)])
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
    url_foto = utils.subir_archivo_a_storage(url_imagen, "urgentes") if url_imagen else None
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

@app.post("/urgente/responder/{sol_id}", dependencies=[Depends(security.exigir_csrf)])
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
    if sol and sol.usuario_id == u.id:
        return RedirectResponse(
            url="/mostrador?tab=mercado&sub=busco&error=No+puedes+responder+tu+propia+solicitud",
            status_code=status.HTTP_303_SEE_OTHER,
        )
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


@app.post("/urgente/cerrar/{sol_id}", dependencies=[Depends(security.exigir_csrf)])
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
@app.post("/diagnostico/crear", dependencies=[Depends(security.exigir_csrf), security.limitar("diagnostico", 5)])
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


@app.post("/diagnostico/comentar/{foro_id}", dependencies=[Depends(security.exigir_csrf)])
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


@app.post("/diagnostico/solucionado/{foro_id}", dependencies=[Depends(security.exigir_csrf)])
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

@app.post("/diagnostico/eliminar/{foro_id}", dependencies=[Depends(security.exigir_csrf)])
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
@app.get("/health/metrics")
def metricas_salud(
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    return metricas_sistema(db, database.engine)


@app.post("/api/analytics/ping")
def analytics_ping_actividad(
    data: dict,
    db: Session = Depends(database.get_db),
    u: models.Usuario | None = Depends(security.obtener_usuario_actual),
):
    metricas_sistema(db, database.engine)
    if not isinstance(data, dict):
        return JSONResponse({"ok": False}, status_code=400)
    token = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("token", "")))[:80]
    vista = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("vista", "inicio")))[:40] or "inicio"
    if len(token) < 8:
        return JSONResponse({"ok": False}, status_code=400)

    ahora = ahora_utc()
    rol_str = (u.rol.value if hasattr(u.rol, "value") else str(u.rol)) if u else "Publico"
    sesion = db.query(models.SesionActiva).filter(models.SesionActiva.session_token == token).first()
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
    rol_str = (u.rol.value if hasattr(u.rol, "value") else str(u.rol)) if u else "Publico"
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
