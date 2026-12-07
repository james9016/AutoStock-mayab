import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    DDL,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    event,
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
    iluminacion = "Iluminación"
    motor = "Motor y Componentes"
    accesorios = "Accesorios de Motor"
    transmision = "Transmisión y Tren Motriz"
    suspension = "Suspensión y Dirección"
    frenos = "Sistema de Frenos"
    enfriamiento = "Enfriamiento y Calefacción"
    escape = "Escape y Combustible"
    electrica = "Eléctrica y Módulos"
    interiores = "Interiores y Plásticos"
    cristales = "Cristales y Vidrios"
    llantas = "Llantas y Rines"
    seguridad = "Seguridad (Airbags)"
    audio = "Audio e Infoentretenimiento"


class EstadoVentaEnum(str, enum.Enum):
    Pendiente = "Pendiente"
    Completada = "Completada"
    Cancelada_Devuelta = "Cancelada/Devuelta"


class CategoriaMercadoEnum(str, enum.Enum):
    vehiculos = "Vehículos"
    autos = "Autos para Reparar"
    herramientas = "Herramientas y Equipo de Taller"
    rines_llantas = "Rines, Llantas y Accesorios"
    otros = "Otros"


class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String(120), nullable=False)
    usuario = Column(String(60), unique=True, nullable=False, index=True)
    contrasena_hash = Column(String(255), nullable=False)
    rol = Column(Enum(RolEnum, native_enum=False), nullable=False, index=True)
    telefono_celular = Column(String(25), nullable=False, index=True)
    foto_perfil = Column(String, nullable=True)
    fecha_registro = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    productos = relationship(
        "Producto", back_populates="dueno", foreign_keys="Producto.dueno_id"
    )
    ventas = relationship("HistorialVenta", back_populates="vendedor")
    lista_espera = relationship("ListaEspera", back_populates="vendedor")
    auditorias = relationship("BitacoraAuditoria", back_populates="usuario")
    anuncios = relationship(
        "AnuncioMercado",
        back_populates="autor",
        foreign_keys="AnuncioMercado.usuario_id",
        cascade="all, delete-orphan",
    )
    garaje = relationship(
        "GarajeUsuario", back_populates="usuario", cascade="all, delete-orphan"
    )
    perfil_taller = relationship(
        "PerfilTaller", back_populates="usuario", uselist=False, cascade="all, delete-orphan"
    )


class Producto(Base):
    __tablename__ = "productos"
    __table_args__ = (
        CheckConstraint("cantidad_disponible >= 0", name="ck_producto_stock_no_negativo"),
        CheckConstraint("precio_real >= 0", name="ck_producto_precio_real_no_negativo"),
        CheckConstraint("precio_sugerido > 0", name="ck_producto_precio_sugerido_positivo"),
        Index("ix_producto_busqueda_activa", "cantidad_disponible", "categoria", "marca"),
    )

    id = Column(Integer, primary_key=True, index=True)
    categoria = Column(Enum(CategoriaEnum, native_enum=False), nullable=False, index=True)
    nombre_refaccion = Column(String(180), nullable=False, index=True)
    marca = Column(String(80), nullable=False, index=True)
    modelo = Column(String(80), nullable=False, index=True)
    ano_grupo = Column(String(40), nullable=False)
    compatibilidad = Column(String(300), nullable=True)
    condicion = Column(String(180), nullable=False, default="Original Usada - Excelente")
    cantidad_disponible = Column(Integer, default=1, nullable=False, index=True)
    ubicacion_fisica = Column(String(150), nullable=False)
    dueno_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True
    )

    # Esquema de tarifas con precisión decimal exacta
    precio_real = Column(Numeric(12, 2), nullable=False)
    precio_afiliado = Column(Numeric(12, 2), nullable=True)
    precio_taller = Column(Numeric(12, 2), nullable=True)
    precio_sugerido = Column(Numeric(12, 2), nullable=False)

    apartado_hasta = Column(DateTime(timezone=True), nullable=True)
    apartado_por_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    fecha_ingreso = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    dueno = relationship("Usuario", back_populates="productos", foreign_keys=[dueno_id])
    apartado_por = relationship("Usuario", foreign_keys=[apartado_por_id])
    imagenes = relationship(
        "ImagenesPieza", back_populates="producto", cascade="all, delete-orphan"
    )
    ventas = relationship("HistorialVenta", back_populates="producto")


class ImagenesPieza(Base):
    __tablename__ = "imagenes_pieza"

    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(
        Integer, ForeignKey("productos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url_imagen = Column(String, nullable=False)

    producto = relationship("Producto", back_populates="imagenes")


class HistorialVenta(Base):
    __tablename__ = "historial_ventas"
    __table_args__ = (
        CheckConstraint("precio_costo_dueno >= 0", name="ck_venta_costo_no_negativo"),
        CheckConstraint("precio_venta_publico >= 0", name="ck_venta_precio_no_negativo"),
        Index("ix_ventas_liquidacion", "liquidado_al_dueno", "estado_venta"),
    )

    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(
        Integer, ForeignKey("productos.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vendedor_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    fecha_venta = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    estado_venta = Column(Enum(EstadoVentaEnum, native_enum=False), nullable=False, index=True)
    precio_costo_dueno = Column(Numeric(12, 2), nullable=False)
    precio_venta_publico = Column(Numeric(12, 2), nullable=False)
    ganancia_comision = Column(Numeric(12, 2), nullable=False)
    liquidado_al_dueno = Column(Boolean, default=False, nullable=False, index=True)
    saldo_por_cobrar = Column(Numeric(12, 2), nullable=False)

    producto = relationship("Producto", back_populates="ventas")
    vendedor = relationship("Usuario", back_populates="ventas")
    
