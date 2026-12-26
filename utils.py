import base64
import concurrent.futures
import html
import io
import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

import models

TZ_CANCUN = ZoneInfo("America/Cancun")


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
    seguro = texto.encode("latin-1", errors="ignore").decode("latin-1")
    return html.escape(seguro)


def limpiar_celda_excel(val):
    if isinstance(val, str) and val.startswith(("=", "+", "-", "@")):
        return f"'{val}"
    return val


def sanitizar_filename(nombre: str, default: str = "Documento") -> str:
    limpio = re.sub(r"[^A-Za-z0-9_-]", "", nombre or "")
    return limpio[:40] or default


def redirigir_alerta(ruta: str, tipo: str, mensaje: str) -> RedirectResponse:
    sep = "&" if "?" in ruta else "?"
    codificado = urllib.parse.quote_plus(mensaje)
    return RedirectResponse(url=f"{ruta}{sep}{tipo}={codificado}", status_code=303)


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


def crear_notificacion(
    db: Session, usuario_id: int, titulo: str, mensaje: str, enlace: str | None = None
):
    db.add(
        models.NotificacionUsuario(
            usuario_id=usuario_id,
            titulo=titulo[:120],
            mensaje=mensaje[:350],
            enlace=enlace[:200] if enlace else None,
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
        if supabase_url and limpio.startswith(f"{supabase_url}/storage/v1/object/public/"):
            return limpio.split()[0][:500]
        return None

    if not limpio.startswith("data:") or ";base64," not in limpio:
        return None

    header, b64_data = limpio.split(";base64,", 1)
    if len(b64_data) > 2_600_000:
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
        return limpio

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
        print(f"[STORAGE ERROR] {e}")
    return None


def subir_fotos_paralelo(fotos_json: str, carpeta: str = "general", max_fotos: int = 6) -> list[str]:
    if not fotos_json:
        return []
    try:
        items = json.loads(fotos_json)
        if not isinstance(items, list):
            return []
    except Exception:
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
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass
