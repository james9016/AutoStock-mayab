import io
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session, selectinload

import database
import models
import security
import utils

router = APIRouter(tags=["Analítica BI y Caja"])


def calcular_metricas_bi(db: Session, dias: int) -> dict:
    ahora = utils.ahora_utc()
    desde = ahora - timedelta(days=dias)
    desde_anterior = desde - timedelta(days=dias)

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

    busquedas_raw = (
        db.query(models.BusquedaLog)
        .filter(models.BusquedaLog.fecha >= desde)
        .order_by(models.BusquedaLog.id.desc())
        .limit(3000)
        .all()
    )
    conteo_busquedas: dict[str, dict] = {}
    conteo_sin_res: dict[str, dict] = {}
    for b in busquedas_raw:
        etiqueta = " ".join(filter(None, [b.termino, b.marca, b.modelo, b.ano])).strip()
        clave = utils.normalizar_texto(etiqueta)
        if not clave:
            continue
        if clave not in conteo_busquedas:
            conteo_busquedas[clave] = {"consulta": etiqueta, "total": 0}
        conteo_busquedas[clave]["total"] += 1
        if b.resultados == 0:
            if clave not in conteo_sin_res:
                conteo_sin_res[clave] = {"consulta": etiqueta, "total": 0}
            conteo_sin_res[clave]["total"] += 1

    ventas_periodo = (
        db.query(models.HistorialVenta)
        .options(selectinload(models.HistorialVenta.producto))
        .filter(
            models.HistorialVenta.estado_venta == models.EstadoVentaEnum.Completada,
            models.HistorialVenta.fecha_venta >= desde,
        )
        .all()
    )
    ventas_previas = (
        db.query(models.HistorialVenta)
        .filter(
            models.HistorialVenta.estado_venta == models.EstadoVentaEnum.Completada,
            models.HistorialVenta.fecha_venta >= desde_anterior,
            models.HistorialVenta.fecha_venta < desde,
        )
        .all()
    )
    devoluciones_periodo = (
        db.query(models.HistorialVenta)
        .filter(
            models.HistorialVenta.estado_venta.in_(
                [models.EstadoVentaEnum.Devuelta, models.EstadoVentaEnum.Merma]
            ),
            models.HistorialVenta.fecha_venta >= desde,
        )
        .count()
    )

    ingresos_brutos = sum((utils.a_decimal(v.precio_venta_publico) for v in ventas_periodo), Decimal("0.00"))
    ganancia_neta = sum((utils.a_decimal(v.ganancia_comision) for v in ventas_periodo), Decimal("0.00"))
    ingresos_prev = sum((utils.a_decimal(v.precio_venta_publico) for v in ventas_previas), Decimal("0.00"))
    ganancia_prev = sum((utils.a_decimal(v.ganancia_comision) for v in ventas_previas), Decimal("0.00"))

    def _pct_delta(actual: Decimal, previo: Decimal) -> float:
        if previo <= Decimal("0.00"):
            return 100.0 if actual > Decimal("0.00") else 0.0
        return float(((actual - previo) / previo * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    ticket_prom = (
        (ingresos_brutos / Decimal(len(ventas_periodo))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if ventas_periodo
        else Decimal("0.00")
    )
    margen_promedio_pct = (
        float((ganancia_neta / ingresos_brutos * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        if ingresos_brutos > Decimal("0.00")
        else 0.0
    )

    usuarios_map = {u.id: u.nombre for u in db.query(models.Usuario).all()}
    ventas_por_vendedor: dict[str, dict] = {}
    ventas_por_cat: dict[str, dict] = {}
    ventas_por_pieza: dict[str, dict] = {}
    ventas_por_metodo: dict[str, float] = {"Efectivo": 0.0, "Transferencia": 0.0}
    serie_diaria: dict[str, dict[str, float]] = {}

    for v in ventas_periodo:
        dia_k = utils.formatear_cancun(v.fecha_venta, "%d/%m")
        if dia_k not in serie_diaria:
            serie_diaria[dia_k] = {"ingresos": 0.0, "ganancia": 0.0, "ordenes": 0}
        serie_diaria[dia_k]["ingresos"] += float(utils.a_decimal(v.precio_venta_publico))
        serie_diaria[dia_k]["ganancia"] += float(utils.a_decimal(v.ganancia_comision))
        serie_diaria[dia_k]["ordenes"] += 1

        mp = v.metodo_pago or "Efectivo"
        ventas_por_metodo[mp] = ventas_por_metodo.get(mp, 0.0) + float(utils.a_decimal(v.precio_venta_publico))

        nom_v = usuarios_map.get(v.vendedor_id, f"Operador #{v.vendedor_id}")
        if nom_v not in ventas_por_vendedor:
            ventas_por_vendedor[nom_v] = {"vendedor": nom_v, "ventas": 0, "ingresos": 0.0, "utilidad": 0.0}
        ventas_por_vendedor[nom_v]["ventas"] += 1
        ventas_por_vendedor[nom_v]["ingresos"] += float(utils.a_decimal(v.precio_venta_publico))
        ventas_por_vendedor[nom_v]["utilidad"] += float(utils.a_decimal(v.ganancia_comision))

        if v.producto:
            cat_n = v.producto.categoria.value if hasattr(v.producto.categoria, "value") else str(v.producto.categoria)
            if cat_n not in ventas_por_cat:
                ventas_por_cat[cat_n] = {"categoria": cat_n, "ventas": 0, "ingresos": 0.0}
            ventas_por_cat[cat_n]["ventas"] += 1
            ventas_por_cat[cat_n]["ingresos"] += float(utils.a_decimal(v.precio_venta_publico))

            nom_p = f"{v.producto.nombre_refaccion} ({v.producto.marca})"
            if nom_p not in ventas_por_pieza:
                ventas_por_pieza[nom_p] = {"pieza": nom_p, "ventas": 0, "ingresos": 0.0}
            ventas_por_pieza[nom_p]["ventas"] += 1
            ventas_por_pieza[nom_p]["ingresos"] += float(utils.a_decimal(v.precio_venta_publico))

    activos_all = (
        db.query(models.Producto)
        .filter(models.Producto.cantidad_disponible > 0)
        .order_by(models.Producto.fecha_ingreso.asc())
        .all()
    )
    cap_costo = Decimal("0.00")
    cap_publico = Decimal("0.00")
    rot_sana, rot_media, rot_estancada = 0, 0, 0
    for p in activos_all:
        cap_costo += utils.a_decimal(p.precio_real) * p.cantidad_disponible
        cap_publico += utils.a_decimal(p.precio_sugerido) * p.cantidad_disponible
        dias_p = max(0, (ahora - utils.a_utc_aware(p.fecha_ingreso)).days)
        if dias_p <= 30:
            rot_sana += 1
        elif dias_p <= 90:
            rot_media += 1
        else:
            rot_estancada += 1

    menos_vendidos = [
        {
            "id": p.id,
            "sku": p.sku or f"#{p.id}",
            "pieza": f"{p.nombre_refaccion} ({p.marca} {p.modelo})",
            "dias": max(0, (ahora - utils.a_utc_aware(p.fecha_ingreso)).days),
            "costo": float(utils.a_decimal(p.precio_real)),
            "precio": float(utils.a_decimal(p.precio_sugerido)),
            "ubicacion": p.ubicacion_fisica,
        }
        for p in activos_all[:12]
    ]

    return {
        "ok": True,
        "dias": dias,
        "online_total": len(sesiones_online),
        "online_roles": por_rol_online,
        "sesiones_periodo": total_sesiones,
        "tiempo_promedio_seg": seg_prom,
        "ventas_count": len(ventas_periodo),
        "devoluciones_count": devoluciones_periodo,
        "ingresos_brutos": float(ingresos_brutos),
        "delta_ingresos_pct": _pct_delta(ingresos_brutos, ingresos_prev),
        "ganancia_neta": float(ganancia_neta),
        "delta_ganancia_pct": _pct_delta(ganancia_neta, ganancia_prev),
        "ticket_promedio": float(ticket_prom),
        "margen_promedio_pct": margen_promedio_pct,
        "ventas_por_metodo": ventas_por_metodo,
        "total_busquedas": len(busquedas_raw),
        "busquedas_sin_stock": sum(x["total"] for x in conteo_sin_res.values()),
        "inventario_unidades": sum(p.cantidad_disponible for p in activos_all),
        "capital_costo": float(cap_costo),
        "capital_publico": float(cap_publico),
        "rotacion": {"sana": rot_sana, "media": rot_media, "estancada": rot_estancada},
        "top_buscados": sorted(conteo_busquedas.values(), key=lambda x: x["total"], reverse=True)[:10],
        "top_oportunidades": sorted(conteo_sin_res.values(), key=lambda x: x["total"], reverse=True)[:10],
        "top_vendidos": sorted(ventas_por_pieza.values(), key=lambda x: x["ventas"], reverse=True)[:8],
        "top_categorias": sorted(ventas_por_cat.values(), key=lambda x: x["ingresos"], reverse=True)[:8],
        "top_vendedores": sorted(ventas_por_vendedor.values(), key=lambda x: x["ingresos"], reverse=True)[:8],
        "menos_vendidos": menos_vendidos,
        "serie_diaria": [{"fecha": k, **val} for k, val in list(serie_diaria.items())[-15:]],
    }


@router.get("/api/analytics/dashboard")
def analytics_dashboard_admin(
    rango: str = "30d",
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    dias_map = {"7d": 7, "30d": 30, "90d": 90, "max": 3650}
    return JSONResponse(calcular_metricas_bi(db, dias_map.get(rango, 30)))


@router.get("/api/analytics/exportar/excel")
def exportar_analytics_excel(
    rango: str = "30d",
    db: Session = Depends(database.get_db),
    admin: models.Usuario = Depends(security.PermisoRol(["Administrador"])),
):
    dias_map = {"7d": 7, "30d": 30, "90d": 90, "max": 3650}
    dias = dias_map.get(rango, 30)
    data = calcular_metricas_bi(db, dias)

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Resumen Ejecutivo"
    ws1.append(["REPORTE INTELIGENCIA DE NEGOCIO — AUTOSTOCK MAYAB CANCÚN"])
    ws1.append(["Periodo analizado", f"Últimos {dias} días", "Generado", utils.formatear_cancun(utils.ahora_utc())])
    ws1.append([])
    ws1.append(["Indicador KPI", "Valor"])
    ws1.append(["Ingresos Brutos ($ MXN)", data["ingresos_brutos"]])
    ws1.append(["Variación Ingresos vs Periodo Previo (%)", data["delta_ingresos_pct"]])
    ws1.append(["Ganancia Neta ($ MXN)", data["ganancia_neta"]])
    ws1.append(["Margen Promedio (%)", data["margen_promedio_pct"]])
    ws1.append(["Ticket Promedio ($ MXN)", data["ticket_promedio"]])
    ws1.append(["Ventas Completadas", data["ventas_count"]])
    ws1.append(["Devoluciones / Mermas", data["devoluciones_count"]])
    ws1.append(["Capital en Bodega (Costo $)", data["capital_costo"]])
    ws1.append(["Capital en Bodega (Público $)", data["capital_publico"]])
    ws1.append(["Búsquedas Totales", data["total_busquedas"]])
    ws1.append(["Búsquedas Sin Stock", data["busquedas_sin_stock"]])

    ws2 = wb.create_sheet("Categorías y Operadores")
    ws2.append(["Categoría", "Unidades Vendidas", "Ingresos ($ MXN)"])
    for c in data["top_categorias"]:
        ws2.append([utils.limpiar_celda_excel(c["categoria"]), c["ventas"], c["ingresos"]])
    ws2.append([])
    ws2.append(["Operador / Vendedor", "Ventas", "Ingresos ($ MXN)", "Utilidad ($)"])
    for v in data["top_vendedores"]:
        ws2.append([utils.limpiar_celda_excel(v["vendedor"]), v["ventas"], v["ingresos"], v["utilidad"]])

    ws3 = wb.create_sheet("Demanda e Inventario")
    ws3.append(["Búsqueda Sin Stock (Oportunidad Compra)", "Consultas"])
    for op in data["top_oportunidades"]:
        ws3.append([utils.limpiar_celda_excel(op["consulta"]), op["total"]])
    ws3.append([])
    ws3.append(["Folio / SKU", "Refacción Estancada", "Días", "Costo ($)", "Público ($)", "Ubicación"])
    for m in data["menos_vendidos"]:
        ws3.append([
            utils.limpiar_celda_excel(m["sku"]),
            utils.limpiar_celda_excel(m["pieza"]),
            m["dias"],
            m["costo"],
            m["precio"],
            utils.limpiar_celda_excel(m["ubicacion"]),
        ])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    rango_safe = utils.sanitizar_filename(rango, "30d")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Analitica_BI_AutoStock_{rango_safe}.xlsx"'},
    )
