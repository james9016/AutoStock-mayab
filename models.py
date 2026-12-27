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
    Almacen = "Almacen"
    Supervisor = "Supervisor"


class CategoriaEnum(str, enum.Enum):
    carroceria = "Carrocería y Colisión"
    iluminacion = "Iluminación"
    motor = "Motor y Componentes"
    accesorios_motor = "Accesorios de Motor"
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
    varios = "Accesorios y Varios"


class EstadoVentaEnum(str, enum.Enum):
    Pendiente = "Pendiente"
    Completada = "Completada"
    Cancelada_Devuelta = "Cancelada_Devuelta"
    Devuelta = "Devuelta"
    Merma = "Merma"
    Cancelada = "Cancelada"


class CategoriaMercadoEnum(str, enum.Enum):
    vehiculos = "Vehículos"
    autos_reparar = "Autos para Reparar"
    rines_accesorios = "Rines, Llantas y Accesorios"
    herramientas = "Herramientas y Equipo de Taller"
    otros = "Otros"


class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String(120), nullable=False)
    usuario = Column(String(60), unique=True, index=True, nullable=False)
    contrasena_hash = Column(String(255), nullable=False)
    rol = Column(SqlEnum(RolEnum), nullable=False, default=RolEnum.Publico_General)
    telefono_celular = Column(String(25), nullable=False)
    foto_perfil = Column(String, nullable=True)
    plan_membresia = Column(String(30), nullable=False, default="gratuito")
    membresia_hasta = Column(DateTime(timezone=True), nullable=True)
    fecha_registro = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    perfil_taller = relationship(
        "PerfilTaller", uselist=False, back_populates="usuario", cascade="all, delete-orphan"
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
    categoria = Column(
        SqlEnum(CategoriaEnum),
        nullable=False,
        default=CategoriaEnum.varios,
    )
    nombre_refaccion = Column(String(180), index=True, nullable=False)
    marca = Column(String(80), index=True, nullable=False)
    modelo = Column(String(80), index=True, nullable=False)
    ano_grupo = Column(String(40), index=True, nullable=False)
    compatibilidad = Column(String(1500), nullable=True)
    condicion = Column(String(180), nullable=False, default="Original Usada • Pieza Probada")
    cantidad_disponible = Column(Integer, default=1, nullable=False)
    ubicacion_fisica = Column(String(150), nullable=False, default="Bodega Central")
    dueno_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    precio_real = Column(Numeric(12, 2), nullable=False)
    precio_afiliado = Column(Numeric(12, 2), nullable=True)
    precio_taller = Column(Numeric(12, 2), nullable=True)
    precio_sugerido = Column(Numeric(12, 2), nullable=False)
    apartado_hasta = Column(DateTime(timezone=True), nullable=True)
    apartado_por_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    fecha_ingreso = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    imagenes = relationship(
        "ImagenesPieza", back_populates="producto", cascade="all, delete-orphan"
    )
    ventas = relationship("HistorialVenta", back_populates="producto")


@event.listens_for(Producto.__table__, "after_create")
def set_producto_id_start(target, connection, **kw):
    if connection.dialect.name == "postgresql":
        connection.execute(text("ALTER SEQUENCE productos_id_seq RESTART WITH 1000;"))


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
        Index("ix_ventas_estado_fecha", "estado_venta", "fecha_venta"),
    )

    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(
        Integer, ForeignKey("productos.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vendedor_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    estado_venta = Column(
        SqlEnum(EstadoVentaEnum), default=EstadoVentaEnum.Completada, nullable=False
    )
    precio_costo_dueno = Column(Numeric(12, 2), nullable=False, default=0)
    precio_venta_publico = Column(Numeric(12, 2), nullable=False)
    ganancia_comision = Column(Numeric(12, 2), nullable=False)
    metodo_pago = Column(String(30), nullable=False, default="Efectivo")
    liquidado_al_dueno = Column(Boolean, default=False, nullable=False, index=True)
    saldo_por_cobrar = Column(Numeric(12, 2), nullable=False)
    fecha_venta = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    producto = relationship("Producto", back_populates="ventas")


class MovimientoCaja(Base):
    __tablename__ = "movimientos_caja"
    __table_args__ = (CheckConstraint("monto > 0", name="ck_caja_monto_positivo"),)

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    tipo = Column(String(20), nullable=False, default="Egreso")
    concepto = Column(String(250), nullable=False)
    monto = Column(Numeric(12, 2), nullable=False)
    metodo = Column(String(30), nullable=False, default="Efectivo")
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class AnuncioMercado(Base):
    __tablename__ = "anuncios_mercado"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    titulo = Column(String(160), nullable=False)
    categoria = Column(
        SqlEnum(CategoriaMercadoEnum, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=CategoriaMercadoEnum.otros,
    )
    precio = Column(Numeric(12, 2), nullable=False)
    zona_cancun = Column(String(120), nullable=False, default="Cancún Centro")
    descripcion = Column(String(2000), nullable=True)
    url_imagen = Column(String, nullable=True)
    mostrar_whatsapp = Column(Boolean, default=True, nullable=False)
    es_subasta = Column(Boolean, default=False, nullable=False)
    subasta_fin = Column(DateTime(timezone=True), nullable=True)
    puja_actual = Column(Numeric(12, 2), nullable=True)
    ganador_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    vendido = Column(Boolean, default=False, nullable=False, index=True)
    fecha_publicacion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    pujas = relationship("PujaSubasta", back_populates="anuncio", cascade="all, delete-orphan")


class PujaSubasta(Base):
    __tablename__ = "pujas_subasta"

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
    __table_args__ = (Index("ix_mensajes_destino_leido", "destinatario_id", "leido"),)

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
    texto = Column(String(600), nullable=False)
    leido = Column(Boolean, default=False, nullable=False)
    fecha_envio = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class SolicitudUrgente(Base):
    __tablename__ = "solicitudes_urgentes"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    titulo = Column(String(180), nullable=False)
    vehiculo = Column(String(180), nullable=False)
    detalles = Column(String(1000), nullable=True)
    zona_cancun = Column(String(120), nullable=False, default="Cancún")
    url_imagen = Column(String, nullable=True)
    resuelto = Column(Boolean, default=False, nullable=False, index=True)
    fecha = Column(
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
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    mensaje = Column(String(500), nullable=False)
    precio_ofrecido = Column(Numeric(12, 2), nullable=True)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    solicitud = relationship("SolicitudUrgente", back_populates="respuestas")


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


class PerfilTaller(Base):
    __tablename__ = "perfiles_taller"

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


class RecepcionTaller(Base):
    __tablename__ = "recepciones_taller"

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


class DiagnosticoForo(Base):
    __tablename__ = "diagnosticos_foro"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vehiculo = Column(String(140), nullable=False)
    sintoma = Column(String(300), nullable=False)
    descripcion = Column(String(1500), nullable=False)
    solucionado = Column(Boolean, default=False, nullable=False)
    fecha = Column(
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
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    comentario = Column(String(1000), nullable=False)
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    diagnostico = relationship("DiagnosticoForo", back_populates="comentarios")


class BitacoraAuditoria(Base):
    __tablename__ = "bitacora_auditoria"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    accion_realizada = Column(String(500), nullable=False)
    fecha_hora = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class SesionActiva(Base):
    __tablename__ = "sesiones_activas"

    id = Column(Integer, primary_key=True, index=True)
    session_token = Column(String(80), unique=True, index=True, nullable=False)
    usuario_id = Column(
        Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rol = Column(String(30), nullable=False, default="Publico")
    vista_actual = Column(String(40), nullable=False, default="inicio")
    inicio_sesion = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    segundos_actividad = Column(Integer, nullable=False, default=0)
    ultimo_latido = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )


class BusquedaLog(Base):
    __tablename__ = "busquedas_log"

    id = Column(Integer, primary_key=True, index=True)
    termino = Column(String(160), nullable=True)
    marca = Column(String(80), nullable=True)
    modelo = Column(String(100), nullable=True)
    ano = Column(String(30), nullable=True)
    resultados = Column(Integer, nullable=False, default=0)
    rol_usuario = Column(String(30), nullable=False, default="Publico")
    fecha = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True
    )
