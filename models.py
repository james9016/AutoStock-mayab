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


class AnuncioMercado(Base):
    __tablename__ = "anuncios_mercado"
    __table_args__ = (
        CheckConstraint("precio >= 0", name="ck_anuncio_precio_no_negativo"),
        CheckConstraint("puja_minima >= 0", name="ck_anuncio_puja_no_negativa"),
    )

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tipo = Column(
        SqlEnum(TipoAnuncioEnum, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=TipoAnuncioEnum.venta_directa,
    )
    categoria = Column(
        SqlEnum(CategoriaMercadoEnum, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=CategoriaMercadoEnum.autos,
    )
    titulo = Column(String(160), nullable=False)
    descripcion = Column(String(1500), nullable=True)
    precio = Column(Numeric(12, 2), nullable=False)
    puja_minima = Column(Numeric(12, 2), nullable=False, default=50.00)
    fotos_urls = Column(String, nullable=True)
    fecha_publicacion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    fecha_fin_subasta = Column(DateTime(timezone=True), nullable=True)
    ganador_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    vendido = Column(Boolean, default=False, nullable=False, index=True)

    autor = relationship(
        "Usuario", foreign_keys=[usuario_id], back_populates="anuncios"
    )
    ganador = relationship("Usuario", foreign_keys=[ganador_id])
    pujas = relationship(
        "PujaSubasta", back_populates="anuncio", cascade="all, delete-orphan"
    )


class PujaSubasta(Base):
    __tablename__ = "pujas_subasta"
    __table_args__ = (
        CheckConstraint("monto > 0", name="ck_puja_monto_positivo"),
    )

    id = Column(Integer, primary_key=True, index=True)
    anuncio_id = Column(
        Integer, ForeignKey("anuncios_mercado.id", ondelete="CASCADE"), nullable=False, index=True
    )
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    monto = Column(Numeric(12, 2), nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    anuncio = relationship("AnuncioMercado", back_populates="pujas")
    postor = relationship("Usuario")


class MensajeMercado(Base):
    __tablename__ = "mensajes_mercado"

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
    contenido = Column(String(600), nullable=False)
    leido = Column(Boolean, default=False, nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    anuncio = relationship("AnuncioMercado")
    remitente = relationship("Usuario", foreign_keys=[remitente_id])
    destinatario = relationship("Usuario", foreign_keys=[destinatario_id])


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
    margen_porcentaje = Column(Numeric(6, 2), nullable=False, default=13.50)
    pin_hash = Column(String(255), nullable=True)
    logo_taller = Column(String, nullable=True)

    usuario = relationship("Usuario", back_populates="perfil_taller")


class SolicitudUrgente(Base):
    __tablename__ = "solicitudes_urgentes"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pieza_buscada = Column(String(180), nullable=False)
    vehiculo_info = Column(String(180), nullable=False)
    detalles = Column(String(600), nullable=True)
    foto_url = Column(String, nullable=True)
    resuelta = Column(Boolean, default=False, nullable=False, index=True)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    solicitante = relationship("Usuario")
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
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False
    )
    precio_ofrecido = Column(Numeric(12, 2), nullable=False)
    comentario = Column(String(400), nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    solicitud = relationship("SolicitudUrgente", back_populates="respuestas")
    oferente = relationship("Usuario")


class RecepcionTaller(Base):
    __tablename__ = "recepciones_taller"
    __table_args__ = (
        Index("ix_recepcion_usuario_estado", "usuario_id", "estado"),
    )

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    folio = Column(String(30), nullable=False, index=True)
    token_qr = Column(String(24), unique=True, nullable=False, index=True)
    estado = Column(String(40), nullable=False, default="Recibido", index=True)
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
    notas_avance = Column(String(1500), nullable=True)
    cotizacion_json = Column(Text, nullable=True)
    proximo_servicio_fecha = Column(String(20), nullable=True)
    proximo_servicio_nota = Column(String(200), nullable=True)
    fotos_urls = Column(String, nullable=True)
    firma_cliente = Column(String, nullable=True)
    fecha_recepcion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class CotizacionTaller(Base):
    __tablename__ = "cotizaciones_taller"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    folio = Column(String(30), nullable=False, index=True)
    cliente_nombre = Column(String(120), nullable=False)
    cliente_telefono = Column(String(25), nullable=True)
    vehiculo = Column(String(120), nullable=False)
    placas = Column(String(30), nullable=True)
    total = Column(Numeric(12, 2), nullable=False, default=0)
    payload_json = Column(Text, nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class DiagramaTecnico(Base):
    __tablename__ = "diagramas_tecnicos"

    id = Column(Integer, primary_key=True, index=True)
    marca = Column(String(80), nullable=False, index=True)
    modelo = Column(String(100), nullable=False, index=True)
    ano_rango = Column(String(40), nullable=False)
    motor = Column(String(80), nullable=True)
    sistema = Column(String(100), nullable=False)
    titulo = Column(String(180), nullable=False)
    url_recurso = Column(String(600), nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class NotificacionUsuario(Base):
    __tablename__ = "notificaciones_usuario"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    titulo = Column(String(120), nullable=False)
    mensaje = Column(String(350), nullable=False)
    enlace = Column(String(200), nullable=True)
    leida = Column(Boolean, default=False, nullable=False, index=True)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class BitacoraAuditoria(Base):
    __tablename__ = "bitacora_auditoria"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    accion = Column(String(80), nullable=False)
    detalles = Column(String(500), nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class DiagnosticoComunidad(Base):
    __tablename__ = "diagnosticos_comunidad"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vehiculo = Column(String(140), nullable=False)
    codigo_obd = Column(String(40), nullable=True, index=True)
    sintoma = Column(String(300), nullable=False)
    solucion_aplicada = Column(String(1200), nullable=False)
    piezas_clave = Column(String(300), nullable=True)
    votos_util = Column(Integer, default=1, nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    autor = relationship("Usuario")


class SesionActiva(Base):
    __tablename__ = "sesiones_activas"

    id = Column(Integer, primary_key=True, index=True)
    session_token = Column(String(64), unique=True, index=True, nullable=False)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rol = Column(String(30), nullable=False, default="Publico")
    vista_actual = Column(String(40), nullable=False, default="catalogo")
    segundos_actividad = Column(Integer, nullable=False, default=0)
    ultimo_latido = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )


class BusquedaLog(Base):
    __tablename__ = "busquedas_log"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    rol = Column(String(30), nullable=False, default="Publico")
    termino = Column(String(160), nullable=True)
    marca = Column(String(80), nullable=True)
    modelo = Column(String(100), nullable=True)
    ano = Column(String(30), nullable=True)
    resultados = Column(Integer, nullable=False, default=0)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )
