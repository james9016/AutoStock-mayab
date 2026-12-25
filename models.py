import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum as SqlEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    event,
    text,
)
from sqlalchemy.orm import relationship

from database import Base


class RolEnum(str, enum.Enum):
    Administrador = "Administrador"
    Vendedor = "Vendedor"
    Mecanico = "Mecanico"
    Publico_General = "Publico_General"


class CategoriaEnum(str, enum.Enum):
    carroceria = "Carrocería y Colisión"
    motor = "Motor y Tren Motriz"
    suspension = "Suspensión y Dirección"
    electrico = "Eléctrico y Electrónica"
    frenos = "Frenos y Ruedas"
    interiores = "Interiores y Confort"
    enfriamiento = "Enfriamiento y A/C"
    varios = "Accesorios y Varios"


class EstadoVentaEnum(str, enum.Enum):
    Completada = "Completada"
    Devuelta = "Devuelta"
    Merma = "Merma"
    Cancelada = "Cancelada"


class TipoAnuncioEnum(str, enum.Enum):
    venta_directa = "venta_directa"
    subasta = "subasta"


class CategoriaMercadoEnum(str, enum.Enum):
    autos = "Autos"
    motos = "Motos"
    refacciones = "Refacciones"
    herramientas = "Herramientas"
    servicios = "Servicios"


class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String(120), nullable=False)
    usuario = Column(String(50), unique=True, index=True, nullable=False)
    contrasena_hash = Column(String(255), nullable=False)
    rol = Column(SqlEnum(RolEnum), nullable=False, default=RolEnum.Publico_General)
    telefono_celular = Column(String(25), nullable=False)
    foto_perfil = Column(String, nullable=True)
    strikes_subasta = Column(Integer, nullable=False, default=0)
    plan_membresia = Column(String(30), nullable=False, default="gratuito")
    membresia_hasta = Column(DateTime(timezone=True), nullable=True)
    fecha_registro = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    productos = relationship(
        "Producto",
        foreign_keys="[Producto.propietario_id]",
        back_populates="propietario",
    )
    ventas = relationship(
        "HistorialVenta",
        foreign_keys="[HistorialVenta.vendedor_id]",
        back_populates="vendedor",
    )
    anuncios = relationship(
        "AnuncioMercado",
        foreign_keys="[AnuncioMercado.usuario_id]",
        back_populates="autor",
    )
    perfil_taller = relationship(
        "PerfilTaller",
        uselist=False,
        back_populates="usuario",
        cascade="all, delete-orphan",
    )


class Producto(Base):
    __tablename__ = "productos"
    __table_args__ = (
        CheckConstraint("cantidad_disponible >= 0", name="ck_prod_stock_no_negativo"),
        CheckConstraint("precio_real >= 0", name="ck_prod_precio_real_no_negativo"),
        CheckConstraint("precio_sugerido >= 0", name="ck_prod_precio_sugerido_no_negativo"),
        Index("ix_prod_marca_modelo_stock", "marca", "modelo", "cantidad_disponible"),
    )

    id = Column(Integer, primary_key=True, index=True)
    sku = Column(String(40), nullable=True, index=True)
    nombre_refaccion = Column(String(180), index=True, nullable=False)
    marca = Column(String(80), index=True, nullable=False)
    modelo = Column(String(100), index=True, nullable=False)
    ano = Column(String(50), index=True, nullable=False)
    compatibilidad = Column(String(1500), nullable=True)
    categoria = Column(
        SqlEnum(CategoriaEnum), nullable=False, default=CategoriaEnum.varios
    )
    precio_real = Column(Numeric(12, 2), nullable=False)
    precio_sugerido = Column(Numeric(12, 2), nullable=False)
    precio_taller = Column(Numeric(12, 2), nullable=True)
    precio_afiliado = Column(Numeric(12, 2), nullable=True)
    cantidad_disponible = Column(Integer, default=1, nullable=False)
    ubicacion_fisica = Column(String(120), nullable=False, default="Bodega Principal")
    condicion = Column(String(30), nullable=False, default="Seminuevo")
    url_imagen = Column(String, nullable=True)
    respaldo_url = Column(String, nullable=True)
    es_propietario = Column(Boolean, default=True, nullable=False)
    propietario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    apartado_hasta = Column(DateTime(timezone=True), nullable=True)
    apartado_por_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    fecha_ingreso = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    propietario = relationship(
        "Usuario", foreign_keys=[propietario_id], back_populates="productos"
    )
    apartado_por = relationship("Usuario", foreign_keys=[apartado_por_id])
    ventas = relationship("HistorialVenta", back_populates="producto")


@event.listens_for(Producto.__table__, "after_create")
def set_producto_id_start(target, connection, **kw):
    if connection.dialect.name == "postgresql":
        connection.execute(text("ALTER SEQUENCE productos_id_seq RESTART WITH 1000;"))


class HistorialVenta(Base):
    __tablename__ = "historial_ventas"
    __table_args__ = (
        Index("ix_ventas_estado_fecha", "estado_venta", "fecha_venta"),
    )

    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(
        Integer, ForeignKey("productos.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vendedor_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    precio_venta_publico = Column(Numeric(12, 2), nullable=False)
    ganancia_comision = Column(Numeric(12, 2), nullable=False)
    saldo_por_cobrar = Column(Numeric(12, 2), nullable=False)
    metodo_pago = Column(String(30), nullable=False, default="Efectivo")
    estado_venta = Column(
        SqlEnum(EstadoVentaEnum), default=EstadoVentaEnum.Completada, nullable=False
    )
    liquidado_admin = Column(Boolean, default=False, nullable=False, index=True)
    fecha_venta = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    producto = relationship("Producto", back_populates="ventas")
    vendedor = relationship(
        "Usuario", foreign_keys=[vendedor_id], back_populates="ventas"
    )


class MovimientoCaja(Base):
    __tablename__ = "movimientos_caja"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    tipo = Column(String(20), nullable=False, default="Egreso")
    concepto = Column(String(250), nullable=False)
    monto = Column(Numeric(12, 2), nullable=False)
    metodo = Column(String(30), nullable=False, default="Efectivo")
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
