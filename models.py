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
