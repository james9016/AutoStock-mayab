import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    DDL,
    Enum,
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
    plan_membresia = Column(String(30), default="gratuito", nullable=False)
    membresia_hasta = Column(DateTime(timezone=True), nullable=True)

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
    sku = Column(String(40), index=True, nullable=True)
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
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )
    estado_venta = Column(Enum(EstadoVentaEnum, native_enum=False), nullable=False, index=True)
    precio_costo_dueno = Column(Numeric(12, 2), nullable=False)
    precio_venta_publico = Column(Numeric(12, 2), nullable=False)
    ganancia_comision = Column(Numeric(12, 2), nullable=False)
    liquidado_al_dueno = Column(Boolean, default=False, nullable=False, index=True)
    saldo_por_cobrar = Column(Numeric(12, 2), nullable=False)

    producto = relationship("Producto", back_populates="ventas")
    vendedor = relationship("Usuario", back_populates="ventas")


class ListaEspera(Base):
    __tablename__ = "lista_espera"

    id = Column(Integer, primary_key=True, index=True)
    refaccion_buscada = Column(String(200), nullable=False)
    vendedor_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fecha_registro = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    vendedor = relationship("Usuario", back_populates="lista_espera")


class BitacoraAuditoria(Base):
    __tablename__ = "bitacora_auditoria"
    __table_args__ = (
        Index("ix_bitacora_usuario_accion", "usuario_id", "accion_realizada"),
        Index("ix_bitacora_accion_usuario", "accion_realizada", "usuario_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    accion_realizada = Column(String(500), nullable=False)
    fecha_hora = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    usuario = relationship("Usuario", back_populates="auditorias")


class AnuncioMercado(Base):
    __tablename__ = "anuncios_mercado"
    __table_args__ = (
        CheckConstraint("precio >= 0", name="ck_anuncio_precio_no_negativo"),
        CheckConstraint("puja_actual >= 0", name="ck_anuncio_puja_no_negativa"),
    )

    id = Column(Integer, primary_key=True, index=True)
    titulo = Column(String(160), nullable=False, index=True)
    categoria = Column(
        Enum(
            CategoriaMercadoEnum,
            native_enum=False,
            values_callable=lambda x: [e.value for e in x],
        ),
        nullable=False,
        index=True,
    )
    precio = Column(Numeric(12, 2), nullable=False, default=0)
    descripcion = Column(String(2000), nullable=False)
    zona_cancun = Column(String(120), nullable=False, default="Cancún Centro")
    mostrar_whatsapp = Column(Boolean, default=True, nullable=False)
    url_imagen = Column(String, nullable=True)
    vendido = Column(Boolean, default=False, nullable=False, index=True)
    es_subasta = Column(Boolean, default=False, nullable=False, index=True)
    subasta_fin = Column(DateTime(timezone=True), nullable=True)
    puja_actual = Column(Numeric(12, 2), default=0, nullable=False)
    ganador_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True
    )
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fecha_publicacion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    autor = relationship("Usuario", back_populates="anuncios", foreign_keys=[usuario_id])
    ganador = relationship("Usuario", foreign_keys=[ganador_id])
    pujas = relationship(
        "PujaSubasta", back_populates="anuncio", cascade="all, delete-orphan"
    )
    mensajes = relationship(
        "MensajeMercado", back_populates="anuncio", cascade="all, delete-orphan"
    )
class PujaSubasta(Base):
    __tablename__ = "pujas_subasta"
    __table_args__ = (CheckConstraint("monto > 0", name="ck_puja_monto_positivo"),)

    id = Column(Integer, primary_key=True, index=True)
    anuncio_id = Column(
        Integer, ForeignKey("anuncios_mercado.id", ondelete="CASCADE"), nullable=False, index=True
    )
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    monto = Column(Numeric(12, 2), nullable=False)
    fecha_puja = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    anuncio = relationship("AnuncioMercado", back_populates="pujas")


class MensajeMercado(Base):
    __tablename__ = "mensajes_mercado"
    __table_args__ = (
        Index("ix_mensajes_hilo", "anuncio_id", "remitente_id", "destinatario_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    anuncio_id = Column(
        Integer, ForeignKey("anuncios_mercado.id", ondelete="CASCADE"), nullable=False, index=True
    )
    remitente_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    destinatario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    texto = Column(String(500), nullable=False)
    leido = Column(Boolean, default=False, nullable=False, index=True)
    fecha_envio = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    anuncio = relationship("AnuncioMercado", back_populates="mensajes")


class GarajeUsuario(Base):
    __tablename__ = "garaje_usuarios"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    marca = Column(String(80), nullable=False)
    modelo = Column(String(80), nullable=False)
    ano = Column(String(20), nullable=False)
    apodo = Column(String(100), nullable=True)

    usuario = relationship("Usuario", back_populates="garaje")


class PerfilTaller(Base):
    __tablename__ = "perfiles_taller"
    __table_args__ = (
        CheckConstraint("margen_porcentaje >= 0", name="ck_taller_margen_no_negativo"),
    )

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    nombre_taller = Column(String(150), nullable=False)
    colonia_region = Column(String(150), nullable=False)
    especialidad = Column(String(100), nullable=False, default="Mecánica General")
    margen_porcentaje = Column(Numeric(6, 2), nullable=False, default=15.00)
    pin_hash = Column(String(255), nullable=True)
    logo_taller = Column(String, nullable=True)

    usuario = relationship("Usuario", back_populates="perfil_taller")


class SolicitudUrgente(Base):
    __tablename__ = "solicitudes_urgentes"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    titulo = Column(String(160), nullable=False)
    vehiculo = Column(String(120), nullable=False)
    detalles = Column(String(1000), nullable=False)
    zona_cancun = Column(String(120), nullable=False, default="Cancún")
    url_imagen = Column(String, nullable=True)
    resuelto = Column(Boolean, default=False, nullable=False, index=True)
    fecha_creacion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    respuestas = relationship(
        "RespuestaUrgente", back_populates="solicitud", cascade="all, delete-orphan"
    )


class RespuestaUrgente(Base):
    __tablename__ = "respuestas_urgentes"

    id = Column(Integer, primary_key=True, index=True)
    solicitud_id = Column(
        Integer, ForeignKey("solicitudes_urgentes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    mensaje = Column(String(500), nullable=False)
    precio_ofrecido = Column(Numeric(12, 2), nullable=True)
    fecha_respuesta = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    solicitud = relationship("SolicitudUrgente", back_populates="respuestas")


class DiagnosticoForo(Base):
    __tablename__ = "diagnosticos_foro"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vehiculo = Column(String(120), nullable=False)
    sintoma = Column(String(200), nullable=False)
    descripcion = Column(String(1500), nullable=False)
    solucionado = Column(Boolean, default=False, nullable=False, index=True)
    fecha_creacion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    comentarios = relationship(
        "ComentarioDiagnostico", back_populates="diagnostico", cascade="all, delete-orphan"
    )


class ComentarioDiagnostico(Base):
    __tablename__ = "comentarios_diagnostico"

    id = Column(Integer, primary_key=True, index=True)
    diagnostico_id = Column(
        Integer, ForeignKey("diagnosticos_foro.id", ondelete="CASCADE"), nullable=False, index=True
    )
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    comentario = Column(String(1000), nullable=False)
    fecha_comentario = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    diagnostico = relationship("DiagnosticoForo", back_populates="comentarios")

class RecepcionTaller(Base):
    __tablename__ = "recepciones_taller"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    folio = Column(String(30), nullable=False, index=True)
    cliente_nombre = Column(String(120), nullable=False)
    cliente_telefono = Column(String(25), nullable=True)
    vehiculo = Column(String(120), nullable=False)
    placas = Column(String(30), nullable=True, index=True)
    kilometraje = Column(String(30), nullable=True)
    nivel_gasolina = Column(String(20), nullable=False, default="1/2")
    motivo_ingreso = Column(String(500), nullable=False)
    inventario_unidad = Column(String(1000), nullable=True)
    danos_carroceria = Column(String(1500), nullable=True)
    observaciones = Column(String(1000), nullable=True)
    fotos_urls = Column(String, nullable=True)
    firma_cliente = Column(String, nullable=True)
    fecha_recepcion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class BusquedaLog(Base):
    __tablename__ = "busquedas_log"

    id = Column(Integer, primary_key=True, index=True)
    termino = Column(String(120), index=True, nullable=True)
    marca = Column(String(60), index=True, nullable=True)
    modelo = Column(String(60), index=True, nullable=True)
    ano = Column(String(20), nullable=True)
    resultados = Column(Integer, nullable=False, default=0)
    rol_usuario = Column(String(40), nullable=False, default="Publico")
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )


class SesionActiva(Base):
    __tablename__ = "sesiones_activas"

    id = Column(Integer, primary_key=True, index=True)
    session_token = Column(String(80), unique=True, index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    rol = Column(String(40), nullable=False, default="Publico")
    vista_actual = Column(String(40), nullable=False, default="inicio")
    inicio_sesion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    ultimo_latido = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )
    segundos_actividad = Column(Integer, nullable=False, default=0)


# Modifica la secuencia de PostgreSQL para arrancar folios de productos desde 1000

event.listen(
    Producto.__table__,
    "after_create",
    DDL("ALTER SEQUENCE productos_id_seq RESTART WITH 1000;").execute_if(dialect="postgresql"),
    )
