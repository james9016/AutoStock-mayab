import time
import threading
import io
import json
import os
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
templates.env.filters["tel_mx"] = utils.normalizar_telefono_mx

ESTADOS_ORDEN_VALIDOS = [
    "Recibido",
    "En Diagnóstico",
    "Pendiente de Autorizar",
    "Esperando Refacción",
    "En Reparación",
    "Terminado",
    "Entregado",
    "Cancelado",
]


def _base_publica(request: Request) -> str:
    base = os.getenv("PUBLIC_BASE_URL", "").strip() or str(request.base_url)
    if os.getenv("RENDER"):
        base = base.replace("http://", "https://", 1)
    return base.rstrip("/")


def _generar_token_qr_unico(db: Session) -> str:
    while True:
        candidato = f"ASM-{uuid.uuid4().hex[:16].upper()}"
        existe = (
            db.query(models.RecepcionTaller.id)
            .filter(models.RecepcionTaller.token_qr == candidato)
            .first()
        )
        if not existe:
            return candidato


@router.post("/suite/recepcion/crear", dependencies=[Depends(security.exigir_csrf), security.limitar("recepcion", 20)])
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
    fotos_perdidas = max(0, utils.contar_fotos(fotos_json, 6) - len(urls_fotos))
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
        f"Orden {folio_limpio} creada con Carnet QR {token_qr}" + (f" ({fotos_perdidas} foto(s) no se guardaron)" if fotos_perdidas else ""),
    )


@router.post("/suite/recepcion/{rec_id}/estado", dependencies=[Depends(security.exigir_csrf)])
def actualizar_estado_recepcion(
    rec_id: int,
    estado: str = Form(...),
    notas_avance: str = Form(""),
    proximo_servicio_fecha: str = Form(""),
    proximo_servicio_nota: str = Form(""),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"])),
):
    if not utils.validar_licencia_suite(u):
        return utils.redirigir_alerta("/mostrador?tab=suite", "error", "Requiere licencia Suite Taller activa")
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
        sello = utils.formatear_cancun(utils.ahora_utc(), "%d/%m %H:%M")
        nueva = f"[{sello}] {notas_avance.strip()}"[:1500]
        previas = (rec.notas_avance or "").strip()
        rec.notas_avance = f"{previas}\n{nueva}".strip()[-1500:]
    rec.proximo_servicio_fecha = proximo_servicio_fecha.strip()[:20] or None
    rec.proximo_servicio_nota = proximo_servicio_nota.strip()[:200] or None

    utils.registrar_auditoria(db, u.id, "ESTADO_ORDEN", f"{rec.folio} -> {rec.estado}")
    db.commit()
    return utils.redirigir_alerta(
        "/mostrador?tab=suite&sub=historial", "msg", f"Estatus actualizado a {rec.estado}"
    )


@router.post("/suite/recepcion/{rec_id}/vincular-cotizacion", dependencies=[Depends(security.exigir_csrf_json)])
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
        .with_for_update()
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Orden no encontrada")

    items = payload.get("items")
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        raise HTTPException(status_code=400, detail="Agrega al menos un concepto antes de vincular")

    partidas = []
    for item in items[:40]:
        try:
            cantidad = int(float(item.get("cantidad") or 1))
            precio = float(item.get("precio_unitario") or 0)
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(status_code=422, detail="Revisa las cantidades y precios")
        if not 0 <= precio <= 10_000_000:
            raise HTTPException(status_code=422, detail="Precio fuera de rango")
        partidas.append({
            "descripcion": str(item.get("descripcion") or "Concepto").strip()[:200],
            "cantidad": max(1, min(999, cantidad)),
            "precio_unitario": float(utils.a_decimal(precio)),
        })
    payload = {
        "items": partidas,
        "descuento": float(max(utils.a_decimal(payload.get("descuento")), Decimal("0.00"))),
        "iva": bool(payload.get("iva")),
        "notas": str(payload.get("notas") or "").strip()[:500],
    }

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

    base_url = _base_publica(request)
    url_orden = f"{base_url}/orden/{rec.token_qr}"
    img = qrcode.make(url_orden)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")


def resumir_cotizacion(cot) -> dict | None:
    """Subtotal, descuento, IVA y total de una cotización guardada."""
    if not isinstance(cot, dict) or not isinstance(cot.get("items"), list):
        return None
    subtotal = Decimal("0.00")
    for item in cot["items"][:40]:
        if not isinstance(item, dict):
            continue
        try:
            cantidad = max(1, min(999, int(float(item.get("cantidad") or 1))))
        except (TypeError, ValueError, OverflowError):
            continue
        subtotal += utils.a_decimal(item.get("precio_unitario")) * cantidad
    descuento = min(max(utils.a_decimal(cot.get("descuento")), Decimal("0.00")), subtotal)
    iva = utils.a_decimal((subtotal - descuento) * Decimal("0.16")) if cot.get("iva") else Decimal("0.00")
    return {"subtotal": float(subtotal), "descuento": float(descuento), "iva": float(iva),
            "total": float(subtotal - descuento + iva)}


@router.get("/suite/recepcion/{rec_id}/pdf")
def generar_pdf_recepcion(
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

    nombre_negocio = u.nombre
    subtitulo_negocio = f"Tel: {u.telefono_celular or 'N/D'}"
    perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
    if perfil:
        nombre_negocio = perfil.nombre_taller
        subtitulo_negocio = f"{perfil.colonia_region} • {perfil.especialidad} • Tel: {u.telefono_celular or 'N/D'}"

    base_url = _base_publica(request)
    url_orden = f"{base_url}/orden/{rec.token_qr}"
    qr_img = qrcode.make(url_orden)
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format="PNG")
    qr_buf.seek(0)
    rl_qr = RLImage(qr_buf, width=74, height=74)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()

    enc_izq = [
        Paragraph(f"<b>{utils.limpiar_texto_pdf(nombre_negocio.upper())}</b>", styles["Title"]),
        Paragraph(utils.limpiar_texto_pdf(subtitulo_negocio), styles["Normal"]),
        Paragraph(
            f"<b>ORDEN DE RECEPCIÓN Y CHECKLIST — FOLIO: {utils.limpiar_texto_pdf(rec.folio)}</b>",
            styles["Heading4"],
        ),
    ]
    enc_der = [
        rl_qr,
        Paragraph(
            f"<font size='7'><b>ESCANEA TU ORDEN</b><br/>{utils.limpiar_texto_pdf(rec.token_qr)}</font>",
            styles["Normal"],
        ),
    ]
    t_header = Table([[enc_izq, enc_der]], colWidths=[425, 95])
    t_header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("BOX", (1, 0), (1, 0), 0.75, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#f8fafc")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))

    elementos = [t_header, Spacer(1, 10)]

    datos_unidad = [
        ["PROPIETARIO:", utils.limpiar_texto_pdf(rec.cliente_nombre), "INGRESO:", utils.formatear_cancun(rec.fecha_recepcion)],
        ["TELÉFONO:", utils.limpiar_texto_pdf(rec.cliente_telefono or "No registrado"), "PLACAS:", utils.limpiar_texto_pdf(rec.placas or "N/A")],
        ["VEHÍCULO:", utils.limpiar_texto_pdf(rec.vehiculo), "KILOMETRAJE:", utils.limpiar_texto_pdf(rec.kilometraje or "N/A")],
        ["COMBUSTIBLE:", utils.limpiar_texto_pdf(rec.nivel_gasolina), "ESTATUS:", utils.limpiar_texto_pdf((rec.estado or "RECIBIDO").upper())],
    ]
    t_info = Table(datos_unidad, colWidths=[95, 180, 105, 140])
    t_info.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([t_info, Spacer(1, 10)])

    detalles_tabla = [
        ["MOTIVO DE INGRESO / FALLA REPORTADA"],
        [Paragraph(utils.limpiar_texto_pdf(rec.motivo_ingreso), styles["Normal"])],
        ["INVENTARIO DE ACCESORIOS Y PERTENENCIAS"],
        [Paragraph(utils.limpiar_texto_pdf(rec.inventario_unidad or "Sin accesorios marcados"), styles["Normal"])],
        ["INSPECCIÓN EXTERIOR / ZONAS CON OBSERVACIÓN PREVIA"],
        [Paragraph(utils.limpiar_texto_pdf(rec.danos_carroceria or "Sin daños exteriores reportados"), styles["Normal"])],
        ["OBSERVACIONES / NOTAS TÉCNICAS DE AVANCE"],
        [Paragraph(utils.limpiar_texto_pdf(rec.notas_avance or rec.observaciones or "Ninguna"), styles["Normal"])],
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
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([t_det, Spacer(1, 16)])

    try:
        resumen = resumir_cotizacion(json.loads(rec.cotizacion_json or "null"))
    except ValueError:
        resumen = None
    if resumen:
        elementos.extend([
            Paragraph(f"<b>PRESUPUESTO VINCULADO: ${resumen['total']:,.2f} MXN</b>", styles["Heading3"]),
            Spacer(1, 10),
        ])

    if rec.proximo_servicio_fecha or rec.proximo_servicio_nota:
        recordatorio = " • ".join(x for x in (rec.proximo_servicio_fecha, rec.proximo_servicio_nota) if x)
        elementos.extend([
            Paragraph(f"<b>Próximo servicio:</b> {utils.limpiar_texto_pdf(recordatorio)}", styles["Normal"]),
            Spacer(1, 10),
        ])

    celda_firma = "________________________________________"
    if utils.es_url_storage_valida(rec.firma_cliente):
        try:
            with urllib.request.urlopen(rec.firma_cliente, timeout=5) as resp_f:
                firma_bytes = io.BytesIO(resp_f.read())
                celda_firma = RLImage(firma_bytes, width=145, height=44)
        except Exception:
            pass

    t_firmas = Table(
        [
            [celda_firma, "________________________________________"],
            ["FIRMA DE CONFORMIDAD DEL CLIENTE", "FIRMA Y SELLO DE RECEPCIÓN DEL TALLER"],
        ],
        colWidths=[260, 260],
    )
    t_firmas.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 1), (-1, 1), 8),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.HexColor("#475569")),
    ]))
    elementos.append(t_firmas)

    doc.build(elementos)
    buffer.seek(0)
    folio_safe = utils.sanitizar_filename(rec.folio, "Recepcion")
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Recepcion_{folio_safe}.pdf"'},
    )


@router.post("/cotizacion/pdf", dependencies=[Depends(security.exigir_csrf_json)])
def generar_pdf_cotizacion(
    payload: dict = Body(...),
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Vendedor", "Mecanico"])),
):
    if not utils.validar_licencia_suite(u):
        raise HTTPException(status_code=403, detail="Requiere licencia Suite Taller activa")

    try:
        for it in payload.get("items", []):
            float(it.get("cantidad") or 1), float(it.get("precio_unitario") or 0)
    except (AttributeError, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Revisa las cantidades y precios de la cotización")

    cliente = str(payload.get("cliente", "Cliente Mostrador")).strip()[:100]
    telefono = str(payload.get("telefono", "")).strip()[:30]
    vehiculo = str(payload.get("vehiculo", "Vehículo en Diagnóstico")).strip()[:100]
    placas = str(payload.get("placas", "")).strip().upper()[:20]
    notas = str(payload.get("notas", "")).strip()[:400]
    folio = str(payload.get("folio", "")).strip()[:30] or f"COT-{uuid.uuid4().hex[:6].upper()}"
    incluir_iva = bool(payload.get("iva", False))
    descuento_monto = max(Decimal("0.00"), utils.a_decimal(payload.get("descuento", 0)))
    items = payload.get("items", [])

    if not items or not isinstance(items, list):
        raise HTTPException(status_code=400, detail="Agrega al menos una partida a la cotización")

    nombre_negocio = "AUTOSTOCK MAYAB"
    subtitulo_negocio = f"Cancún, Quintana Roo • Tel: {u.telefono_celular or 'N/D'}"
    perfil = db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == u.id).first()
    if perfil:
        nombre_negocio = perfil.nombre_taller
        subtitulo_negocio = f"{perfil.colonia_region} • {perfil.especialidad} • Tel: {u.telefono_celular or 'N/D'}"

    filas_tabla = [["CANT.", "DESCRIPCIÓN DE REFACCIÓN O SERVICIO", "P. UNITARIO", "IMPORTE"]]
    subtotal = Decimal("0.00")

    for it in items[:40]:
        if not isinstance(it, dict):
            raise HTTPException(status_code=400, detail="Partida no válida")
        try:
            cant = max(1, min(999, int(float(it.get("cantidad") or 1))))
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="Cantidad no válida")
        desc = utils.limpiar_texto_pdf(str(it.get("descripcion", "Concepto")).strip()[:180])
        pu = utils.a_decimal(it.get("precio_unitario", 0))
        importe = (pu * Decimal(cant)).quantize(Decimal("0.01"))
        subtotal += importe
        filas_tabla.append([str(cant), desc, f"${pu:,.2f}", f"${importe:,.2f}"])

    if descuento_monto > subtotal:
        descuento_monto = subtotal
    base_gravable = subtotal - descuento_monto
    iva_monto = (base_gravable * Decimal("0.16")).quantize(Decimal("0.01")) if incluir_iva else Decimal("0.00")
    total = base_gravable + iva_monto

    cotizacion_serializada = json.dumps(payload, ensure_ascii=False)
    if len(cotizacion_serializada) > 25_000:
        raise HTTPException(status_code=413, detail="Cotización demasiado extensa")


    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=32, bottomMargin=32)
    styles = getSampleStyleSheet()

    logo = []
    if perfil and utils.es_url_storage_valida(perfil.logo_taller):
        try:
            with urllib.request.urlopen(perfil.logo_taller, timeout=5) as resp:
                imagen = RLImage(io.BytesIO(resp.read()), width=70, height=70, kind="proportional")
            imagen.wrap(70, 70)
            logo = [imagen]
        except Exception as exc:
            utils.log.warning("No se pudo cargar el logotipo: %s", exc)

    elementos = [
        *logo,
        Paragraph(f"<b>{utils.limpiar_texto_pdf(nombre_negocio.upper())}</b>", styles["Title"]),
        Paragraph(utils.limpiar_texto_pdf(subtitulo_negocio), styles["Normal"]),
        Spacer(1, 8),
        Paragraph(
            f"<b>COTIZACIÓN FORMAL #{utils.limpiar_texto_pdf(folio)}</b> &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"Fecha: {utils.formatear_cancun(utils.ahora_utc())}",
            styles["Normal"],
        ),
        Paragraph(
            f"<b>Cliente:</b> {utils.limpiar_texto_pdf(cliente)} &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Vehículo:</b> {utils.limpiar_texto_pdf(vehiculo)} {utils.limpiar_texto_pdf(placas)}",
            styles["Normal"],
        ),
        Spacer(1, 10),
    ]

    tabla = Table(filas_tabla, colWidths=[45, 315, 80, 80], repeatRows=1)
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.extend([tabla, Spacer(1, 10)])

    totales_filas = [["SUBTOTAL:", f"${subtotal:,.2f} MXN"]]
    if descuento_monto > Decimal("0.00"):
        totales_filas.append(["DESCUENTO:", f"-${descuento_monto:,.2f} MXN"])
    if incluir_iva:
        totales_filas.append(["IVA (16%):", f"${iva_monto:,.2f} MXN"])
    totales_filas.append(["TOTAL NETO:", f"${total:,.2f} MXN"])

    t_tot = Table(totales_filas, colWidths=[430, 90])
    t_tot.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, -1), (-1, -1), 11),
        ("TEXTCOLOR", (0, -1), (-1, -1), colors.HexColor("#065f46")),
        ("PADDING", (0, 0), (-1, -1), 4),
    ]))
    elementos.append(t_tot)

    if notas:
        elementos.extend([
            Spacer(1, 10),
            Paragraph(f"<b>Notas / Condiciones:</b> {utils.limpiar_texto_pdf(notas)}", styles["Normal"]),
        ])

    doc.build(elementos)

    db.add(
        models.CotizacionTaller(
            usuario_id=u.id,
            folio=folio,
            cliente_nombre=cliente,
            cliente_telefono=telefono or None,
            vehiculo=vehiculo,
            placas=placas or None,
            total=total,
            payload_json=cotizacion_serializada,
        )
    )
    db.commit()
    buffer.seek(0)
    folio_safe = utils.sanitizar_filename(folio, "Cotizacion")
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Cotizacion_{folio_safe}.pdf"'},
    )


@router.post("/suite/diagramas/{diag_id}/eliminar", dependencies=[Depends(security.exigir_csrf)])
def eliminar_diagrama_tecnico(
    diag_id: int,
    db: Session = Depends(database.get_db),
    u: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    diagrama = db.get(models.DiagramaTecnico, diag_id)
    if not diagrama:
        return utils.redirigir_alerta("/mostrador?tab=suite&sub=diagramas", "error", "Diagrama no encontrado")
    db.delete(diagrama)
    db.commit()
    return utils.redirigir_alerta("/mostrador?tab=suite&sub=diagramas", "msg", "Diagrama eliminado")


@router.post("/suite/diagramas/crear", dependencies=[Depends(security.exigir_csrf)])
def crear_diagrama_tecnico(
    marca: str = Form(...),
    modelo: str = Form(...),
    ano_rango: str = Form(...),
    motor: str = Form(""),
    sistema: str = Form(...),
    titulo: str = Form(...),
    url_recurso: str = Form(...),
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    url_limpia = url_recurso.strip()[:600]
    if not url_limpia.startswith("https://"):
        return utils.redirigir_alerta(
            "/mostrador?tab=suite&sub=diagramas", "error", "El enlace debe iniciar con https://"
        )

    db.add(
        models.DiagramaTecnico(
            marca=marca.strip()[:80],
            modelo=modelo.strip()[:100],
            ano_rango=ano_rango.strip()[:40],
            motor=motor.strip()[:80] or None,
            sistema=sistema.strip()[:100],
            titulo=titulo.strip()[:180],
            url_recurso=url_limpia,
        )
    )
    utils.registrar_auditoria(db, admin.id, "ALTA_DIAGRAMA", f"{marca} {modelo} - {titulo}")
    db.commit()
    return utils.redirigir_alerta(
        "/mostrador?tab=suite&sub=diagramas", "msg", "Diagrama técnico agregado a la bóveda"
    )


@router.get("/orden/{token_qr}", response_class=HTMLResponse)
def vista_publica_orden_qr(
    token_qr: str,
    request: Request,
    db: Session = Depends(database.get_db),
):
    token_limpio = re.sub(r"[^A-Za-z0-9-]", "", token_qr.strip().upper())[:24]
    rec = None
    if re.fullmatch(r"ASM-(?:[0-9A-F]{6}|[0-9A-F]{16})", token_limpio):
        rec = db.query(models.RecepcionTaller).filter(models.RecepcionTaller.token_qr == token_limpio).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Orden de servicio no encontrada")

    taller_user = db.query(models.Usuario).filter(models.Usuario.id == rec.usuario_id).first()
    perfil_taller = (
        db.query(models.PerfilTaller).filter(models.PerfilTaller.usuario_id == rec.usuario_id).first()
    )

    historial_placas = []
    if rec.placas:
        otros = (
            db.query(models.RecepcionTaller)
            .filter(
                models.RecepcionTaller.usuario_id == rec.usuario_id,
                models.RecepcionTaller.placas == rec.placas,
                models.RecepcionTaller.id != rec.id,
            )
            .order_by(models.RecepcionTaller.id.desc())
            .limit(10)
            .all()
        )
        for o in otros:
            historial_placas.append({
                "folio": o.folio,
                "fecha": utils.formatear_cancun(o.fecha_recepcion, "%d/%m/%Y"),
                "motivo": o.motivo_ingreso,
                "estado": o.estado,
                "kilometraje": o.kilometraje or "",
            })

    try:
        fotos = json.loads(rec.fotos_urls) if rec.fotos_urls else []
    except Exception:
        fotos = []

    try:
        cotizacion = json.loads(rec.cotizacion_json) if rec.cotizacion_json else None
    except Exception:
        cotizacion = None

    resumen = resumir_cotizacion(cotizacion)

    return templates.TemplateResponse(
        "orden_publica.html",
        {
            "request": request,
            "orden": {
                "folio": rec.folio,
                "token_qr": rec.token_qr,
                "estado": rec.estado,
                "cliente_nombre": rec.cliente_nombre,
                "vehiculo": rec.vehiculo,
                "placas": rec.placas or "",
                "kilometraje": rec.kilometraje or "",
                "nivel_gasolina": rec.nivel_gasolina,
                "motivo_ingreso": rec.motivo_ingreso,
                "inventario_unidad": rec.inventario_unidad or "",
                "danos_carroceria": rec.danos_carroceria or "",
                "observaciones": rec.observaciones or "",
                "proximo_servicio_fecha": rec.proximo_servicio_fecha or "",
                "proximo_servicio_nota": rec.proximo_servicio_nota or "",
                "notas_avance": rec.notas_avance or "",
                "fotos": fotos,
                "cotizacion": cotizacion,
                "resumen": resumen,
                "fecha": utils.formatear_cancun(rec.fecha_recepcion),
            },
            "taller": {
                "nombre": perfil_taller.nombre_taller if perfil_taller else (taller_user.nombre if taller_user else "Taller Asociado"),
                "zona": perfil_taller.colonia_region if perfil_taller else "Cancún, Q. Roo",
                "especialidad": perfil_taller.especialidad if perfil_taller else "Servicio Automotriz",
                "telefono": utils.normalizar_telefono_mx(taller_user.telefono_celular) if taller_user else "",
                "logo": perfil_taller.logo_taller if perfil_taller else "",
            },
            "historial_placas": historial_placas,
        },
    )


# ─── Bóveda de diagramas en Google Drive ───────────────────────────────────
_DRIVE_TIPOS = {"application/pdf": "pdf", "image/jpeg": "imagen", "image/png": "imagen", "image/webp": "imagen"}
_DRIVE_CARPETA = "application/vnd.google-apps.folder"
_drive_cache: dict = {"ts": 0.0, "marcas": None, "ids": {}}
_drive_lock = threading.Lock()


def usuario_boveda(u: models.Usuario = Depends(security.PermisoRol(["Administrador", "Mecanico", "Vendedor"]))):
    if not utils.validar_licencia_suite(u):
        raise HTTPException(403, "Tu licencia de Suite Taller no está activa")
    return u


def _drive():
    """Cliente nuevo por petición: el de Google no es seguro entre hilos."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    try:
        info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
        credenciales = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive.readonly"])
    except (KeyError, ValueError):
        raise HTTPException(503, "La bóveda de Google Drive no está configurada")
    return build("drive", "v3", credentials=credenciales, cache_discovery=False)


def _hijos(servicio, carpeta: str) -> list[dict]:
    archivos, pagina = [], None
    while True:
        r = servicio.files().list(
            q=f"'{carpeta}' in parents and trashed = false", pageSize=1000, pageToken=pagina,
            fields="nextPageToken, files(id, name, mimeType, size)", orderBy="name",
            supportsAllDrives=True, includeItemsFromAllDrives=True).execute(num_retries=2)
        archivos += r.get("files", [])
        pagina = r.get("nextPageToken")
        if not pagina:
            return archivos


def _catalogo_drive(forzar: bool = False) -> list[dict]:
    with _drive_lock:
        if not forzar and _drive_cache["marcas"] is not None and time.monotonic() - _drive_cache["ts"] < 300:
            return _drive_cache["marcas"]
        raiz = os.getenv("DRIVE_FOLDER_ID", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{10,80}", raiz):
            raise HTTPException(503, "Falta configurar DRIVE_FOLDER_ID")
        servicio, marcas, ids = _drive(), [], {}
        try:
            for marca in (x for x in _hijos(servicio, raiz) if x["mimeType"] == _DRIVE_CARPETA):
                archivos = []
                for hijo in _hijos(servicio, marca["id"]):
                    es_carpeta = hijo["mimeType"] == _DRIVE_CARPETA
                    modelo = hijo["name"] if es_carpeta else "General"
                    for f in (_hijos(servicio, hijo["id"]) if es_carpeta else [hijo]):
                        tipo = _DRIVE_TIPOS.get(f["mimeType"])
                        if tipo:
                            ids[f["id"]] = f["name"]
                            archivos.append({"id": f["id"], "nombre": f["name"], "modelo": modelo, "tipo": tipo,
                                             "mb": round(int(f.get("size", 0)) / 1048576, 2)})
                marcas.append({"marca": marca["name"], "archivos": archivos})
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[DRIVE] Error al leer la bóveda: {exc}")
            raise HTTPException(502, "No se pudo leer Google Drive. Intenta de nuevo")
        _drive_cache.update(ts=time.monotonic(), marcas=marcas, ids=ids)
        return marcas


@router.get("/suite/diagramas/drive-catalogo")
def drive_catalogo(forzar: int = 0, u: models.Usuario = Depends(usuario_boveda)):
    return {"ok": True, "marcas": _catalogo_drive(bool(forzar))}


@router.get("/suite/diagramas/drive-archivo/{file_id}")
def drive_archivo(file_id: str, u: models.Usuario = Depends(usuario_boveda)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,80}", file_id):
        raise HTTPException(400, "Identificador no válido")
    _catalogo_drive()
    if file_id not in _drive_cache["ids"]:  # solo archivos que están dentro de la bóveda
        raise HTTPException(404, "Archivo no encontrado")
    from googleapiclient.http import MediaIoBaseDownload
    servicio = _drive()
    try:
        meta = servicio.files().get(fileId=file_id, fields="size, mimeType", supportsAllDrives=True).execute(num_retries=2)
    except Exception:
        raise HTTPException(502, "No se pudo abrir el archivo en Drive")
    if meta.get("mimeType") not in _DRIVE_TIPOS:
        raise HTTPException(415, "Formato no soportado")

    def bloques():
        memoria = io.BytesIO()
        bajada = MediaIoBaseDownload(memoria, servicio.files().get_media(fileId=file_id, supportsAllDrives=True), chunksize=1024 * 1024)
        listo = False
        while not listo:
            _, listo = bajada.next_chunk(num_retries=2)
            yield memoria.getvalue()
            memoria.seek(0)
            memoria.truncate()

    return StreamingResponse(bloques(), media_type=meta["mimeType"], headers={
        "Content-Length": str(meta["size"]), "Content-Disposition": "inline",
        "Content-Encoding": "identity",  # evita que GZip altere el tamaño y el progreso
        "Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"})
