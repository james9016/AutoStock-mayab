import enum
from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey, Enum, event, DDL
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()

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
    nombre = Column(String, nullable=False)
    usuario = Column(String, unique=True, nullable=False, index=True)
    contrasena_hash = Column(String, nullable=False)
    rol = Column(Enum(RolEnum, native_enum=False), nullable=False)
    telefono_celular = Column(String, nullable=False)
    foto_perfil = Column(String, nullable=True)
    fecha_registro = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    productos = relationship("Producto", back_populates="dueno")
    ventas = relationship("HistorialVenta", back_populates="vendedor")
    lista_espera = relationship("ListaEspera", back_populates="vendedor")
    auditorias = relationship("BitacoraAuditoria", back_populates="usuario")
    anuncios = relationship("AnuncioMercado", back_populates="autor", cascade="all, delete-orphan")
    garaje = relationship("GarajeUsuario", back_populates="usuario", cascade="all, delete-orphan")
    perfil_taller = relationship("PerfilTaller", back_populates="usuario", uselist=False, cascade="all, delete-orphan")

class Producto(Base):
    __tablename__ = "productos"
    id = Column(Integer, primary_key=True, index=True)
    categoria = Column(Enum(CategoriaEnum, native_enum=False), nullable=False, index=True)
    nombre_refaccion = Column(String, nullable=False, index=True)
    marca = Column(String, nullable=False, index=True)
    modelo = Column(String, nullable=False, index=True)
    ano_grupo = Column(String, nullable=False)
    compatibilidad = Column(String, nullable=True)
    condicion = Column(String, nullable=False, default="Original Usada - Excelente")
    cantidad_disponible = Column(Integer, default=1, nullable=False, index=True)
    ubicacion_fisica = Column(String, nullable=False)
    dueno_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)

    # Esquema de tarifas por nivel de acceso
    precio_real = Column(Float, nullable=False)        # Costo de liquidación al dueño/yonke
    precio_afiliado = Column(Float, nullable=True)     # Tarifa de red para Vendedores / Afiliados
    precio_taller = Column(Float, nullable=True)       # Tarifa preferencial para Mecánicos / Talleres
    precio_sugerido = Column(Float, nullable=False)    # Tarifa Público General

    apartado_hasta = Column(DateTime, nullable=True)
    fecha_ingreso = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    dueno = relationship("Usuario", back_populates="productos")
    imagenes = relationship("ImagenesPieza", back_populates="producto", cascade="all, delete-orphan")
    ventas = relationship("HistorialVenta", back_populates="producto")
    
