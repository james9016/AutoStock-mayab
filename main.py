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
from sqlalchemy import func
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
         
        solicitudes_ids = []
        if es_admin:
            regs = db.query(models.BitacoraAuditoria).filter(
                models.BitacoraAuditoria.accion_realizada == "SOLICITUD_VERIFICACION_ESPECIAL"
            ).all()
            solicitudes_ids = [r.usuario_id for r in regs]

        anuncios_raw = db.query(models.AnuncioMercado).order_by(models.AnuncioMercado.id.desc()).limit(60).all()
        anuncios_mercado = []
        for a in anuncios_raw:
            autor = usuarios_map.get(a.usuario_id)
            ganador = usuarios_map.get(a.ganador_id) if a.ganador_id else None
            cat_texto = a.categoria.value if hasattr(a.categoria, "value") else str(a.categoria)
            rol_autor = (autor.rol.value if hasattr(autor.rol, "value") else str(autor.rol)) if autor else "Publico_General"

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
                        "monto": float(pj.monto),
                        "strikes": strikes_map.get(pj.usuario_id, 0),
                        "hora": formatear_cancun(pj.fecha_puja, "%d/%m %H:%M")
                    })

            puede_ver_tel_ganador = bool(ganador and usuario and (usuario.id == a.usuario_id or es_admin))
            puede_ver_tel_autor = bool(autor and usuario and a.mostrar_whatsapp)

            anuncios_mercado.append({
                "id": a.id,
                "titulo": a.titulo,
                "categoria": cat_texto,
                "precio": float(a.precio or 0),
                "imagenes": fotos_anuncio,
                "descripcion": a.descripcion,
                "zona_cancun": a.zona_cancun,
                "vendido": bool(a.vendido),
                "es_subasta": bool(a.es_subasta),
                "subasta_fin": fin_sub.isoformat() if fin_sub else None,
                "subasta_expirada": subasta_expirada,
                "puja_actual": float(a.puja_actual or a.precio or 0),
                "ganador_id": a.ganador_id,
                "ganador_nombre": ganador.nombre if ganador else None,
                "ganador_telefono": ganador.telefono_celular if puede_ver_tel_ganador else "",
                "historial_pujas": historial_pujas,
                "usuario_id": a.usuario_id,
                "mostrar_whatsapp": bool(a.mostrar_whatsapp),
                "autor_nombre": autor.nombre if autor else "Usuario Cancún",
                "autor_telefono": autor.telefono_celular if puede_ver_tel_autor else "",
                "autor_rol": rol_autor,
                "fecha": formatear_cancun(a.fecha_publicacion, "%d/%m/%Y")
            })

        liquidaciones_pendientes = {}
        ventas_detalle = []
        ventas_pendientes = []
        mis_ventas_socio = []
        resumen_caja_hoy = {"efectivo": 0.0, "transferencia": 0.0, "total": 0.0}
        hoy_cancun_str = ahora.astimezone(TZ_CANCUN).strftime("%d/%m/%Y")

        if es_operador:
            prods_todos_map = {p.id: p for p in db.query(models.Producto).all()}

            if es_admin:
                pendientes_raw = db.query(models.HistorialVenta).filter(
                    models.HistorialVenta.liquidado_al_dueno == False,
                    models.HistorialVenta.estado_venta == models.EstadoVentaEnum.Completada
                ).all()
                for v in pendientes_raw:
                    prod = prods_todos_map.get(v.producto_id)
                    dueno = usuarios_map.get(prod.dueno_id) if prod else None
                    if prod and dueno:
                        if dueno.id not in liquidaciones_pendientes:
                            liquidaciones_pendientes[dueno.id] = {"dueno": dueno.nombre, "saldo": 0.0, "items": []}
                        liquidaciones_pendientes[dueno.id]["saldo"] += float(v.saldo_por_cobrar or 0)
                        liquidaciones_pendientes[dueno.id]["items"].append(v.id)
            
            ultimas_ventas = db.query(models.HistorialVenta).order_by(models.HistorialVenta.id.desc()).limit(80).all()
            for v in ultimas_ventas:
                prod = prods_todos_map.get(v.producto_id)
                vendedor = usuarios_map.get(v.vendedor_id)
                dueno = usuarios_map.get(prod.dueno_id) if prod else None
                estado_val = v.estado_venta.value if hasattr(v.estado_venta, "value") else str(v.estado_venta)
                fecha_str = formatear_cancun(v.fecha_venta)

                if es_admin and estado_val == "Completada" and fecha_str.startswith(hoy_cancun_str):
                    resumen_caja_hoy["total"] += float(v.precio_venta_publico or 0)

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
                    "precio_venta": float(v.precio_venta_publico or 0),
                    "costo_dueno": float(v.precio_costo_dueno or 0),
                    "saldo_por_cobrar": float(v.saldo_por_cobrar or 0),
                    "estado": estado_val,
                    "fecha": fecha_str,
                    "liquidado": bool(v.liquidado_al_dueno)
                }
                if es_admin:
                    ventas_detalle.append(item_venta)
                    if estado_val == "Pendiente":
                        ventas_pendientes.append(item_venta)
                if usuario and ((prod and prod.dueno_id == usuario.id) or v.vendedor_id == usuario.id):
                    mis_ventas_socio.append(item_venta)

        mi_garaje = db.query(models.GarajeUsuario).filter(models.GarajeUsuario.usuario_id == usuario.id).all() if usuario else []
        mi_taller = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == usuario.id).first() if usuario else None

        talleres_directorio = []
        for t in db.query(models.PerfilTaller).all():
            u_taller = usuarios_map.get(t.usuario_id)
            if u_taller:
                talleres_directorio.append({
                    "id": t.id, "nombre_taller": t.nombre_taller, "colonia_region": t.colonia_region,
                    "especialidad": t.especialidad, "telefono": u_taller.telefono_celular if usuario else "",
                    "encargado": u_taller.nombre
                })

        solicitudes_raw = db.query(models.SolicitudUrgente).order_by(models.SolicitudUrgente.id.desc()).limit(40).all()
        solicitudes_urgentes = []
        for s in solicitudes_raw:
            u_sol = usuarios_map.get(s.usuario_id)
            resps = [{"id": r.id, "autor": usuarios_map[r.usuario_id].nombre if r.usuario_id in usuarios_map else "Usuario",
                      "telefono": (usuarios_map[r.usuario_id].telefono_celular if (r.usuario_id in usuarios_map and usuario) else ""),
                      "mensaje": r.mensaje, "precio_ofrecido": r.precio_ofrecido} for r in s.respuestas]
            solicitudes_urgentes.append({
                "id": s.id, "usuario_id": s.usuario_id, "autor": u_sol.nombre if u_sol else "Usuario",
                "titulo": s.titulo, "vehiculo": s.vehiculo, "detalles": s.detalles,
                "zona_cancun": s.zona_cancun, "url_imagen": s.url_imagen,
                "resuelto": bool(s.resuelto), "respuestas": resps
            })

        foros_raw = db.query(models.DiagnosticoForo).order_by(models.DiagnosticoForo.id.desc()).limit(40).all()
        diagnosticos_foro = []
        for f in foros_raw:
            u_foro = usuarios_map.get(f.usuario_id)
            coms = []
            for c in f.comentarios:
                u_com = usuarios_map.get(c.usuario_id)
                rol_com = (u_com.rol.value if hasattr(u_com.rol, "value") else str(u_com.rol)) if u_com else ""
                coms.append({"id": c.id, "autor": u_com.nombre if u_com else "Usuario", "es_mecanico": rol_com in ["Mecanico", "Administrador"], "comentario": c.comentario})
            diagnosticos_foro.append({
                "id": f.id, "usuario_id": f.usuario_id, "autor": u_foro.nombre if u_foro else "Usuario",
                "vehiculo": f.vehiculo, "sintoma": f.sintoma, "descripcion": f.descripcion,
                "solucionado": bool(f.solucionado), "comentarios": coms
            })
            
        og_meta = {
            "title": "AutoStock Mayab - Cancún",
            "description": "Catálogo de refacciones verificadas y mercado automotriz en Cancún, Q. Roo.",
            "image": f"{str(request.base_url).rstrip('/')}/static/logo.png",
            "url": str(request.url)
        }
        pieza_param = request.query_params.get("pieza", "").strip()
        if pieza_param.isdigit():
            p_og = next((item for item in productos_sanitizados if item["id"] == int(pieza_param)), None)
            if p_og:
                auto_txt = "Universal / Multimarca" if p_og["marca"].lower() == "universal" else f"{p_og['marca']} {p_og['modelo']} ({p_og['ano_grupo']})"
                og_meta["title"] = f"#{p_og['id']} {p_og['nombre_refaccion']} - ${p_og['precio_publico_original']:,.0f} MXN"
                og_meta["description"] = f"{auto_txt} • {p_og['condicion']} • AutoStock Mayab Cancún"
                if p_og["imagenes"] and p_og["imagenes"][0].startswith("http"):
                    og_meta["image"] = p_og["imagenes"][0]
        return templates.TemplateResponse("mostrador.html", {
            "request": request, "usuario": usuario, "productos": productos_sanitizados,
            "usuarios": usuarios_admin_lista, "solicitudes_ids": solicitudes_ids,
            "anuncios_mercado": anuncios_mercado, "anuncios_json": json.dumps(anuncios_mercado, ensure_ascii=False),
            "liquidaciones": liquidaciones_pendientes, "ventas_detalle": ventas_detalle,
            "ventas_pendientes": ventas_pendientes,
            "mis_ventas_socio": mis_ventas_socio, "resumen_caja_hoy": resumen_caja_hoy,
            "bitacora": bitacora_lista, "mi_garaje": mi_garaje, "mi_taller": mi_taller,
            "talleres_directorio": talleres_directorio, "solicitudes_urgentes": solicitudes_urgentes,
            "diagnosticos_foro": diagnosticos_foro, "whatsapp_mostrador": WHATSAPP_MOSTRADOR,
            "mis_strikes": strikes_map.get(usuario.id, 0) if usuario else 0,
            "og_meta": og_meta
        })
    finally:
        db.close()
        
@app.post("/auth/login")
def login(request: Request, usuario: str = Form(...), contrasena: str = Form(...)):
    import database, models, security
    db = next(database.get_db())
    try:
        ahora_ts = datetime.now(timezone.utc).timestamp()
        ip_cliente = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "anon")).split(",")[0].strip()
        clave_intento = f"{ip_cliente}:{usuario.strip().lower()}"
        recientes = [t for t in INTENTOS_LOGIN_FALLIDOS.get(clave_intento, []) if ahora_ts - t < 300]
        INTENTOS_LOGIN_FALLIDOS[clave_intento] = recientes
        if len(recientes) >= 5:
            return RedirectResponse(url="/mostrador?error=Demasiados+intentos.+Espera+5+minutos+e+intenta+de+nuevo", status_code=status.HTTP_303_SEE_OTHER)

        identificador = usuario.strip().lstrip("@").lower()
        user = db.query(models.Usuario).filter(
           (func.lower(models.Usuario.usuario) == identificador) | (models.Usuario.telefono_celular == usuario.strip())
        ).first()
        if not user or not security.verificar_password(contrasena.strip(), user.contrasena_hash):
            INTENTOS_LOGIN_FALLIDOS.setdefault(clave_intento, []).append(ahora_ts)
            return RedirectResponse(url="/mostrador?error=Usuario+o+clave+incorrectos", status_code=status.HTTP_303_SEE_OTHER)

        INTENTOS_LOGIN_FALLIDOS.pop(clave_intento, None)
        token = security.crear_token_acceso(data={"sub": user.usuario}, usuario=user)
        response = RedirectResponse(url="/mostrador?msg=Bienvenido+de+nuevo", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(key="access_token", value=f"Bearer {token}", httponly=True, secure=security.es_entorno_seguro(request), samesite="lax", max_age=security.ACCESS_TOKEN_EXPIRE_MINUTES * 60)
        return response
    finally:
        db.close()

@app.post("/auth/registro")
def registrar_usuario_publico(request: Request, nombre: str = Form(...), usuario: str = Form(...), telefono_celular: str = Form(...), contrasena: str = Form(...), solicitar_especial: str = Form(None)):
    import database, models, security
    db = next(database.get_db())
    try:
        user_norm = re.sub(r"[^a-z0-9._-]", "", usuario.strip().lower())
        tel_limpio = re.sub(r"[^\d+]", "", telefono_celular.strip())
        if len(user_norm) < 3:
            return RedirectResponse(url="/mostrador?error=El+usuario+debe+tener+al+menos+3+caracteres", status_code=status.HTTP_303_SEE_OTHER)
        if len(contrasena) < 8:
            return RedirectResponse(url="/mostrador?error=La+contraseña+debe+tener+mínimo+8+caracteres", status_code=status.HTTP_303_SEE_OTHER)
        if len(re.sub(r"\D", "", tel_limpio)) < 10:
            return RedirectResponse(url="/mostrador?error=Ingresa+un+número+celular+válido+a+10+dígitos", status_code=status.HTTP_303_SEE_OTHER)
        if db.query(models.Usuario).filter(models.Usuario.usuario == user_norm).first():
            return RedirectResponse(url="/mostrador?error=Ese+nombre+de+usuario+ya+está+en+uso", status_code=status.HTTP_303_SEE_OTHER)

        nuevo_usuario = models.Usuario(nombre=nombre.strip(), usuario=user_norm, contrasena_hash=security.obtener_password_hash(contrasena), rol=models.RolEnum.Publico_General, telefono_celular=tel_limpio)
        db.add(nuevo_usuario)
        db.commit()
        db.refresh(nuevo_usuario)
        if solicitar_especial == "si":
            db.add(models.BitacoraAuditoria(usuario_id=nuevo_usuario.id, accion_realizada="SOLICITUD_VERIFICACION_ESPECIAL"))
            db.commit()
        token = security.crear_token_acceso(data={"sub": nuevo_usuario.usuario}, usuario=nuevo_usuario)
        response = RedirectResponse(url="/mostrador?msg=Cuenta+creada+exitosamente", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(key="access_token", value=f"Bearer {token}", httponly=True, secure=security.es_entorno_seguro(request), samesite="lax", max_age=security.ACCESS_TOKEN_EXPIRE_MINUTES * 60)
        return response
    finally:
        db.close()

@app.get("/auth/logout")
def logout():
    response = RedirectResponse(url="/mostrador", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie("access_token")
    return response

@app.post("/usuarios/aprobar/{user_id}")
def aprobar_usuario(user_id: int, nuevo_rol: str = Form(...), request: Request = None):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        user_target = db.query(models.Usuario).filter(models.Usuario.id == user_id).first()
        if not user_target:
            return RedirectResponse(url="/mostrador?tab=afiliados&error=Usuario+no+encontrado", status_code=status.HTTP_303_SEE_OTHER)
        if nuevo_rol in ["Vendedor", "Mecanico", "Administrador", "Publico_General"]:
            user_target.rol = getattr(models.RolEnum, nuevo_rol)
        db.query(models.BitacoraAuditoria).filter(models.BitacoraAuditoria.usuario_id == user_target.id, models.BitacoraAuditoria.accion_realizada == "SOLICITUD_VERIFICACION_ESPECIAL").delete()
        db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[ROL] Asignación de rol {nuevo_rol} a @{user_target.usuario}"))
        db.commit()
        return RedirectResponse(url="/mostrador?tab=afiliados&msg=Rol+actualizado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/usuarios/reset-password/{user_id}")
def resetear_password_admin(user_id: int, nueva_clave: str = Form(...), request: Request = None):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        if len(nueva_clave.strip()) < 8:
            return RedirectResponse(url="/mostrador?tab=afiliados&error=La+clave+temporal+debe+tener+mínimo+8+caracteres", status_code=status.HTTP_303_SEE_OTHER)
        user_target = db.query(models.Usuario).filter(models.Usuario.id == user_id).first()
        if user_target:
            user_target.contrasena_hash = security.obtener_password_hash(nueva_clave.strip())
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[SEGURIDAD] Reseteo de contraseña a @{user_target.usuario}"))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=afiliados&msg=Contraseña+temporal+asignada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/auth/cambiar-clave")
def cambiar_clave_propia(request: Request, clave_actual: str = Form(...), nueva_clave: str = Form(...), confirmar_clave: str = Form(...)):
    import database, models, security
    db = next(database.get_db())
    try:
        usuario = security.obtener_usuario_actual(request, db)
        if not usuario:
            return RedirectResponse(url="/mostrador?error=Inicia+sesion+primero", status_code=status.HTTP_303_SEE_OTHER)
        if not security.verificar_password(clave_actual, usuario.contrasena_hash):
            return RedirectResponse(url="/mostrador?error=La+clave+actual+es+incorrecta", status_code=status.HTTP_303_SEE_OTHER)
        nueva_limpia = nueva_clave.strip()
        if len(nueva_limpia) < 8:
            return RedirectResponse(url="/mostrador?error=La+nueva+clave+debe+tener+al+menos+8+caracteres", status_code=status.HTTP_303_SEE_OTHER)
        if nueva_limpia != confirmar_clave.strip():
            return RedirectResponse(url="/mostrador?error=Las+nuevas+claves+no+coinciden", status_code=status.HTTP_303_SEE_OTHER)

        usuario.contrasena_hash = security.obtener_password_hash(nueva_limpia)
        db.add(models.BitacoraAuditoria(usuario_id=usuario.id, accion_realizada=f"[SEGURIDAD] @{usuario.usuario} actualizó su propia contraseña"))
        db.commit()
        nuevo_token = security.crear_token_acceso(data={"sub": usuario.usuario}, usuario=usuario)
        resp = RedirectResponse(url="/mostrador?msg=Clave+actualizada+correctamente", status_code=status.HTTP_303_SEE_OTHER)
        resp.set_cookie(key="access_token", value=f"Bearer {nuevo_token}", httponly=True, secure=security.es_entorno_seguro(request), samesite="lax", max_age=security.ACCESS_TOKEN_EXPIRE_MINUTES * 60)
        return resp
    finally:
        db.close()

@app.post("/usuarios/quitar-strikes/{user_id}")
def quitar_strikes_admin(user_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        db.query(models.BitacoraAuditoria).filter(models.BitacoraAuditoria.usuario_id == user_id, models.BitacoraAuditoria.accion_realizada == "INCUMPLIMIENTO_SUBASTA").delete()
        db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[SUBASTA] Strikes limpiados al usuario #{user_id}"))
        db.commit()
        return RedirectResponse(url="/mostrador?tab=afiliados&msg=Strikes+restablecidos", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()
                                               
@app.post("/productos/crear")
def registrar_producto(request: Request, categoria: str = Form(...), nombre_refaccion: str = Form(...), marca: str = Form(...), modelo: str = Form(...), ano_grupo: str = Form(...), compatibilidad: str = Form(None), condicion: str = Form("Original Usada • Pieza Probada"), cantidad_disponible: int = Form(1), ubicacion_fisica: str = Form(...), dueno_id: int = Form(...), precio_real: float = Form(...), precio_afiliado: str = Form(""), precio_taller: str = Form(""), precio_sugerido: float = Form(...), url_imagen: str = Form(None), procedencia_nota: str = Form(""), procedencia_archivo: str = Form("")):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        if precio_real < 0 or precio_sugerido <= 0 or cantidad_disponible < 1:
            return RedirectResponse(url="/mostrador?error=Verifica+precios+y+cantidad+válidos", status_code=status.HTTP_303_SEE_OTHER)

        val_afil = float(precio_afiliado) if precio_afiliado.strip() else None
        val_tall = float(precio_taller) if precio_taller.strip() else None

        nuevo_prod = models.Producto(categoria=categoria, nombre_refaccion=nombre_refaccion.strip(), marca=marca.strip(), modelo=modelo.strip(), ano_grupo=ano_grupo.strip(), compatibilidad=compatibilidad.strip() if compatibilidad else None, condicion=condicion.strip() or "Original Usada", cantidad_disponible=cantidad_disponible, ubicacion_fisica=ubicacion_fisica.strip(), dueno_id=dueno_id, precio_real=precio_real, precio_afiliado=val_afil, precio_taller=val_tall, precio_sugerido=precio_sugerido)
        db.add(nuevo_prod)
        db.commit()
        db.refresh(nuevo_prod)

        for u_img in subir_fotos_a_storage(url_imagen, "piezas", 6):
            db.add(models.ImagenesPieza(producto_id=nuevo_prod.id, url_imagen=u_img))
        url_doc = subir_archivo_a_storage(procedencia_archivo, "procedencia") if procedencia_archivo else ""
        if procedencia_nota.strip() or url_doc:
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[PROCEDENCIA #{nuevo_prod.id}] {procedencia_nota.strip()} | URL:{url_doc or ''}"))
        dueno = db.query(models.Usuario).filter(models.Usuario.id == dueno_id).first()
        db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[ALTA] Pieza #{nuevo_prod.id} ({nuevo_prod.nombre_refaccion}) | Ubicación: {nuevo_prod.ubicacion_fisica} | Dueño: {dueno.nombre if dueno else dueno_id} | Costo: ${precio_real:,.0f} / Público: ${precio_sugerido:,.0f}"))
        db.commit()
        return RedirectResponse(url="/mostrador?msg=Refacción+registrada+en+bodega", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/productos/editar/{prod_id}")
def editar_producto(prod_id: int, categoria: str = Form(...), nombre_refaccion: str = Form(...), marca: str = Form(...), modelo: str = Form(...), ano_grupo: str = Form(...), compatibilidad: str = Form(""), ubicacion_fisica: str = Form(...), condicion: str = Form("Original Usada"), cantidad_disponible: int = Form(1), dueno_id: int = Form(...), precio_real: float = Form(...), precio_afiliado: str = Form(""), precio_taller: str = Form(""), precio_sugerido: float = Form(...), fotos_eliminar: str = Form(""), nuevas_fotos: str = Form(""), procedencia_nota: str = Form(""), procedencia_archivo: str = Form(""), request: Request = None):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        prod = db.query(models.Producto).filter(models.Producto.id == prod_id).first()
        if not prod:
            return RedirectResponse(url="/mostrador?error=Pieza+no+encontrada", status_code=status.HTTP_303_SEE_OTHER)
        cambios = []
        if prod.ubicacion_fisica != ubicacion_fisica.strip():
            cambios.append(f"Ubicación ({prod.ubicacion_fisica} -> {ubicacion_fisica.strip()})")
        if float(prod.precio_sugerido) != float(precio_sugerido):
            cambios.append(f"Precio (${prod.precio_sugerido:,.0f} -> ${precio_sugerido:,.0f})")
        if float(prod.precio_real) != float(precio_real):
            cambios.append(f"Costo (${prod.precio_real:,.0f} -> ${precio_real:,.0f})")

        prod.categoria, prod.nombre_refaccion, prod.marca, prod.modelo, prod.ano_grupo = categoria, nombre_refaccion.strip(), marca.strip(), modelo.strip(), ano_grupo.strip()
        prod.compatibilidad, prod.ubicacion_fisica, prod.condicion = compatibilidad.strip() or None, ubicacion_fisica.strip(), condicion.strip()
        prod.cantidad_disponible, prod.dueno_id, prod.precio_real, prod.precio_sugerido = max(1, cantidad_disponible), dueno_id, max(0.0, precio_real), max(1.0, precio_sugerido)
        prod.precio_afiliado = float(precio_afiliado) if precio_afiliado.strip() else None
        prod.precio_taller = float(precio_taller) if precio_taller.strip() else None

        if fotos_eliminar:
            ids_borrar = [int(x) for x in fotos_eliminar.split(",") if x.strip().isdigit()]
            if ids_borrar:
                db.query(models.ImagenesPieza).filter(models.ImagenesPieza.producto_id == prod.id, models.ImagenesPieza.id.in_(ids_borrar)).delete(synchronize_session=False)
                cambios.append(f"{len(ids_borrar)} foto(s) eliminada(s)")
        if nuevas_fotos:
            for u_img in subir_fotos_a_storage(nuevas_fotos, "piezas", 6):
                db.add(models.ImagenesPieza(producto_id=prod.id, url_imagen=u_img))
            cambios.append("Fotos nuevas agregadas")
        url_doc = subir_archivo_a_storage(procedencia_archivo, "procedencia") if procedencia_archivo else ""
        if procedencia_nota.strip() or url_doc:
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[PROCEDENCIA #{prod.id}] {procedencia_nota.strip()} | URL:{url_doc or ''}"))
            cambios.append("Procedencia actualizada")
        db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[EDICIÓN] Pieza #{prod.id} ({prod.nombre_refaccion}): {', '.join(cambios) if cambios else 'Actualización general'}"))
        db.commit()
        return RedirectResponse(url="/mostrador?msg=Refacción+actualizada+correctamente", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/productos/eliminar/{prod_id}")
def eliminar_producto_admin(prod_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        prod = db.query(models.Producto).filter(models.Producto.id == prod_id).first()
        if prod:
            nombre_p = prod.nombre_refaccion
            if db.query(models.HistorialVenta).filter(models.HistorialVenta.producto_id == prod.id).first():
                prod.cantidad_disponible = 0
            else:
                db.delete(prod)
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[BAJA] Pieza #{prod_id} ({nombre_p}) dada de baja"))
            db.commit()
        return RedirectResponse(url="/mostrador?msg=Refacción+dada+de+baja", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/productos/apartar/{prod_id}")
def apartar_producto(prod_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        operador = security.PermisoRol(["Administrador", "Vendedor"])(security.obtener_usuario_actual(request, db))
        prod = db.query(models.Producto).filter(models.Producto.id == prod_id).first()
        if prod:
            ahora = ahora_utc()
            f_ap = a_utc_aware(prod.apartado_hasta)
            if f_ap and f_ap > ahora:
                prod.apartado_hasta = None
                msg, accion_txt = "Apartado+liberado", f"[LIBERADO] Pieza #{prod.id} ({prod.nombre_refaccion}) disponible"
            else:
                prod.apartado_hasta = ahora + timedelta(hours=2)
                msg, accion_txt = "Pieza+apartada+por+2+horas", f"[APARTADO] Pieza #{prod.id} ({prod.nombre_refaccion}) apartada 2h"
            db.add(models.BitacoraAuditoria(usuario_id=operador.id, accion_realizada=accion_txt))
            db.commit()
            return RedirectResponse(url=f"/mostrador?msg={msg}", status_code=status.HTTP_303_SEE_OTHER)
        return RedirectResponse(url="/mostrador", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()
    
@app.post("/productos/vender/{prod_id}")
def procesar_venta_producto(prod_id: int, request: Request, background_tasks: BackgroundTasks, metodo_pago: str = Form("Efectivo"), tipo_cliente: str = Form("Publico")):
    import database, models, security
    db = next(database.get_db())
    try:
        vendedor = security.PermisoRol(["Administrador", "Vendedor"])(security.obtener_usuario_actual(request, db))
        prod = db.query(models.Producto).filter(models.Producto.id == prod_id).with_for_update().first()
        if not prod or prod.cantidad_disponible <= 0:
            return RedirectResponse(url="/mostrador?error=Pieza+agotada+o+no+disponible", status_code=status.HTTP_303_SEE_OTHER)

        rol_v = vendedor.rol.value if hasattr(vendedor.rol, "value") else str(vendedor.rol)
        es_admin_v = (rol_v == "Administrador")
        precio_pub = float(prod.precio_sugerido)
        costo_dueno = float(prod.precio_real)
        ganancia = max(0.0, precio_pub - costo_dueno)

        if tipo_cliente == "Taller":
            precio_final = float(prod.precio_taller) if prod.precio_taller else round(precio_pub - (ganancia * 0.15), 2)
        elif not es_admin_v:
            precio_final = float(prod.precio_afiliado) if prod.precio_afiliado else round(costo_dueno + (ganancia * 0.35), 2)
        else:
            precio_final = precio_pub

        prod.cantidad_disponible -= 1
        prod.apartado_hasta = None
        estado_inicial = models.EstadoVentaEnum.Completada if es_admin_v else models.EstadoVentaEnum.Pendiente

        nueva_venta = models.HistorialVenta(producto_id=prod.id, vendedor_id=vendedor.id, estado_venta=estado_inicial, precio_costo_dueno=costo_dueno, precio_venta_publico=precio_final, ganancia_comision=max(0.0, precio_final - costo_dueno), liquidado_al_dueno=False, saldo_por_cobrar=costo_dueno)
        db.add(nueva_venta)
        etq_estado = "VENTA" if es_admin_v else "SOLICITUD VENTA PENDIENTE"
        db.add(models.BitacoraAuditoria(usuario_id=vendedor.id, accion_realizada=f"[{etq_estado}] Pieza #{prod.id} ({prod.nombre_refaccion}) | {metodo_pago} | {tipo_cliente} | ${precio_final:,.2f}"))
        db.commit()
        dueno = db.query(models.Usuario).filter(models.Usuario.id == prod.dueno_id).first()
        if dueno and dueno.telefono_celular:
            background_tasks.add_task(enviar_alerta_whatsapp_task, dueno.telefono_celular, prod.id, prod.nombre_refaccion)
        msg_ok = "Venta+registrada+en+caja" if es_admin_v else "Solicitud+enviada+al+Administrador+para+confirmar+pago"
        return RedirectResponse(url=f"/mostrador?msg={msg_ok}", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/ventas/confirmar/{venta_id}")
def confirmar_venta_pendiente(venta_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        venta = db.query(models.HistorialVenta).filter(models.HistorialVenta.id == venta_id).with_for_update().first()
        if venta and venta.estado_venta == models.EstadoVentaEnum.Pendiente:
            venta.estado_venta = models.EstadoVentaEnum.Completada
            prod = db.query(models.Producto).filter(models.Producto.id == venta.producto_id).first()
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[VENTA CONFIRMADA] Venta #{venta.id} Pieza #{venta.producto_id} ({prod.nombre_refaccion if prod else ''}) por ${venta.precio_venta_publico:,.2f}"))
            db.commit()
        return RedirectResponse(url="/mostrador?msg=Venta+confirmada+y+validada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/ventas/rechazar/{venta_id}")
def rechazar_venta_pendiente(venta_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        venta = db.query(models.HistorialVenta).filter(models.HistorialVenta.id == venta_id).with_for_update().first()
        if venta and venta.estado_venta == models.EstadoVentaEnum.Pendiente:
            venta.estado_venta = models.EstadoVentaEnum.Cancelada_Devuelta
            venta.saldo_por_cobrar = 0.0
            prod = db.query(models.Producto).filter(models.Producto.id == venta.producto_id).with_for_update().first()
            if prod:
                prod.cantidad_disponible += 1
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[VENTA RECHAZADA] Venta #{venta.id} cancelada; Pieza #{venta.producto_id} devuelta a stock"))
            db.commit()
        return RedirectResponse(url="/mostrador?msg=Solicitud+rechazada+y+pieza+devuelta+al+inventario", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/ventas/devolver/{venta_id}")
def devolver_venta(venta_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        venta = db.query(models.HistorialVenta).filter(models.HistorialVenta.id == venta_id).with_for_update().first()
        if not venta or venta.estado_venta != models.EstadoVentaEnum.Completada:
            return RedirectResponse(url="/mostrador?tab=ventas&error=Venta+no+elegible+para+devolución", status_code=status.HTTP_303_SEE_OTHER)
        prod = db.query(models.Producto).filter(models.Producto.id == venta.producto_id).with_for_update().first()
        if prod:
            prod.cantidad_disponible += 1
        venta.estado_venta = models.EstadoVentaEnum.Cancelada_Devuelta
        if not venta.liquidado_al_dueno:
            venta.saldo_por_cobrar = 0.0
        else:
            venta.liquidado_al_dueno = False
            venta.saldo_por_cobrar = -abs(float(venta.precio_costo_dueno or 0.0))
        db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[DEVOLUCIÓN] Venta #{venta.id} Pieza #{venta.producto_id} reingresada a bodega"))
        db.commit()
        return RedirectResponse(url="/mostrador?tab=ventas&msg=Devolución+procesada+y+stock+restaurado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/liquidaciones/procesar/{dueno_id}")
def procesar_liquidacion(dueno_id: int, request: Request, ids_ventas: str = Form("")):
    import database, models, security
    db = next(database.get_db())
    try:
        admin = security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        ids_lista = [int(x) for x in ids_ventas.split(",") if x.strip().isdigit()]
        if ids_lista:
            ventas = db.query(models.HistorialVenta).filter(models.HistorialVenta.id.in_(ids_lista)).all()
            for v in ventas:
                v.liquidado_al_dueno = True
                v.saldo_por_cobrar = 0.0
            db.add(models.BitacoraAuditoria(usuario_id=admin.id, accion_realizada=f"[LIQUIDACIÓN] Corte pagado al socio #{dueno_id} ({len(ventas)} movs)"))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=ventas&msg=Liquidación+procesada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()
    
def _obtener_productos_reporte(db, usuario, dueno_id: str):
    import models
    rol_u = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    q = db.query(models.Producto).filter(models.Producto.cantidad_disponible > 0)
    if rol_u != "Administrador" or dueno_id == "mio":
        q = q.filter(models.Producto.dueno_id == usuario.id)
    elif dueno_id != "todos" and dueno_id.isdigit():
        q = q.filter(models.Producto.dueno_id == int(dueno_id))
    return q.order_by(models.Producto.id.asc()).all(), (rol_u == "Administrador")

@app.get("/inventario/exportar/csv")
def exportar_inventario_excel(request: Request, dueno_id: str = "todos"):
    import database, models, security
    db = next(database.get_db())
    try:
        usuario = security.PermisoRol(["Administrador", "Vendedor"])(security.obtener_usuario_actual(request, db))
        prods, es_adm = _obtener_productos_reporte(db, usuario, dueno_id)
        usuarios_map = {u.id: u.nombre for u in db.query(models.Usuario).all()}
        wb = Workbook()
        ws = wb.active
        ws.title = "Inventario"
        ws.append(["Folio", "Categoría", "Refacción", "Marca", "Modelo", "Años", "Ubicación", "Cant.", "Costo ($)", "Público ($)", "Dueño"])
        for p in prods:
            cat = p.categoria.value if hasattr(p.categoria, "value") else str(p.categoria)
            ws.append([p.id, cat, p.nombre_refaccion, p.marca, p.modelo, p.ano_grupo, p.ubicacion_fisica, p.cantidad_disponible, float(p.precio_real if (es_adm or p.dueno_id == usuario.id) else 0), float(p.precio_sugerido), usuarios_map.get(p.dueno_id, "Bodega")])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": "attachment; filename=Inventario_AutoStock_Mayab.xlsx"})
    finally:
        db.close()

@app.get("/inventario/reporte/pdf", response_class=HTMLResponse)
def exportar_inventario_pdf(request: Request, dueno_id: str = "todos"):
    import database, models, security
    db = next(database.get_db())
    try:
        usuario = security.PermisoRol(["Administrador", "Vendedor"])(security.obtener_usuario_actual(request, db))
        prods, es_adm = _obtener_productos_reporte(db, usuario, dueno_id)
        filas = "".join([f"<tr><td>#{p.id}</td><td>{html.escape(p.nombre_refaccion)}</td><td>{html.escape(p.marca)} {html.escape(p.modelo)}</td><td>{html.escape(p.ubicacion_fisica)}</td><td>{p.cantidad_disponible}</td><td>${p.precio_sugerido:,.2f}</td></tr>" for p in prods])
        return HTMLResponse(f"<html><body onload='window.print()' style='font-family:sans-serif;padding:20px'><h2>Inventario AutoStock Mayab ({formatear_cancun(ahora_utc())})</h2><table border='1' cellspacing='0' cellpadding='6' width='100%'><tr><th>ID</th><th>Pieza</th><th>Vehículo</th><th>Ubicación</th><th>Cant</th><th>Público</th></tr>{filas}</table></body></html>")
    finally:
        db.close()

@app.post("/mercado/publicar")
def publicar_mercado(request: Request, titulo: str = Form(...), categoria: str = Form(...), precio: float = Form(...), zona_cancun: str = Form(...), descripcion: str = Form(...), es_subasta: str = Form("no"), mostrar_whatsapp: str = Form(None), url_imagen: str = Form(None)):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if not u:
            return RedirectResponse(url="/mostrador?error=Inicia+sesión", status_code=status.HTTP_303_SEE_OTHER)
        fotos = subir_fotos_a_storage(url_imagen, "mercado", 10)
        es_sub = (es_subasta == "si")
        anuncio = models.AnuncioMercado(titulo=titulo.strip(), categoria=categoria, precio=max(0.0, precio), zona_cancun=zona_cancun.strip(), descripcion=descripcion.strip(), mostrar_whatsapp=(mostrar_whatsapp == "si"), url_imagen=json.dumps(fotos) if fotos else None, es_subasta=es_sub, subasta_fin=(ahora_utc() + timedelta(hours=24)) if es_sub else None, puja_actual=max(0.0, precio), usuario_id=u.id)
        db.add(anuncio)
        db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&msg=Publicación+activa", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/mercado/pujar/{anuncio_id}")
def pujar_subasta(anuncio_id: int, request: Request, monto: float = Form(...)):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if not u:
            return RedirectResponse(url="/mostrador?error=Inicia+sesión", status_code=status.HTTP_303_SEE_OTHER)
        strikes = db.query(models.BitacoraAuditoria).filter(models.BitacoraAuditoria.usuario_id == u.id, models.BitacoraAuditoria.accion_realizada == "INCUMPLIMIENTO_SUBASTA").count()
        if strikes >= 3:
            return RedirectResponse(url="/mostrador?tab=mercado&error=Cuenta+bloqueada+en+subastas+por+3+strikes", status_code=status.HTTP_303_SEE_OTHER)
        anuncio = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).with_for_update().first()
        if anuncio and anuncio.es_subasta and not anuncio.vendido and anuncio.usuario_id != u.id and monto >= float(anuncio.puja_actual) + 50:
            anuncio.puja_actual, anuncio.ganador_id = monto, u.id
            db.add(models.PujaSubasta(anuncio_id=anuncio.id, usuario_id=u.id, monto=monto))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&msg=Puja+registrada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/mercado/eliminar/{anuncio_id}")
def eliminar_anuncio(anuncio_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        a = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
        es_adm = u and ((u.rol.value if hasattr(u.rol, "value") else str(u.rol)) == "Administrador")
        if u and a and (a.usuario_id == u.id or es_adm):
            db.delete(a)
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&msg=Publicación+eliminada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/taller/verificar-pin")
async def verificar_pin_taller(request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if not u:
            return JSONResponse({"ok": False}, status_code=401)
        ahora_ts = datetime.now(timezone.utc).timestamp()
        recientes = [t for t in INTENTOS_PIN_FALLIDOS.get(u.id, []) if ahora_ts - t < 600]
        INTENTOS_PIN_FALLIDOS[u.id] = recientes
        if len(recientes) >= 3:
            return JSONResponse({"ok": False, "error": "PIN bloqueado 10 min"}, status_code=429)
        data = await request.json()
        perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
        pin_real = perfil.pin_seguridad if perfil else "1234"
        if str(data.get("pin", "")).strip() == pin_real:
            INTENTOS_PIN_FALLIDOS.pop(u.id, None)
            return JSONResponse({"ok": True})
        INTENTOS_PIN_FALLIDOS.setdefault(u.id, []).append(ahora_ts)
        return JSONResponse({"ok": False})
    finally:
        db.close()
            
@app.post("/mercado/editar/{anuncio_id}")
def editar_anuncio_mercado(anuncio_id: int, request: Request, titulo: str = Form(...), categoria: str = Form(...), precio: float = Form(...), zona_cancun: str = Form(...), descripcion: str = Form(...), nuevas_fotos: str = Form(""), reemplazar_fotos: str = Form(None)):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        a = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
        es_adm = u and ((u.rol.value if hasattr(u.rol, "value") else str(u.rol)) == "Administrador")
        if u and a and (a.usuario_id == u.id or es_adm):
            a.titulo, a.categoria, a.precio, a.zona_cancun, a.descripcion = titulo.strip(), categoria, max(0.0, precio), zona_cancun.strip(), descripcion.strip()
            if nuevas_fotos:
                subidas = subir_fotos_a_storage(nuevas_fotos, "mercado", 10)
                actuales = [] if reemplazar_fotos == "si" else (json.loads(a.url_imagen) if (a.url_imagen and a.url_imagen.startswith("[")) else ([a.url_imagen] if a.url_imagen else []))
                a.url_imagen = json.dumps((actuales + subidas)[:10])
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&msg=Publicación+actualizada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/mercado/vendido/{anuncio_id}")
def marcar_vendido_mercado(anuncio_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        a = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
        es_adm = u and ((u.rol.value if hasattr(u.rol, "value") else str(u.rol)) == "Administrador")
        if u and a and (a.usuario_id == u.id or es_adm):
            a.vendido = True
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&msg=Marcado+como+vendido", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/mercado/subasta-incumplida/{anuncio_id}")
def subasta_incumplida(anuncio_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        a = db.query(models.AnuncioMercado).filter(models.AnuncioMercado.id == anuncio_id).first()
        es_adm = u and ((u.rol.value if hasattr(u.rol, "value") else str(u.rol)) == "Administrador")
        if u and a and a.es_subasta and a.ganador_id and (a.usuario_id == u.id or es_adm):
            db.add(models.BitacoraAuditoria(usuario_id=a.ganador_id, accion_realizada="INCUMPLIMIENTO_SUBASTA"))
            db.query(models.PujaSubasta).filter(models.PujaSubasta.anuncio_id == a.id, models.PujaSubasta.usuario_id == a.ganador_id).delete()
            sig = db.query(models.PujaSubasta).filter(models.PujaSubasta.anuncio_id == a.id).order_by(models.PujaSubasta.monto.desc()).first()
            a.ganador_id = sig.usuario_id if sig else None
            a.puja_actual = float(sig.monto) if sig else float(a.precio)
            a.subasta_fin = ahora_utc() + timedelta(hours=24)
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&msg=Strike+aplicado+y+subasta+actualizada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.get("/mercado/mensajes/bandeja")
def bandeja_mensajes(request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if not u:
            return JSONResponse({"no_leidos": 0, "hilos": []})
        msgs = db.query(models.MensajeMercado).filter((models.MensajeMercado.remitente_id == u.id) | (models.MensajeMercado.destinatario_id == u.id)).order_by(models.MensajeMercado.id.desc()).limit(100).all()
        usuarios_map = {x.id: x.nombre for x in db.query(models.Usuario).all()}
        anuncios_map = {x.id: x.titulo for x in db.query(models.AnuncioMercado).all()}
        hilos, vistos, no_leidos = [], set(), 0
        for m in msgs:
            otro = m.destinatario_id if m.remitente_id == u.id else m.remitente_id
            if m.destinatario_id == u.id and not m.leido:
                no_leidos += 1
            clave = (m.anuncio_id, otro)
            if clave not in vistos:
                vistos.add(clave)
                hilos.append({"anuncio_id": m.anuncio_id, "anuncio_titulo": anuncios_map.get(m.anuncio_id, "Publicación"), "otro_id": otro, "otro_nombre": usuarios_map.get(otro, "Usuario"), "ultimo_texto": m.texto, "sin_leer": (m.destinatario_id == u.id and not m.leido), "fecha": formatear_cancun(m.fecha_envio, "%d/%m %H:%M")})
        return JSONResponse({"no_leidos": no_leidos, "hilos": hilos})
    finally:
        db.close()

@app.get("/mercado/mensajes/hilo/{anuncio_id}/{otro_id}")
def hilo_mensajes(anuncio_id: int, otro_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if not u:
            return JSONResponse({"ok": False, "mensajes": []})
        msgs = db.query(models.MensajeMercado).filter(models.MensajeMercado.anuncio_id == anuncio_id, (((models.MensajeMercado.remitente_id == u.id) & (models.MensajeMercado.destinatario_id == otro_id)) | ((models.MensajeMercado.remitente_id == otro_id) & (models.MensajeMercado.destinatario_id == u.id)))).order_by(models.MensajeMercado.id.asc()).all()
        for m in msgs:
            if m.destinatario_id == u.id and not m.leido:
                m.leido = True
        db.commit()
        return JSONResponse({"ok": True, "mensajes": [{"es_mio": m.remitente_id == u.id, "texto": m.texto, "hora": formatear_cancun(m.fecha_envio, "%d/%m %H:%M")} for m in msgs]})
    finally:
        db.close()

@app.post("/mercado/mensajes/enviar")
async def enviar_mensaje_mercado(request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if not u:
            return JSONResponse({"ok": False}, status_code=401)
        d = await request.json()
        txt = str(d.get("texto", "")).strip()[:500]
        if txt:
            db.add(models.MensajeMercado(anuncio_id=int(d["anuncio_id"]), remitente_id=u.id, destinatario_id=int(d["destinatario_id"]), texto=txt))
            db.commit()
        return JSONResponse({"ok": True})
    finally:
        db.close()
    
@app.post("/urgente/crear")
def crear_urgente(request: Request, titulo: str = Form(...), vehiculo: str = Form(...), detalles: str = Form(...), zona_cancun: str = Form(...), url_imagen: str = Form("")):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if u:
            u_img = subir_archivo_a_storage(url_imagen, "urgentes") if url_imagen else None
            db.add(models.SolicitudUrgente(usuario_id=u.id, titulo=titulo.strip(), vehiculo=vehiculo.strip(), detalles=detalles.strip(), zona_cancun=zona_cancun.strip(), url_imagen=u_img))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&sub=busco&msg=Solicitud+publicada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/urgente/responder/{sol_id}")
def responder_urgente(sol_id: int, request: Request, mensaje: str = Form(...), precio_ofrecido: str = Form("")):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if u:
            precio = float(precio_ofrecido) if precio_ofrecido.strip() else None
            db.add(models.RespuestaUrgente(solicitud_id=sol_id, usuario_id=u.id, mensaje=mensaje.strip(), precio_ofrecido=precio))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&sub=busco&msg=Respuesta+enviada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/urgente/cerrar/{sol_id}")
def cerrar_urgente(sol_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        s = db.query(models.SolicitudUrgente).filter(models.SolicitudUrgente.id == sol_id).first()
        es_adm = u and ((u.rol.value if hasattr(u.rol, "value") else str(u.rol)) == "Administrador")
        if u and s and (s.usuario_id == u.id or es_adm):
            s.resuelto = True
            db.commit()
        return RedirectResponse(url="/mostrador?tab=mercado&sub=busco&msg=Solicitud+cerrada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/diagnostico/crear")
def crear_diagnostico(request: Request, vehiculo: str = Form(...), sintoma: str = Form(...), descripcion: str = Form(...)):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if u:
            db.add(models.DiagnosticoForo(usuario_id=u.id, vehiculo=vehiculo.strip(), sintoma=sintoma.strip(), descripcion=descripcion.strip()))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=comunidad&msg=Consulta+publicada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/diagnostico/comentar/{foro_id}")
def comentar_diagnostico(foro_id: int, request: Request, comentario: str = Form(...)):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if u:
            db.add(models.ComentarioDiagnostico(diagnostico_id=foro_id, usuario_id=u.id, comentario=comentario.strip()))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=comunidad&msg=Aporte+publicado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/diagnostico/solucionado/{foro_id}")
def solucionar_diagnostico(foro_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        f = db.query(models.DiagnosticoForo).filter(models.DiagnosticoForo.id == foro_id).first()
        es_adm = u and ((u.rol.value if hasattr(u.rol, "value") else str(u.rol)) == "Administrador")
        if u and f and (f.usuario_id == u.id or es_adm):
            f.solucionado = True
            db.commit()
        return RedirectResponse(url="/mostrador?tab=comunidad&msg=Marcado+como+solucionado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/diagnostico/eliminar/{foro_id}")
def eliminar_diagnostico(foro_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        security.PermisoRol(["Administrador"])(security.obtener_usuario_actual(request, db))
        f = db.query(models.DiagnosticoForo).filter(models.DiagnosticoForo.id == foro_id).first()
        if f:
            db.delete(f)
            db.commit()
        return RedirectResponse(url="/mostrador?tab=comunidad&msg=Consulta+eliminada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/garaje/agregar")
def agregar_garaje(request: Request, marca: str = Form(...), modelo: str = Form(...), ano: str = Form(...), apodo: str = Form("")):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if u:
            db.add(models.GarajeUsuario(usuario_id=u.id, marca=marca.strip(), modelo=modelo.strip(), ano=ano.strip(), apodo=apodo.strip() or None))
            db.commit()
        return RedirectResponse(url="/mostrador?tab=garaje&msg=Auto+guardado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/garaje/eliminar/{garaje_id}")
def eliminar_garaje(garaje_id: int, request: Request):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        g = db.query(models.GarajeUsuario).filter(models.GarajeUsuario.id == garaje_id, models.GarajeUsuario.usuario_id == u.id).first() if u else None
        if g:
            db.delete(g)
            db.commit()
        return RedirectResponse(url="/mostrador?tab=garaje&msg=Auto+eliminado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/taller/guardar-perfil")
def guardar_perfil_taller(request: Request, nombre_taller: str = Form(...), colonia_region: str = Form(...), especialidad: str = Form("Mecánica General"), margen_porcentaje: float = Form(15.0), pin_seguridad: str = Form("1234"), logo_taller: str = Form("")):
    import database, models, security
    db = next(database.get_db())
    try:
        u = security.PermisoRol(["Mecanico", "Administrador"])(security.obtener_usuario_actual(request, db))
        perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
        url_logo = subir_archivo_a_storage(logo_taller, "logos") if logo_taller else None
        pin_limpio = re.sub(r"\D", "", pin_seguridad)[:4] or "1234"
        if not perfil:
            perfil = models.PerfilTaller(usuario_id=u.id, nombre_taller=nombre_taller.strip(), colonia_region=colonia_region.strip(), especialidad=especialidad, margen_porcentaje=max(0.0, margen_porcentaje), pin_seguridad=pin_limpio, logo_taller=url_logo)
            db.add(perfil)
        else:
            perfil.nombre_taller, perfil.colonia_region, perfil.especialidad = nombre_taller.strip(), colonia_region.strip(), especialidad
            perfil.margen_porcentaje, perfil.pin_seguridad = max(0.0, margen_porcentaje), pin_limpio
            if url_logo:
                perfil.logo_taller = url_logo
        db.commit()
        return RedirectResponse(url="/mostrador?msg=Perfil+de+taller+actualizado", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/auth/foto-perfil")
def actualizar_foto_perfil(request: Request, foto_perfil: str = Form(...)):
    import database, security
    db = next(database.get_db())
    try:
        u = security.obtener_usuario_actual(request, db)
        if u and foto_perfil:
            url_foto = subir_archivo_a_storage(foto_perfil, "perfiles")
            if url_foto:
                u.foto_perfil = url_foto
                db.commit()
        return RedirectResponse(url="/mostrador?msg=Foto+de+perfil+actualizada", status_code=status.HTTP_303_SEE_OTHER)
    finally:
        db.close()

@app.post("/cotizacion/pdf")
async def generar_pdf_cotizacion(request: Request):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    data = await request.json()
    emisor = str(data.get("emisor") or "AutoStock Mayab")[:60]
    zona = str(data.get("zona") or "Cancún, Q. Roo")[:60]
    telefono = str(data.get("telefono") or "")[:30]
    folio = str(data.get("folio") or "COT-001")[:30]
    fecha = str(data.get("fecha") or formatear_cancun(ahora_utc(), "%d/%m/%Y"))[:20]
    cliente = str(data.get("cliente") or "Público en General")[:60]
    vehiculo = str(data.get("vehiculo") or "No especificado")[:60]
    con_iva = bool(data.get("con_iva"))
    partidas = data.get("partidas") or []

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    w, h = letter

    # Encabezado oscuro
    c.setFillColorRGB(0.06, 0.09, 0.16)
    c.rect(40, h - 105, w - 80, 65, fill=1, stroke=0)
    c.setFillColorRGB(0.98, 0.45, 0.09)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(55, h - 65, emisor.upper())
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica", 9)
    c.drawString(55, h - 82, f"{zona}  {('• Tel: ' + telefono) if telefono else ''}")
    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(w - 55, h - 65, f"FOLIO: {folio}")
    c.setFont("Helvetica", 9)
    c.drawRightString(w - 55, h - 82, f"Fecha: {fecha}")

    # Datos del cliente y auto
    y = h - 130
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(45, y, f"Cliente: {cliente}")
    c.drawString(320, y, f"Vehículo: {vehiculo}")

    # Tabla de partidas
    y -= 28
    c.setFillColorRGB(0.93, 0.94, 0.96)
    c.rect(40, y - 5, w - 80, 20, fill=1, stroke=0)
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(48, y + 2, "CANT.")
    c.drawString(95, y + 2, "DESCRIPCIÓN")
    c.drawRightString(475, y + 2, "P. UNIT.")
    c.drawRightString(w - 48, y + 2, "IMPORTE")

    y -= 22
    subtotal = 0.0
    c.setFont("Helvetica", 9)
    for pt in partidas[:28]:
        cant = int(pt.get("cant", 1))
        desc = str(pt.get("desc", ""))[:52]
        unit = float(pt.get("unitario", 0.0))
        imp = float(pt.get("importe", cant * unit))
        subtotal += imp
        c.drawString(52, y, f"{cant}x")
        c.drawString(95, y, desc)
        c.drawRightString(475, y, f"${unit:,.2f}")
        c.drawRightString(w - 48, y, f"${imp:,.2f}")
        c.setStrokeColorRGB(0.88, 0.88, 0.88)
        c.line(40, y - 5, w - 40, y - 5)
        y -= 19
        if y < 140:
            break

    # Totales
    iva = subtotal * 0.16 if con_iva else 0.0
    total = subtotal + iva
    y -= 15
    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(475, y, "SUBTOTAL:")
    c.drawRightString(w - 48, y, f"${subtotal:,.2f}")
    if con_iva:
        y -= 16
        c.drawRightString(475, y, "IVA (16%):")
        c.drawRightString(w - 48, y, f"${iva:,.2f}")

    y -= 24
    c.setFillColorRGB(0.06, 0.09, 0.16)
    c.rect(360, y - 7, w - 400, 24, fill=1, stroke=0)
    c.setFillColorRGB(0.98, 0.45, 0.09)
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(w - 48, y + 1, f"TOTAL: ${total:,.2f} MXN")

    c.setFillColorRGB(0.45, 0.45, 0.45)
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(45, 55, "Vigencia de cotización: 5 días naturales • Precios sujetos a disponibilidad en bodega.")

    c.showPage()
    c.save()
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Cotizacion_{folio}.pdf"}
    )
    
