import io
import json
import re
import urllib.request
import uuid
from decimal import Decimal

import qrcode
from fastapi import APIRouter, Body, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

import database
import models
import security
import utils

router = APIRouter(tags=["Suite Taller"])
templates = Jinja2Templates(directory="templates")

ESTADOS_ORDEN_VALIDOS = [
    "Recibido",
    "En Diagnóstico",
    "Pendiente de Autorizar",
    "En Reparación",
    "Terminado",
    "Entregado",
]


def _generar_token_qr_unico(db: Session) -> str:
    while True:
        candidato = f"ASM-{uuid.uuid4().hex[:6].upper()}"
        existe = (
            db.query(models.RecepcionTaller.id)
            .filter(models.RecepcionTaller.token_qr == candidato)
            .first()
        )
        if not existe:
            return candidato


@router.post("/suite/recepcion/crear")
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
    proximo_servicio_fecha: str = Form(""),
    proximo_servicio_nota: str = Form(""),
    fotos_json: str = Form(""),
    firma_data_url: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    if not utils.validar_licencia_suite(u):
        return utils.redirigir_alerta(
            "/mostrador?tab=suite",
            "error",
            "Activa tu licencia Suite Taller para registrar recepciones con QR",
        )

    folio_limpio = (
        folio.strip()[:30]
        or f"REC-{utils.formatear_cancun(utils.ahora_utc(), '%m%d')}-{uuid.uuid4().hex[:3].upper()}"
    )
    token_qr = _generar_token_qr_unico(db)
    urls_fotos = utils.subir_fotos_paralelo(fotos_json, "recepciones", 6)
    url_firma = utils.subir_archivo_a_storage(firma_data_url, "firmas") if firma_data_url else None
    placas_limpias = re.sub(r"[^A-Z0-9-]", "", placas.strip().upper())[:20] or None

    nueva_rec = models.RecepcionTaller(
        usuario_id=u.id,
        folio=folio_limpio,
        token_qr=token_qr,
        estado="Recibido",
        cliente_nombre=cliente_nombre.strip()[:120],
        cliente_telefono=utils.normalizar_telefono_mx(cliente_telefono) or None,
        vehiculo=vehiculo.strip()[:120],
        placas=placas_limpias,
        kilometraje=kilometraje.strip()[:30] or None,
        nivel_gasolina=nivel_gasolina.strip()[:20] or "1/2",
        motivo_ingreso=motivo_ingreso.strip()[:500],
        inventario_unidad=inventario_unidad.strip()[:1000] or None,
        danos_carroceria=danos_carroceria.strip()[:1500] or None,
        observaciones=observaciones.strip()[:1000] or None,
        proximo_servicio_fecha=proximo_servicio_fecha.strip()[:20] or None,
        proximo_servicio_nota=proximo_servicio_nota.strip()[:200] or None,
        fotos_urls=json.dumps(urls_fotos) if urls_fotos else None,
        firma_cliente=url_firma,
    )
    db.add(nueva_rec)
    utils.registrar_auditoria(db, u.id, "RECEPCION_QR", f"Orden {folio_limpio} ({token_qr}) - {vehiculo}")
    db.commit()

    return utils.redirigir_alerta(
        f"/mostrador?tab=suite&sub=historial&qr_creado={token_qr}",
        "msg",
        f"Orden {folio_limpio} creada con Carnet QR {token_qr}",
    )


@router.post("/suite/recepcion/{rec_id}/estado")
def actualizar_estado_recepcion(
    rec_id: int,
    estado: str = Form(...),
    notas_avance: str = Form(""),
    proximo_servicio_fecha: str = Form(""),
    proximo_servicio_nota: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    rec = (
        db.query(models.RecepcionTaller)
        .filter(models.RecepcionTaller.id == rec_id, models.RecepcionTaller.usuario_id == u.id)
        .first()
    )
    if not rec:
        return utils.redirigir_alerta("/mostrador?tab=suite&sub=historial", "error", "Orden no encontrada")

    if estado in ESTADOS_ORDEN_VALIDOS:
        rec.estado = estado
    if notas_avance.strip():
        rec.notas_avance = notas_avance.strip()[:1500]
    if proximo_servicio_fecha.strip():
        rec.proximo_servicio_fecha = proximo_servicio_fecha.strip()[:20]
    if proximo_servicio_nota.strip():
        rec.proximo_servicio_nota = proximo_servicio_nota.strip()[:200]

    utils.registrar_auditoria(db, u.id, "ESTADO_ORDEN", f"{rec.folio} -> {rec.estado}")
    db.commit()
    return utils.redirigir_alerta(
        "/mostrador?tab=suite&sub=historial", "msg", f"Estatus actualizado a {rec.estado}"
    )


@router.post("/suite/recepcion/{rec_id}/vincular-cotizacion")
def vincular_cotizacion_a_orden(
    rec_id: int,
    payload: dict = Body(...),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    if not utils.validar_licencia_suite(u):
        raise HTTPException(status_code=403, detail="Requiere licencia Suite Taller activa")

    rec = (
        db.query(models.RecepcionTaller)
        .filter(models.RecepcionTaller.id == rec_id, models.RecepcionTaller.usuario_id == u.id)
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Orden no encontrada")

    serializado = json.dumps(payload, ensure_ascii=False)
    if len(serializado) > 25_000:
        raise HTTPException(status_code=413, detail="Cotización demasiado extensa")

    rec.cotizacion_json = serializado
    if rec.estado in ("Recibido", "En Diagnóstico"):
        rec.estado = "Pendiente de Autorizar"
    db.commit()
    return JSONResponse({"ok": True, "token_qr": rec.token_qr, "estado": rec.estado})


@router.get("/suite/recepcion/{rec_id}/qr.png")
def generar_qr_imagen(
    rec_id: int,
    request: Request,
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    rec = (
        db.query(models.RecepcionTaller)
        .filter(models.RecepcionTaller.id == rec_id, models.RecepcionTaller.usuario_id == u.id)
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Orden no encontrada")

    base_url = str(request.base_url).rstrip("/")
    url_orden = f"{base_url}/orden/{rec.token_qr}"
    img = qrcode.make(url_orden)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")
