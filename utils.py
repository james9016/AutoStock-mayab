import resource
import time
import base64
import concurrent.futures
import html
import json
import logging
import os
import re
import unicodedata
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

import models

TZ_CANCUN = ZoneInfo("America/Cancun")
log = logging.getLogger("autostock")
MARGEN_TALLER_PCT = Decimal("13.50")


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def a_utc_aware(dt: datetime | None) -> datetime:
    if dt is None:
        return ahora_utc()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def formatear_cancun(dt: datetime | None, fmt: str = "%d/%m/%Y %I:%M %p") -> str:
    return a_utc_aware(dt).astimezone(TZ_CANCUN).strftime(fmt)


def a_decimal(val) -> Decimal:
    if val is None or val == "":
        return Decimal("0.00")
    if isinstance(val, Decimal):
        return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    try:
        limpio = str(val).replace("$", "").replace(",", "").strip()
        return Decimal(limpio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def normalizar_texto(texto: str) -> str:
    if not texto:
        return ""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_acentos.lower()).strip()


def normalizar_telefono_mx(tel: str) -> str:
    digitos = re.sub(r"\D", "", tel or "")
    if len(digitos) == 10:
        return f"52{digitos}"
    if len(digitos) == 12 and digitos.startswith("52"):
        return digitos
    if len(digitos) == 13 and digitos.startswith("521"):
        return f"52{digitos[3:]}"
    return digitos[:15]


def limpiar_texto_pdf(texto: str) -> str:
    if not texto:
        return ""
    for original, simple in (("—", "-"), ("–", "-"), ("•", "·"), ("“", '"'), ("”", '"'), ("‘", "'"), ("’", "'"), ("…", "...")):
        texto = texto.replace(original, simple)
    seguro = texto.encode("latin-1", errors="ignore").decode("latin-1")
    return html.escape(seguro)


def limpiar_celda_excel(val):
    if isinstance(val, str) and val.startswith(("=", "+", "-", "@")):
        return f"'{val}"
    return val


def sanitizar_filename(nombre: str, default: str = "Documento") -> str:
    limpio = re.sub(r"[^A-Za-z0-9_-]", "", nombre or "")
    return limpio[:40] or default


def es_url_storage_valida(url: str) -> bool:
    """Solo acepta archivos públicos del Storage configurado (evita SSRF)."""
    base = urllib.parse.urlsplit(os.getenv("SUPABASE_URL", "").strip())
    try:
        p = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return False
    ruta = urllib.parse.unquote(p.path)
    return (p.scheme == "https" and bool(base.netloc) and p.netloc == base.netloc
            and ruta.startswith("/storage/v1/object/public/") and ".." not in ruta.split("/"))


def redirigir_alerta(ruta: str, tipo: str, mensaje: str) -> RedirectResponse:
    ruta, mensaje = (x.replace("\r", " ").replace("\n", " ") for x in (ruta, mensaje))
    partes = urllib.parse.urlsplit(ruta)
    extra = urllib.parse.urlencode({tipo: mensaje})
    consulta = f"{partes.query}&{extra}" if partes.query else extra
    return RedirectResponse(url=urllib.parse.urlunsplit(partes._replace(query=consulta)), status_code=303)


def validar_licencia_suite(u: models.Usuario | None) -> bool:
    if not u:
        return False
    rol_val = u.rol.value if hasattr(u.rol, "value") else str(u.rol)
    if rol_val == "Administrador":
        return True
    if u.plan_membresia in ("vitalicio", "ilimitado"):
        return True
    if u.plan_membresia and u.plan_membresia != "gratuito" and u.membresia_hasta:
        return a_utc_aware(u.membresia_hasta) >= ahora_utc()
    return False


def registrar_auditoria(db: Session, usuario_id: int | None, accion: str, detalles: str):
    db.add(
        models.BitacoraAuditoria(
            usuario_id=usuario_id,
            accion_realizada=f"[{accion[:30]}] {detalles}"[:500],
        )
    )


def subir_archivo_a_storage(data_str: str, carpeta: str = "general") -> str | None:
    if not data_str:
        return None
    limpio = data_str.strip()
    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_KEY", "").strip()
    bucket = os.getenv("SUPABASE_BUCKET", "fotos-autostock").strip()

    if limpio.startswith("https://"):
        if es_url_storage_valida(limpio):
            return limpio.split()[0][:500]
        return None

    if not limpio.startswith("data:") or ";base64," not in limpio:
        return None

    header, b64_data = limpio.split(";base64,", 1)
    if len(b64_data) > 7_000_000:
        return None

    mime = header.replace("data:", "").lower()
    ext_map = {
        "image/jpeg": ("jpg", "image/jpeg"),
        "image/jpg": ("jpg", "image/jpeg"),
        "image/png": ("png", "image/png"),
        "image/webp": ("webp", "image/webp"),
        "application/pdf": ("pdf", "application/pdf"),
    }
    if mime not in ext_map:
        return None
    ext, content_type = ext_map[mime]

    if not supabase_url or not supabase_key:
        log.error("Faltan SUPABASE_URL o SUPABASE_KEY; no se guardó el archivo")
        return None

    try:
        raw_bytes = base64.b64decode(b64_data)
        nombre_archivo = f"{carpeta}/{uuid.uuid4().hex}.{ext}"
        endpoint = f"{supabase_url}/storage/v1/object/{bucket}/{nombre_archivo}"
        req = urllib.request.Request(
            endpoint,
            data=raw_bytes,
            headers={
                "Authorization": f"Bearer {supabase_key}",
                "apikey": supabase_key,
                "Content-Type": content_type,
                "x-upsert": "true",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status in (200, 201):
                return f"{supabase_url}/storage/v1/object/public/{bucket}/{nombre_archivo}"
    except Exception as e:
        log.error("No se pudo subir el archivo: %s", e)
    return None


def precio_taller(publico: Decimal, costo: Decimal) -> Decimal:
    """Precio de mecánico: público menos el descuento de taller sobre la ganancia."""
    ganancia = max(Decimal("0.00"), publico - costo)
    return a_decimal(publico - ganancia * MARGEN_TALLER_PCT / 100)


def contar_fotos(fotos_json: str, maximo: int) -> int:
    """Cuántas fotos envió el navegador (para avisar si alguna no se guardó)."""
    if not fotos_json:
        return 0
    try:
        items = json.loads(fotos_json) if fotos_json.startswith("[") else [fotos_json]
    except ValueError:
        return 0
    return min(len(items), maximo)


def subir_fotos_paralelo(fotos_json: str, carpeta: str = "general", max_fotos: int = 6) -> list[str]:
    if not fotos_json:
        return []
    try:
        items = json.loads(fotos_json) if fotos_json.startswith("[") else [fotos_json]
    except ValueError:
        return []

    candidatos = [str(it) for it in items[:max_fotos] if it]
    if not candidatos:
        return []

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        resultados = list(pool.map(lambda x: subir_archivo_a_storage(x, carpeta), candidatos))
    return [r for r in resultados if r]


def eliminar_archivo_storage(url: str | None):
    if not url or not url.startswith("https://"):
        return
    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_KEY", "").strip()
    bucket = os.getenv("SUPABASE_BUCKET", "fotos-autostock").strip()
    prefijo = f"{supabase_url}/storage/v1/object/public/{bucket}/"
    if not supabase_url or not supabase_key or not url.startswith(prefijo):
        return
    ruta_rel = url[len(prefijo):]
    try:
        endpoint = f"{supabase_url}/storage/v1/object/{bucket}/{ruta_rel}"
        req = urllib.request.Request(
            endpoint,
            headers={"Authorization": f"Bearer {supabase_key}", "apikey": supabase_key},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as e:
        log.warning("No se pudo borrar %s: %s", ruta_rel, e)


def obtener_metricas_memoria() -> dict:
    """RAM máxima usada por este proceso (ru_maxrss viene en KB en Linux)."""
    usada = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    try:
        limite = float(os.getenv("RENDER_MEMORY_LIMIT_MB", "512")) or 512.0
    except ValueError:
        limite = 512.0
    pct = round(usada * 100 / limite, 1)
    return {"ram_usada_mb": round(usada, 1), "ram_limite_mb": limite, "porcentaje_uso": pct, "alerta_75": pct >= 75.0}


_ultima_alerta_ram: float | None = None


def metricas_sistema(db, engine) -> dict:
    """Memoria y pool de conexiones; registra una alerta como máximo cada 30 minutos."""
    global _ultima_alerta_ram
    datos = obtener_metricas_memoria()
    datos["conexiones_activas"] = getattr(engine.pool, "checkedout", lambda: 0)()
    datos["pool_tamano"] = getattr(engine.pool, "size", lambda: 0)()
    if datos["alerta_75"] and (_ultima_alerta_ram is None or time.monotonic() - _ultima_alerta_ram > 1800):
        _ultima_alerta_ram = time.monotonic()
        try:
            registrar_auditoria(db, None, "ALERTA_SISTEMA", f"RAM al {datos['porcentaje_uso']}%")
            db.commit()
        except Exception as exc:
            db.rollback()
            print(f"[AVISO] No se pudo registrar la alerta de memoria: {exc}")
    return datos
