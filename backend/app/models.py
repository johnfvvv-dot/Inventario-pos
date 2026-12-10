"""Modelos ORM SQLAlchemy para la base de datos."""

from typing import Optional

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from app.database import Base
from app.tiempo import ahora_local


def etiqueta_desde_numero_historico(numero: int) -> str:
    """Etiqueta para pedidos antiguos que solo conservan el numero.

    Las plazas de barra usan la numeracion N*100 + posicion (101 -> Barra 1),
    por lo que se puede reconstruir la barra cuando ya no existe la mesa.
    """
    if numero >= 100 and 1 <= numero % 100 <= 20:
        return f"Barra {numero // 100}"
    return f"Mesa {numero}"


class Usuario(Base):
    """Usuario del sistema. Se identifica por alias (sin correo)."""

    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True, index=True)
    alias = Column(String(60), unique=True, nullable=False, index=True)
    nombre = Column(String(100), nullable=True)  # nombre visible (opcional)
    rol = Column(String(20), nullable=False, default="bartender")  # admin | bartender
    password_hash = Column(String(128), nullable=False)
    activo = Column(Integer, default=1)
    # Permiso para ingresar stock (solo aplica a bartenders; el admin siempre
    # tiene la columna activa). Lo habilita el administrador desde Usuarios.
    ingreso_stock = Column(Integer, default=0)
    # Permiso para ajustar cantidades de pedidos (solo aplica a bartenders;
    # el admin siempre puede). Apagado por defecto.
    editar_cantidades = Column(Integer, nullable=False, default=0)
    # Permiso para ver ganancias, costos y márgenes (solo aplica a bartenders;
    # el admin siempre puede). Apagado por defecto.
    mostrar_ganancias = Column(Integer, nullable=False, default=0)
    creado_en = Column(DateTime, default=ahora_local)
    # Bloqueo progresivo de login (H-09). Se reinicia al iniciar sesión.
    intentos_fallidos = Column(Integer, nullable=False, default=0)
    bloqueado_hasta = Column(DateTime, nullable=True)
    # 1 mientras la cuenta conserve la clave inicial y deba cambiarla.
    debe_cambiar_clave = Column(Integer, nullable=False, default=0)

    pedidos = relationship("Pedido", back_populates="usuario")


class Sesion(Base):
    """Sesión firmada del servidor (token opaco, solo se guarda su hash)."""

    __tablename__ = "sesiones"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer,
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    creado_en = Column(DateTime, default=ahora_local)
    expira_en = Column(DateTime, nullable=False, index=True)
    ultimo_uso = Column(DateTime, nullable=True)
    ip = Column(String(64), nullable=True)
    user_agent = Column(String(255), nullable=True)

    usuario = relationship("Usuario")


class Auditoria(Base):
    """Registro de acciones sensibles para trazabilidad (H-07)."""

    __tablename__ = "auditoria"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        Integer,
        ForeignKey("usuarios.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    accion = Column(String(60), nullable=False, index=True)
    entidad = Column(String(60), nullable=False)
    entidad_id = Column(Integer, nullable=True)
    datos_anteriores = Column(Text, nullable=True)
    datos_nuevos = Column(Text, nullable=True)
    fecha = Column(DateTime, default=ahora_local, index=True)
    ip = Column(String(64), nullable=True)


class Categoria(Base):
    """Categoría de productos (bebidas, comidas, postres...)."""

    __tablename__ = "categorias"

    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String(80), nullable=False, unique=True)
    activa = Column(Integer, default=1)

    productos = relationship("Producto", back_populates="categoria")


class Producto(Base):
    __tablename__ = "productos"

    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String(150), nullable=False)
    descripcion = Column(String(255), nullable=True)
    precio = Column(Float, nullable=False)
    # Precio de compra (costo). Se registra al crear el producto, no se
    # muestra en el listado y alimenta el cálculo de ganancias.
    precio_compra = Column(Float, nullable=False, default=0.0)
    stock = Column(Integer, nullable=False, default=0)
    categoria_id = Column(Integer, ForeignKey("categorias.id"), nullable=True)

    categoria = relationship("Categoria", back_populates="productos")


class Mesa(Base):
    """Mesa, puesto de barra o cliente individual.

    tipo:  "mesa"       -> mesa normal
           "barra"      -> puesto de barra (varias cuentas para la misma barra)
           "individual" -> cliente de pie, sin mesa ni barra física
    grupo: nombre compartido de la barra (ej: "Barra 1")
    nombre: alias visible del cliente individual
    """

    __tablename__ = "mesas"

    id = Column(Integer, primary_key=True, index=True)
    numero = Column(Integer, unique=True, nullable=False)
    capacidad = Column(Integer, nullable=False, default=4)
    estado = Column(String(20), default="disponible")  # disponible | ocupada | cerrada
    tipo = Column(String(20), default="mesa")  # mesa | barra | individual
    grupo = Column(String(60), nullable=True)  # ej: "Barra 1"
    posicion = Column(Integer, default=1)
    # Alias del cliente cuando tipo="individual"; NULL para mesas y barras.
    nombre = Column(String(60), nullable=True)
    # Momento en que el cliente ocupó la mesa/plaza (para los tickets internos).
    fecha_ocupacion = Column(DateTime, nullable=True)

    pedidos = relationship("Pedido", back_populates="mesa")

    def etiqueta_historial(self) -> str:
        """Nombre visible para el historial: "Mesa N", "Barra N" o "Individual"."""
        if (self.tipo or "mesa") == "barra":
            return self.grupo or f"Barra {self.numero // 100}"
        if (self.tipo or "mesa") == "individual":
            return "Individual"
        return f"Mesa {self.numero}"


class Pedido(Base):
    __tablename__ = "pedidos"
    __table_args__ = (
        Index("ix_pedidos_fecha_estado", "fecha", "estado"),
        Index("ix_pedidos_mesa_fecha", "mesa_id", "fecha"),
    )

    id = Column(Integer, primary_key=True, index=True)
    mesa_id = Column(Integer, ForeignKey("mesas.id"), nullable=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    fecha = Column(DateTime, default=ahora_local)
    total = Column(Float, default=0.0)
    estado = Column(String(20), default="abierto")  # abierto | cerrado | dividido
    forma_pago = Column(String(20), nullable=True)  # efectivo | tarjeta | transferencia | mixto
    # Desglose de pagos para ventas con dos métodos (pago mixto). En ventas
    # normales solo se usa pago_1; las columnas pago_2 quedan en NULL.
    pago_1_forma = Column(String(20), nullable=True)
    pago_1_monto = Column(Float, nullable=True)
    pago_2_forma = Column(String(20), nullable=True)
    pago_2_monto = Column(Float, nullable=True)
    fecha_cierre = Column(DateTime, nullable=True)
    # Numero de mesa conservado cuando la mesa se elimina (historial)
    mesa_numero_historico = Column(Integer, nullable=True)
    # Etiqueta conservada para el historial ("Mesa N" o "Barra N")
    mesa_etiqueta_historica = Column(String(60), nullable=True)
    # Copia de la ocupación de la mesa al crear el pedido. Se conserva aunque
    # la mesa se libere después, porque los tickets se generan al final.
    fecha_ocupacion = Column(DateTime, nullable=True)
    # Alias de la división al que se asignó el pedido (NULL = cuenta general).
    participante_id = Column(Integer, nullable=True, index=True)
    # Nombre del cliente de una venta "Para llevar". Se guarda directo en el
    # pedido porque estas ventas no crean mesa, división ni participante.
    alias_cliente = Column(String(60), nullable=True)
    # Cargo sin producto (ej. "Consumo Bolirana # 1 (Partida)"). Se usa en los
    # pedidos que transfieren el total de una partida a una cuenta.
    concepto = Column(String(140), nullable=True)
    # Sub-línea visible del cargo (bebidas y fracción que paga la cuenta).
    concepto_detalle = Column(String(400), nullable=True)
    # Metadatos del cargo de Bolirana para agrupar y mostrar fracciones sin
    # depender del texto: número de máquina, equipo, fracción y bebidas.
    bolirana_numero = Column(Integer, nullable=True)
    bolirana_equipo = Column(String(60), nullable=True)
    bolirana_fraccion_num = Column(Integer, nullable=True)
    bolirana_fraccion_den = Column(Integer, nullable=True)
    bolirana_bebidas = Column(String(400), nullable=True)
    # Partida de bolirana que originó el consumo o el cargo transferido.
    bolirana_partida_id = Column(
        Integer, ForeignKey("partidas_bolirana.id"), nullable=True, index=True
    )
    # 1 = pedido financiero creado al cobrar la parte de un alias. Se excluye
    # de la generación de tickets para no duplicar el ticket del cliente.
    es_pago_division = Column(Integer, default=0, nullable=False, index=True)
    # Usuario que cobró/cerró el pedido. Se guarda sin ForeignKey (igual que
    # participante_id) para no crear una segunda relación ambigua con Usuario.
    usuario_cierre_id = Column(Integer, nullable=True, index=True)

    mesa = relationship("Mesa", back_populates="pedidos")
    usuario = relationship("Usuario", back_populates="pedidos")
    participante = relationship(
        "Participante",
        primaryjoin="Pedido.participante_id == Participante.id",
        foreign_keys=[participante_id],
    )
    partida_bolirana = relationship("PartidaBolirana", back_populates="pedidos")
    items = relationship(
        "PedidoItem", back_populates="pedido", cascade="all, delete-orphan"
    )

    def guardar_origen(self, mesa: "Mesa") -> None:
        """Conserva el origen del pedido para el historial.

        Guarda el número de la mesa/plaza y su etiqueta visible
        ("Mesa 3" o "Barra 2"), de modo que el historial siga mostrando
        el origen aunque la mesa se elimine o se reutilice.
        """
        self.mesa_numero_historico = mesa.numero
        self.mesa_etiqueta_historica = mesa.etiqueta_historial()


class PedidoItem(Base):
    __tablename__ = "pedido_items"

    id = Column(Integer, primary_key=True, index=True)
    pedido_id = Column(Integer, ForeignKey("pedidos.id"), nullable=False)
    producto_id = Column(Integer, ForeignKey("productos.id"), nullable=False)
    cantidad = Column(Integer, nullable=False, default=1)
    precio_unitario = Column(Float, nullable=False)
    subtotal = Column(Float, nullable=False)

    pedido = relationship("Pedido", back_populates="items")
    producto = relationship("Producto")


class Division(Base):
    """División de la cuenta de una mesa entre varios clientes."""

    __tablename__ = "divisiones"

    id = Column(Integer, primary_key=True, index=True)
    # Nullable desde H-03: al eliminar una mesa/barra la división pagada
    # conserva su origen en los campos históricos, pero ya no la referencia.
    mesa_id = Column(Integer, ForeignKey("mesas.id"), nullable=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    fecha = Column(DateTime, default=ahora_local)
    total = Column(Float, default=0.0)
    estado = Column(String(20), default="pendiente")  # pendiente | pagada
    forma_pago = Column(String(20), nullable=True)  # efectivo | tarjeta | transferencia
    # Ocupación de la mesa/plaza al momento de dividir la cuenta.
    fecha_ocupacion = Column(DateTime, nullable=True)
    # Origen conservado cuando la mesa se elimina (tickets e historial).
    mesa_numero_historico = Column(Integer, nullable=True)
    mesa_etiqueta_historica = Column(String(60), nullable=True)

    mesa = relationship("Mesa")
    usuario = relationship("Usuario")
    participantes = relationship(
        "Participante", back_populates="division", cascade="all, delete-orphan"
    )

    @property
    def etiqueta_historica(self) -> Optional[str]:
        """Nombre visible del origen aunque la mesa ya no exista."""
        if self.mesa_etiqueta_historica:
            return self.mesa_etiqueta_historica
        if self.mesa is not None:
            return self.mesa.etiqueta_historial()
        if self.mesa_numero_historico is not None:
            return etiqueta_desde_numero_historico(self.mesa_numero_historico)
        return None


class Participante(Base):
    """Cliente (alias) dentro de una división de cuenta."""

    __tablename__ = "participantes"

    id = Column(Integer, primary_key=True, index=True)
    division_id = Column(Integer, ForeignKey("divisiones.id"), nullable=False)
    alias = Column(String(60), nullable=False)
    subtotal = Column(Float, default=0.0)
    pagado = Column(Integer, default=0)  # 0 = pendiente, 1 = pagado
    forma_pago = Column(String(20), nullable=True)  # efectivo | tarjeta | transferencia
    # Momento exacto en que este cliente pagó su parte (para los tickets).
    fecha_pago = Column(DateTime, nullable=True)
    # Pedido financiero creado al cobrar esta parte. Entero simple (sin FK)
    # para evitar una referencia circular entre pedidos y participantes.
    pedido_pago_id = Column(Integer, nullable=True, index=True)

    division = relationship("Division", back_populates="participantes")
    items = relationship(
        "ParticipanteItem", back_populates="participante", cascade="all, delete-orphan"
    )
    cargos = relationship(
        "ParticipanteCargo",
        back_populates="participante",
        cascade="all, delete-orphan",
    )


class ParticipanteItem(Base):
    """Producto asignado a un participante de la división."""

    __tablename__ = "participante_items"

    id = Column(Integer, primary_key=True, index=True)
    participante_id = Column(Integer, ForeignKey("participantes.id"), nullable=False)
    producto_id = Column(Integer, ForeignKey("productos.id"), nullable=False)
    cantidad = Column(Integer, nullable=False, default=1)
    precio_unitario = Column(Float, nullable=False)
    subtotal = Column(Float, nullable=False)
    # Pedido que originó este ítem cuando se asignó después de dividir.
    # NULL en los ítems creados durante la división inicial.
    pedido_id = Column(Integer, nullable=True, index=True)
    # Línea exacta del pedido que originó el ítem (para editar cantidades sin
    # ambigüedad). NULL en los ítems de la división inicial.
    pedido_item_id = Column(Integer, nullable=True, index=True)

    participante = relationship("Participante", back_populates="items")
    producto = relationship("Producto")


class ParticipanteCargo(Base):
    """Cargo sin producto dentro de la cuenta de un cliente.

    Los consumos compartidos de Bolirana se transfieren al perdedor sin volver
    a descontar stock: la bebida ya quedó registrada en la ronda. El cargo vive
    en la ``Division`` + ``Participante`` del cliente y nunca en la Cuenta
    General, para que ambos consumos se puedan distinguir y cobrar por separado.
    """

    __tablename__ = "participante_cargos"

    id = Column(Integer, primary_key=True, index=True)
    participante_id = Column(
        Integer, ForeignKey("participantes.id"), nullable=False, index=True
    )
    concepto = Column(String(140), nullable=False)
    detalle = Column(String(400), nullable=True)
    monto = Column(Float, nullable=False, default=0.0)
    # Metadatos de la partida para tickets, historial y agrupación.
    bolirana_numero = Column(Integer, nullable=True)
    bolirana_equipo = Column(String(60), nullable=True)
    bolirana_fraccion_num = Column(Integer, nullable=True)
    bolirana_fraccion_den = Column(Integer, nullable=True)
    bolirana_bebidas = Column(String(400), nullable=True)
    bolirana_partida_id = Column(
        Integer, ForeignKey("partidas_bolirana.id"), nullable=True, index=True
    )
    # Participante de Bolirana que originó el cargo. Se usa para marcarlo
    # como pagado cuando se cobra la cuenta del cliente.
    participante_bolirana_id = Column(Integer, nullable=True, index=True)
    # Pedido financiero creado al cobrar esta cuenta (trazabilidad en caja).
    pedido_id = Column(Integer, nullable=True, index=True)
    fecha = Column(DateTime, default=ahora_local)

    participante = relationship("Participante", back_populates="cargos")
    partida_bolirana = relationship("PartidaBolirana")


class TurnoCaja(Base):
    """Turno de caja: periodo de trabajo con totales por forma de pago."""

    __tablename__ = "turnos_caja"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    fecha_apertura = Column(DateTime, default=ahora_local)
    fecha_cierre = Column(DateTime, nullable=True)
    observaciones = Column(String(255), nullable=True)
    estado = Column(String(20), default="abierto")  # abierto | cerrado
    # Base en efectivo entregada al cajero para dar cambio/vueltos.
    fondo_inicial = Column(Float, nullable=False, default=0.0)

    usuario = relationship("Usuario")


class Bolirana(Base):
    """Máquina de bolirana registrada por el Administrador.

    ``activa=0`` es una eliminación lógica: conserva el historial de partidas
    sin mostrar la máquina en la operación diaria.
    """

    __tablename__ = "boliranas"

    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String(60), nullable=False)
    activa = Column(Integer, nullable=False, default=1, index=True)
    creado_en = Column(DateTime, default=ahora_local)

    partidas = relationship(
        "PartidaBolirana", back_populates="bolirana", cascade="all, delete-orphan"
    )


class PartidaBolirana(Base):
    """Partida de bolirana con sus participantes y bebidas de la ronda."""

    __tablename__ = "partidas_bolirana"

    id = Column(Integer, primary_key=True, index=True)
    bolirana_id = Column(
        Integer, ForeignKey("boliranas.id"), nullable=False, index=True
    )
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    estado = Column(String(20), default="en_curso")  # en_curso | finalizada
    # directo: cada participante juega por su cuenta.
    # equipos: los jugadores se agrupan en equipos cruzados.
    modalidad = Column(String(20), nullable=False, default="directo")
    fecha_inicio = Column(DateTime, default=ahora_local)
    fecha_fin = Column(DateTime, nullable=True)
    # Total de las bebidas cargadas en la ronda (una sola vez).
    total_bebidas = Column(Float, nullable=False, default=0.0)

    bolirana = relationship("Bolirana", back_populates="partidas")
    usuario = relationship("Usuario")
    participantes = relationship(
        "ParticipanteBolirana",
        back_populates="partida",
        cascade="all, delete-orphan",
    )
    pedidos = relationship("Pedido", back_populates="partida_bolirana")


class ParticipanteBolirana(Base):
    """Mesa, barra, cliente individual o alias que compite en una partida.

    Un alias siempre está vinculado a una cuenta de origen (mesa, barra o
    cliente individual). Al liquidar, su parte se carga a esa cuenta; ya no
    existen jugadores libres con cargos pendientes.
    """

    __tablename__ = "participantes_bolirana"

    id = Column(Integer, primary_key=True, index=True)
    partida_id = Column(
        Integer, ForeignKey("partidas_bolirana.id"), nullable=False, index=True
    )
    tipo = Column(String(20), nullable=False)  # mesa | barra | alias
    mesa_id = Column(Integer, ForeignKey("mesas.id"), nullable=True, index=True)
    barra_numero = Column(Integer, nullable=True)
    alias = Column(String(60), nullable=True)
    # Cuenta de origen cuando el participante es un alias vinculado.
    origen_tipo = Column(String(20), nullable=True)  # mesa | barra | individual
    origen_mesa_id = Column(
        Integer, ForeignKey("mesas.id"), nullable=True, index=True
    )
    origen_barra_numero = Column(Integer, nullable=True)
    # Origen conservado cuando se elimina la mesa (partidas finalizadas).
    mesa_numero_historico = Column(Integer, nullable=True)
    mesa_etiqueta_historica = Column(String(60), nullable=True)
    origen_mesa_numero_historico = Column(Integer, nullable=True)
    origen_etiqueta_historica = Column(String(60), nullable=True)
    # Equipo al que pertenece cuando la partida es por equipos.
    equipo = Column(String(60), nullable=True)
    es_perdedor = Column(Integer, nullable=False, default=0)
    monto_asignado = Column(Float, nullable=False, default=0.0)
    estado_pago = Column(String(20), nullable=False, default="pendiente")
    # Pedido (cargo) creado al liquidar la partida para este participante.
    pedido_cobro_id = Column(Integer, nullable=True, index=True)

    partida = relationship("PartidaBolirana", back_populates="participantes")
    mesa = relationship("Mesa", foreign_keys=[mesa_id])
    origen_mesa = relationship("Mesa", foreign_keys=[origen_mesa_id])

    @property
    def origen_etiqueta(self) -> Optional[str]:
        """Cuenta de origen visible de un alias vinculado."""
        if self.origen_tipo == "mesa":
            if self.origen_etiqueta_historica:
                return self.origen_etiqueta_historica
            if self.origen_mesa:
                return f"Mesa {self.origen_mesa.numero}"
            if self.origen_mesa_numero_historico is not None:
                return etiqueta_desde_numero_historico(
                    self.origen_mesa_numero_historico
                )
            return "Mesa"
        if self.origen_tipo == "individual":
            if self.origen_mesa and self.origen_mesa.nombre:
                return f"Individual — {self.origen_mesa.nombre}"
            if self.origen_etiqueta_historica:
                return self.origen_etiqueta_historica
            return "Individual"
        if self.origen_tipo == "barra" and self.origen_barra_numero:
            return f"Barra {self.origen_barra_numero}"
        return None

    def etiqueta(self) -> str:
        """Nombre visible del participante, con su cuenta de origen."""
        if self.tipo == "mesa":
            if self.mesa and (self.mesa.tipo or "mesa") == "individual":
                return f"Individual — {self.mesa.nombre or 'Cliente'}"
            if self.mesa:
                return f"Mesa {self.mesa.numero}"
            if self.mesa_etiqueta_historica:
                return self.mesa_etiqueta_historica
            if self.mesa_numero_historico is not None:
                return etiqueta_desde_numero_historico(
                    self.mesa_numero_historico
                )
            return "Mesa"
        if self.tipo == "barra":
            return f"Barra {self.barra_numero}"
        nombre = self.alias or "Jugador"
        origen = self.origen_etiqueta
        return f"{nombre} · {origen}" if origen else nombre


class ConfiguracionNegocio(Base):
    """Personalización visual del negocio (nombre y logotipo).

    Es una fila única (id=1). El nombre oficial del sistema sigue siendo
    "Inventario POS"; estos valores solo cambian la cabecera y los tickets.
    """

    __tablename__ = "configuracion_negocio"

    id = Column(Integer, primary_key=True, default=1)
    nombre_negocio = Column(String(80), nullable=False, default="Inventario POS")
    logo = Column(String, nullable=True)  # data URL (PNG/JPEG/WebP)
    # Interruptor global del módulo adicional de Bolirana.
    modulo_bolirana = Column(Integer, nullable=False, default=0)
    actualizado_en = Column(DateTime, default=ahora_local, onupdate=ahora_local)


class MigracionSistema(Base):
    """Marcador de migraciones ya aplicadas a la base de datos."""

    __tablename__ = "migraciones_sistema"

    clave = Column(String(80), primary_key=True)
    aplicado_en = Column(DateTime, default=ahora_local)
