"""Catálogo técnico: vehículos, ficha de pieza con SKU, compatibilidad, inventario y reportes."""
import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, func, or_
from sqlalchemy.orm import Session
import database, models, security, utils

def _fk(t): return ForeignKey(t + ".id", ondelete="CASCADE")

class Vehiculo(database.Base):
    __tablename__ = "cat_vehiculos"
    id = Column(Integer, primary_key=True)
    marca = Column(String(50), nullable=False, index=True)
    modelo = Column(String(60), nullable=False, index=True)
    anio = Column(Integer, nullable=False, index=True)
    version = Column(String(60), default="")
    motor_litros = Column(String(10), default="")
    cilindros = Column(Integer)
    motor_codigo = Column(String(30), default="", index=True)
    transmision = Column(String(30), default="")
    traccion = Column(String(20), default="")
    combustible = Column(String(20), default="")

class FichaPieza(database.Base):
    __tablename__ = "cat_fichas"
    producto_id = Column(Integer, _fk("productos"), primary_key=True)
    subcategoria = Column(String(50), default="")
    marca_pieza = Column(String(50), default="", index=True)
    numero_parte = Column(String(60), default="", index=True)
    proveedor = Column(String(100), default="", index=True)
    descripcion = Column(Text, default="")
    estado = Column(String(20), default="usado")
    stock_minimo = Column(Integer, default=1)
    sku = Column(String(120), unique=True)

class Compatibilidad(database.Base):
    __tablename__ = "cat_compatibilidad"
    producto_id = Column(Integer, _fk("productos"), primary_key=True)
    vehiculo_id = Column(Integer, _fk("cat_vehiculos"), primary_key=True)

class Equivalencia(database.Base):
    __tablename__ = "cat_equivalencias"
    producto_id = Column(Integer, _fk("productos"), primary_key=True)
    equivalente_id = Column(Integer, _fk("productos"), primary_key=True)

class Movimiento(database.Base):
    __tablename__ = "cat_movimientos"
    id = Column(Integer, primary_key=True)
    producto_id = Column(Integer, _fk("productos"), index=True)
    usuario_id = Column(Integer)
    cantidad = Column(Integer, nullable=False)
    motivo = Column(String(200), nullable=False)
    fecha = Column(DateTime(timezone=True), server_default=func.now())

GARANTIA_DIAS = {models.CategoriaEnum.electrica: 30}

class Garantia(database.Base):
    __tablename__ = "cat_garantias"
    venta_id = Column(Integer, _fk("historial_ventas"), primary_key=True)
    usuario_id = Column(Integer)
    motivo = Column(String(300), nullable=False)
    fecha = Column(DateTime(timezone=True), server_default=func.now())

class Reclamo(BaseModel):
    motivo: str = Field(min_length=3, max_length=300)

class VehiculoIn(BaseModel):
    marca: str = Field(min_length=1, max_length=50)
    modelo: str = Field(min_length=1, max_length=60)
    anio: int = Field(ge=1900, le=2100)
    version: str = Field("", max_length=60)
    motor_litros: str = Field("", max_length=10)
    cilindros: int | None = Field(None, ge=1, le=16)
    motor_codigo: str = Field("", max_length=30)
    transmision: str = Field("", max_length=30)
    traccion: str = Field("", max_length=20)
    combustible: str = Field("", max_length=20)

class FichaIn(BaseModel):
    subcategoria: str = Field("", max_length=50)
    marca_pieza: str = Field("", max_length=50)
    numero_parte: str = Field("", max_length=60)
    proveedor: str = Field("", max_length=100)
    descripcion: str = Field("", max_length=2000)
    estado: str = Field("usado", pattern="^(nuevo|usado|remanufacturado)$")
    stock_minimo: int = Field(1, ge=0, le=100000)

class Ajuste(BaseModel):
    cantidad: int = Field(ge=-10000, le=10000)
    motivo: str = Field(min_length=3, max_length=200)

PERSONAL = ("Administrador", "Vendedor", "Almacen", "Supervisor")

def lector(u=Depends(security.obtener_usuario_actual)):
    if not u: raise HTTPException(401, "Inicia sesión")
    if u.rol.value not in PERSONAL: raise HTTPException(403, "Sin permiso")
    return u

def _solo(*roles):
    def dep(u=Depends(lector)):
        if u.rol.value not in roles: raise HTTPException(403, "Sin permiso")
        return u
    return dep

inventario = _solo("Administrador", "Almacen")
reportes = _solo("Administrador", "Supervisor")
comercial = _solo("Administrador", "Vendedor")

def _visible(piezas, u):
    """Almacén y Supervisor no ven precios en el catálogo."""
    if u.rol.value in ("Almacen", "Supervisor"):
        for p in piezas: p.pop("precio_compra"), p.pop("precio_venta")
    return piezas

def admin(u=Depends(lector)):
    if u.rol != models.RolEnum.Administrador: raise HTTPException(403, "Solo administrador")
    return u

router = APIRouter(prefix="/api", tags=["catalogo"])
DB = Depends(database.get_db)
paginas = APIRouter()
templates = Jinja2Templates(directory="templates")

@paginas.get("/catalogo")
def pantalla(request: Request, u=Depends(security.obtener_usuario_actual)):
    if not u or u.rol.value not in PERSONAL:
        return RedirectResponse("/mostrador", status_code=303)
    return templates.TemplateResponse(request=request, name="catalogo.html", context={"es_admin": u.rol == models.RolEnum.Administrador, "rol": u.rol.value, "csrf_token": security.generar_token_csrf(str(u.id)),
        "categorias": [c.value for c in models.CategoriaEnum]})
P, F, V, C = models.Producto, FichaPieza, Vehiculo, Compatibilidad

def _o404(db, modelo, id):
    obj = db.get(modelo, id)
    if not obj: raise HTTPException(404, "No encontrado")
    return obj

def _dic(o): return {c.name: getattr(o, c.name) for c in o.__table__.columns}

def _sku(db, pid):
    """CAT-SUBCAT-MARCA-NUMPARTE-AÑOS-MOTOR; agrega el id si ya existe."""
    p, f = db.get(P, pid), db.get(F, pid)
    if not f: return
    autos = db.query(V).join(C, C.vehiculo_id == V.id).filter(C.producto_id == pid).all()
    cod = lambda s, n: re.sub(r"[^A-Z0-9.]", "", (s or "").upper())[:n] or "GEN"
    anios = sorted({v.anio for v in autos})
    motores = sorted({v.motor_litros.upper().rstrip("L") + "L" for v in autos if v.motor_litros})
    partes = [cod(p.categoria.name, 3), cod(f.subcategoria, 3), cod(f.marca_pieza, 3), cod(f.numero_parte, 30),
              "-".join(map(str, dict.fromkeys([anios[0], anios[-1]]))) if anios else "GEN",
              motores[0] if len(motores) == 1 else ("MULTI" if motores else "GEN")]
    sku = "-".join(partes)[:105]
    if db.query(F).filter(F.sku == sku, F.producto_id != pid).first(): sku += f"-{pid}"
    f.sku = sku
    p.sku = sku[:40]

def _pieza(db, p):
    f = db.get(F, p.id)
    return {"id": p.id, "nombre": p.nombre_refaccion, "categoria": p.categoria.value, "marca_vehiculo": p.marca,
            "modelo": p.modelo, "ubicacion": p.ubicacion_fisica, "existencia": p.cantidad_disponible,
            "precio_compra": float(p.precio_real), "precio_venta": float(p.precio_sugerido),
            "ficha": _dic(f) if f else None}

@router.get("/vehiculos")
def vehiculos(marca: str = "", modelo: str = "", anio: int | None = None, motor: str = "", db: Session = DB, u=Depends(lector)):
    q = db.query(V)
    if marca: q = q.filter(V.marca.ilike(f"%{marca}%"))
    if modelo: q = q.filter(V.modelo.ilike(f"%{modelo}%"))
    if anio: q = q.filter(V.anio == anio)
    if motor: q = q.filter(or_(V.motor_litros.ilike(f"%{motor}%"), V.motor_codigo.ilike(f"%{motor}%")))
    return [_dic(v) for v in q.order_by(V.marca, V.modelo, V.anio).limit(200)]

@router.post("/vehiculos", status_code=201, dependencies=[Depends(security.exigir_csrf_json)])
def crear_vehiculo(d: VehiculoIn, db: Session = DB, u=Depends(admin)):
    v = V(**d.model_dump()); db.add(v); db.commit(); return _dic(v)

@router.put("/vehiculos/{vid}", dependencies=[Depends(security.exigir_csrf_json)])
def editar_vehiculo(vid: int, d: VehiculoIn, db: Session = DB, u=Depends(admin)):
    v = _o404(db, V, vid)
    for k, val in d.model_dump().items(): setattr(v, k, val)
    db.flush()
    for c in db.query(C).filter_by(vehiculo_id=vid): _sku(db, c.producto_id)
    db.commit(); return _dic(v)

@router.delete("/vehiculos/{vid}", dependencies=[Depends(security.exigir_csrf_json)])
def borrar_vehiculo(vid: int, db: Session = DB, u=Depends(admin)):
    v = _o404(db, V, vid)
    ids = [c.producto_id for c in db.query(C).filter_by(vehiculo_id=vid)]
    db.delete(v); db.flush()
    for i in ids: _sku(db, i)
    db.commit(); return {"ok": True}

@router.get("/piezas")
def buscar(q: str = "", categoria: str = "", anio: int | None = None, pagina: int = 1, db: Session = DB, u=Depends(lector)):
    sel = db.query(P).outerjoin(F, F.producto_id == P.id).outerjoin(C, C.producto_id == P.id).outerjoin(V, V.id == C.vehiculo_id)
    for t in q.split()[:6]:
        like = f"%{t}%"
        sel = sel.filter(or_(*[col.ilike(like) for col in (P.nombre_refaccion, P.marca, P.modelo, F.sku, F.numero_parte, F.marca_pieza, V.marca, V.modelo, V.motor_litros, V.motor_codigo)]))
    if categoria: sel = sel.filter(P.categoria.in_([c for c in models.CategoriaEnum if categoria.lower() in c.value.lower()]))
    if anio: sel = sel.filter(V.anio == anio)
    return _visible([_pieza(db, p) for p in sel.distinct().order_by(P.id).offset((max(pagina, 1) - 1) * 50).limit(50)], u)

@router.put("/piezas/{pid}/ficha", dependencies=[Depends(security.exigir_csrf_json)])
def guardar_ficha(pid: int, d: FichaIn, db: Session = DB, u=Depends(admin)):
    p = _o404(db, P, pid)
    f = db.get(F, pid) or F(producto_id=pid)
    for k, val in d.model_dump().items(): setattr(f, k, val.strip() if isinstance(val, str) else val)
    db.add(f); db.flush(); _sku(db, pid)
    utils.registrar_auditoria(db, u.id, "FICHA", f"Pieza {pid}")
    db.commit(); return _pieza(db, p)

@router.post("/compatibilidad/{pid}/{vid}", dependencies=[Depends(security.exigir_csrf_json)])
def ligar(pid: int, vid: int, db: Session = DB, u=Depends(admin)):
    _o404(db, P, pid); _o404(db, V, vid)
    db.merge(C(producto_id=pid, vehiculo_id=vid)); db.flush(); _sku(db, pid); db.commit(); return {"ok": True}

@router.delete("/compatibilidad/{pid}/{vid}", dependencies=[Depends(security.exigir_csrf_json)])
def desligar(pid: int, vid: int, db: Session = DB, u=Depends(admin)):
    db.query(C).filter_by(producto_id=pid, vehiculo_id=vid).delete(); _sku(db, pid); db.commit(); return {"ok": True}

@router.post("/equivalencias/{a}/{b}", dependencies=[Depends(security.exigir_csrf_json)])
def equivaler(a: int, b: int, db: Session = DB, u=Depends(admin)):
    if a == b: raise HTTPException(422, "Elige dos piezas distintas")
    _o404(db, P, a); _o404(db, P, b)
    for x, y in ((a, b), (b, a)): db.merge(Equivalencia(producto_id=x, equivalente_id=y))
    db.commit(); return {"ok": True}

@router.get("/piezas/{pid}/alternativas")
def alternativas(pid: int, db: Session = DB, u=Depends(lector)):
    _o404(db, P, pid)
    ids = db.query(Equivalencia.equivalente_id).filter_by(producto_id=pid)
    return _visible([_pieza(db, p) for p in db.query(P).filter(P.id.in_(ids), P.cantidad_disponible > 0)], u)

@router.post("/inventario/{pid}/ajuste", dependencies=[Depends(security.exigir_csrf_json)])
def ajustar(pid: int, d: Ajuste, db: Session = DB, u=Depends(inventario)):
    p = db.query(P).filter(P.id == pid).with_for_update().first()
    if not p: raise HTTPException(404, "No encontrado")
    if p.cantidad_disponible + d.cantidad < 0: raise HTTPException(422, "La existencia quedaría negativa")
    p.cantidad_disponible += d.cantidad
    db.add(Movimiento(producto_id=pid, usuario_id=u.id, cantidad=d.cantidad, motivo=d.motivo))
    db.commit(); return {"existencia": p.cantidad_disponible}

@router.get("/inventario/movimientos/{pid}")
def movimientos(pid: int, db: Session = DB, u=Depends(lector)):
    H = models.HistorialVenta
    filas = [(m.fecha, f"Ajuste {m.cantidad:+d}", m.motivo) for m in db.query(Movimiento).filter_by(producto_id=pid)]
    filas += [(v.fecha_venta, "Venta", v.estado_venta.value.replace("_", " ")) for v in db.query(H).filter(H.producto_id == pid) if u.rol.value in ("Administrador", "Vendedor")]
    filas.sort(key=lambda x: x[0].replace(tzinfo=None), reverse=True)
    return [{"fecha": f.isoformat(), "tipo": t, "detalle": d} for f, t, d in filas[:100]]

@router.get("/reportes/bajo-stock")
def bajo_stock(db: Session = DB, u=Depends(lector)):
    q = db.query(P).outerjoin(F, F.producto_id == P.id).filter(P.cantidad_disponible <= func.coalesce(F.stock_minimo, 1))
    return _visible([_pieza(db, p) for p in q.order_by(P.cantidad_disponible).limit(200)], u)

@router.get("/reportes/mas-vendidas")
def mas_vendidas(dias: int = 30, db: Session = DB, u=Depends(reportes)):
    H = models.HistorialVenta
    desde = datetime.now(timezone.utc) - timedelta(days=min(max(dias, 1), 3650))
    q = (db.query(P.id, P.nombre_refaccion, func.count(H.id), func.sum(H.precio_venta_publico))
         .join(H, H.producto_id == P.id)
         .filter(H.estado_venta == models.EstadoVentaEnum.Completada, H.fecha_venta >= desde)
         .group_by(P.id, P.nombre_refaccion).order_by(func.count(H.id).desc()).limit(20))
    return [{"id": i, "nombre": n, "unidades": c, "importe": float(t or 0)} for i, n, c, t in q]

@router.get("/reportes/proveedores")
def proveedores(db: Session = DB, u=Depends(reportes)):
    q = db.query(F.proveedor, func.count()).filter(F.proveedor != "").group_by(F.proveedor).order_by(func.count().desc())
    return [{"proveedor": p, "piezas": n} for p, n in q]

@router.get("/piezas/{pid}/vehiculos")
def vehiculos_de_pieza(pid: int, db: Session = DB, u=Depends(lector)):
    return [_dic(v) for v in db.query(V).join(C, C.vehiculo_id == V.id).filter(C.producto_id == pid).order_by(V.anio)]

def _vence(venta):
    dias = GARANTIA_DIAS.get(venta.producto.categoria)
    if not dias: return None
    f = venta.fecha_venta
    return (f if f.tzinfo else f.replace(tzinfo=timezone.utc)) + timedelta(days=dias)

@router.get("/garantias")
def garantias(db: Session = DB, u=Depends(comercial)):
    H = models.HistorialVenta
    q = db.query(H).join(P, P.id == H.producto_id).filter(
        P.categoria.in_(list(GARANTIA_DIAS)), H.estado_venta == models.EstadoVentaEnum.Completada)
    if u.rol != models.RolEnum.Administrador: q = q.filter(H.vendedor_id == u.id)
    salida, ahora = [], datetime.now(timezone.utc)
    for v in q.order_by(H.id.desc()).limit(200):
        g = db.get(Garantia, v.id)
        salida.append({"venta_id": v.id, "pieza": f"#{v.producto_id} {v.producto.nombre_refaccion}",
                       "vence": _vence(v).isoformat(), "vigente": ahora <= _vence(v), "reclamo": g.motivo if g else None})
    return salida

@router.post("/garantias/{venta_id}", status_code=201, dependencies=[Depends(security.exigir_csrf_json)])
def reclamar(venta_id: int, d: Reclamo, db: Session = DB, u=Depends(comercial)):
    v = db.get(models.HistorialVenta, venta_id)
    if not v or (u.rol != models.RolEnum.Administrador and v.vendedor_id != u.id): raise HTTPException(404, "Venta no encontrada")
    vence = _vence(v)
    if v.estado_venta != models.EstadoVentaEnum.Completada or not vence: raise HTTPException(422, "Esta venta no tiene garantía")
    if datetime.now(timezone.utc) > vence: raise HTTPException(422, "La garantía ya venció")
    if db.get(Garantia, venta_id): raise HTTPException(409, "Ya tiene un reclamo registrado")
    db.add(Garantia(venta_id=venta_id, usuario_id=u.id, motivo=d.motivo.strip()))
    utils.registrar_auditoria(db, u.id, "GARANTIA", f"Venta {venta_id}")
    db.commit(); return {"ok": True}

@router.get("/piezas/{pid}/equivalencias")
def ver_equivalencias(pid: int, db: Session = DB, u=Depends(lector)):
    ids = db.query(Equivalencia.equivalente_id).filter_by(producto_id=pid)
    return _visible([_pieza(db, p) for p in db.query(P).filter(P.id.in_(ids))], u)

@router.delete("/equivalencias/{a}/{b}", dependencies=[Depends(security.exigir_csrf_json)])
def quitar_equivalencia(a: int, b: int, db: Session = DB, u=Depends(admin)):
    for x, y in ((a, b), (b, a)): db.query(Equivalencia).filter_by(producto_id=x, equivalente_id=y).delete()
    db.commit(); return {"ok": True}

class AltaPieza(BaseModel):
    nombre: str = Field(min_length=2, max_length=100)
    categoria: models.CategoriaEnum
    marca: str = Field(min_length=1, max_length=50)
    modelo: str = Field(min_length=1, max_length=50)
    ano: str = Field(min_length=2, max_length=20)
    ubicacion: str = Field(min_length=1, max_length=50)
    cantidad: int = Field(ge=1, le=10000)
    dueno_id: int
    precio_real: float = Field(ge=0, le=9999999, allow_inf_nan=False)
    precio_sugerido: float = Field(gt=0, le=9999999, allow_inf_nan=False)

class Ubicacion(BaseModel):
    ubicacion: str = Field(min_length=1, max_length=50)

@router.get("/duenos")
def duenos(db: Session = DB, u=Depends(admin)):
    roles = [models.RolEnum.Administrador, models.RolEnum.Vendedor]
    return [{"id": x.id, "nombre": x.nombre} for x in db.query(models.Usuario).filter(models.Usuario.rol.in_(roles))]

@router.post("/piezas", status_code=201, dependencies=[Depends(security.exigir_csrf_json)])
def alta(d: AltaPieza, db: Session = DB, u=Depends(admin)):
    dueno = db.get(models.Usuario, d.dueno_id)
    if not dueno or dueno.rol.value not in ("Administrador", "Vendedor"): raise HTTPException(422, "Dueño no válido")
    p = P(categoria=d.categoria, nombre_refaccion=d.nombre.strip(), marca=d.marca.strip(), modelo=d.modelo.strip(),
          ano_grupo=d.ano.strip(), ubicacion_fisica=d.ubicacion.strip(), dueno_id=d.dueno_id,
          cantidad_disponible=d.cantidad, precio_real=d.precio_real, precio_sugerido=d.precio_sugerido)
    db.add(p); db.flush()
    utils.registrar_auditoria(db, u.id, "ALTA", f"Pieza {p.id}")
    db.commit(); return {"id": p.id}

@router.put("/piezas/{pid}/ubicacion", dependencies=[Depends(security.exigir_csrf_json)])
def mover(pid: int, d: Ubicacion, db: Session = DB, u=Depends(inventario)):
    p = _o404(db, P, pid)
    db.add(Movimiento(producto_id=pid, usuario_id=u.id, cantidad=0, motivo=f"Ubicación: {p.ubicacion_fisica} → {d.ubicacion}"[:200]))
    p.ubicacion_fisica = d.ubicacion.strip(); db.commit(); return {"ok": True}

@router.get("/ventas/pendientes")
def pendientes(db: Session = DB, u=Depends(reportes)):
    H = models.HistorialVenta
    q = db.query(H).filter(H.estado_venta == models.EstadoVentaEnum.Pendiente).order_by(H.id)
    return [{"id": v.id, "pieza": f"#{v.producto_id} {v.producto.nombre_refaccion}", "importe": float(v.precio_venta_publico)} for v in q]

@router.get("/reportes/rotacion")
def rotacion(dias: int = 30, db: Session = DB, u=Depends(reportes)):
    """Rotación = vendidas / (vendidas + existencia actual)."""
    H = models.HistorialVenta
    desde = datetime.now(timezone.utc) - timedelta(days=min(max(dias, 1), 3650))
    q = (db.query(P.id, P.nombre_refaccion, P.cantidad_disponible, func.count(H.id)).join(H, H.producto_id == P.id)
         .filter(H.estado_venta == models.EstadoVentaEnum.Completada, H.fecha_venta >= desde)
         .group_by(P.id, P.nombre_refaccion, P.cantidad_disponible))
    filas = [{"id": i, "nombre": n, "vendidas": v, "existencia": e, "rotacion": round(100 * v / (v + e))} for i, n, e, v in q]
    return sorted(filas, key=lambda x: (-x["rotacion"], -x["vendidas"]))[:20]

@router.get("/reportes/vehiculos")
def vehiculos_atendidos(db: Session = DB, u=Depends(reportes)):
    R = models.RecepcionTaller
    nombre = func.upper(func.trim(R.vehiculo))
    q = db.query(nombre, func.count(R.id)).group_by(nombre).order_by(func.count(R.id).desc()).limit(20)
    return [{"vehiculo": v, "recepciones": n} for v, n in q]

_CACHE_VIN: dict[str, tuple[float, dict]] = {}
_ALIAS_MODELOS_MX = {"versa note": "Versa", "rogue": "X-Trail", "rabbit": "Golf", "f-150": "F-150"}


def _consultar_vpic(vin: str) -> dict:
    url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json"
    peticion = urllib.request.Request(url, headers={"User-Agent": "AutoStockMayab/1.0"})
    with urllib.request.urlopen(peticion, timeout=6) as resp:
        return json.load(resp)["Results"][0]


@router.get("/vin/{vin}", dependencies=[security.limitar("vin_decode", 30)])
def decodificar_vin(vin: str, u=Depends(security.obtener_usuario_actual)):
    if not u:
        raise HTTPException(401, "Inicia sesión para decodificar un VIN")
    limpio = re.sub(r"[\s-]", "", vin).upper()
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", limpio):
        raise HTTPException(422, "El VIN debe tener 17 caracteres, sin las letras I, O ni Q")
    guardado = _CACHE_VIN.get(limpio)
    if guardado and time.monotonic() - guardado[0] < 86400:
        return guardado[1]
    _CACHE_VIN.pop(limpio, None)
    try:
        d = _consultar_vpic(limpio)
    except (OSError, ValueError, KeyError, IndexError):
        raise HTTPException(502, "No se pudo consultar el VIN. Captura el vehículo a mano o intenta más tarde")
    val = lambda k: str(d.get(k) or "").strip()
    marca = val("Make")
    marca = marca.upper() if marca.upper() in ("BMW", "GMC") else marca.title()
    modelo = _ALIAS_MODELOS_MX.get(val("Model").lower(), val("Model"))
    if not marca or not modelo:
        raise HTTPException(404, "No se encontró información de este VIN")
    motor = []
    try:
        motor.append(f"{float(val('DisplacementL')):.1f}L")
    except ValueError:
        pass
    if val("EngineCylinders"):
        motor.append(f"{val('EngineCylinders')} cil.")
    anio, motor = val("ModelYear"), " ".join(motor)
    info = {"ok": True, "vin": limpio, "marca": marca, "modelo": modelo, "anio": anio, "motor": motor,
            "combustible": val("FuelTypePrimary"),
            "resumen": " ".join(x for x in (marca, modelo, anio, motor) if x),
            "parcial": not (anio and motor)}
    if len(_CACHE_VIN) >= 2000:
        _CACHE_VIN.pop(next(iter(_CACHE_VIN)), None)
    _CACHE_VIN[limpio] = (time.monotonic(), info)
    return info
