"""Esquemas Pydantic para validación de datos de entrada/salida."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ---------- Usuarios ----------

ROLES = ["admin", "bartender"]
CLAVE_INICIAL = "1234"


class UsuarioBase(BaseModel):
    alias: str = Field(..., min_length=2, max_length=60)
    nombre: Optional[str] = Field(default=None, max_length=100)
    rol: str = Field(default="bartender", max_length=20)


class UsuarioCreate(UsuarioBase):
    """Si no se envia password se usa la clave inicial (1234)."""
    password: Optional[str] = Field(default=None, min_length=4, max_length=100)


class UsuarioLogin(BaseModel):
    """Credenciales de acceso: el identificador se llama "usuario"."""

    usuario: str = Field(..., min_length=1, max_length=60)
    password: str

    @model_validator(mode="before")
    @classmethod
    def _aceptar_alias_antiguo(cls, datos):
        """Compatibilidad con clientes anteriores que enviaban 'alias'."""
        if isinstance(datos, dict) and not datos.get("usuario") and datos.get("alias"):
            return {**datos, "usuario": datos["alias"]}
        return datos


class UsuarioUpdate(BaseModel):
    alias: Optional[str] = Field(default=None, min_length=2, max_length=60)
    nombre: Optional[str] = Field(default=None, max_length=100)
    rol: Optional[str] = Field(default=None, max_length=20)
    activo: Optional[bool] = None
    ingreso_stock: Optional[bool] = None
    editar_cantidades: Optional[bool] = None
    mostrar_ganancias: Optional[bool] = None


class CambiarClaveIn(BaseModel):
    password: str = Field(..., min_length=4, max_length=100)


class UsuarioOut(BaseModel):
    id: int
    alias: str
    nombre: Optional[str] = None
    rol: str
    activo: bool = True
    ingreso_stock: bool = False
    editar_cantidades: bool = False
    mostrar_ganancias: bool = False
    debe_cambiar_clave: bool = False
    creado_en: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class SesionOut(UsuarioOut):
    """Respuesta del login: datos del usuario más el token de sesión."""

    access_token: str
    token_type: str = "bearer"
    expira_en: datetime
    # El Administrador puede cambiarla desde Usuarios; se expone para avisar
    # en la interfaz sin bloquear la operación.
    debe_cambiar_clave: bool = False


# ---------- Categorias ----------

class CategoriaBase(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=80)


class CategoriaCreate(CategoriaBase):
    pass


class CategoriaOut(CategoriaBase):
    id: int
    activa: bool = True
    total_productos: int = 0
    model_config = ConfigDict(from_attributes=True)


# ---------- Productos ----------

class ProductoBase(BaseModel):
    nombre: str = Field(..., max_length=150)
    descripcion: Optional[str] = Field(default=None, max_length=255)
    precio: float = Field(..., gt=0)
    stock: int = Field(default=0, ge=0)
    categoria_id: Optional[int] = Field(default=None, gt=0)


class ProductoCreate(ProductoBase):
    """Alta de producto: el precio de compra es obligatorio."""

    precio_compra: float = Field(..., ge=0)


class ProductoUpdate(BaseModel):
    """Edición sin sobrescritura de stock.

    El stock se modifica con ``stock_delta`` para no pisar ventas o ajustes
    ocurridos mientras el formulario estaba abierto. El campo absoluto
    ``stock`` de versiones anteriores se ignora.
    """

    nombre: str = Field(..., max_length=150)
    descripcion: Optional[str] = Field(default=None, max_length=255)
    precio: float = Field(..., gt=0)
    precio_compra: float = Field(..., ge=0)
    categoria_id: Optional[int] = Field(default=None, gt=0)
    stock_delta: Optional[int] = Field(default=None, ge=-1000000, le=1000000)


class ProductoOut(ProductoBase):
    id: int
    precio_compra: Optional[float] = 0.0
    model_config = ConfigDict(from_attributes=True)


class ProductoCatalogoOut(BaseModel):
    """Datos mínimos para filtros y reportes, sin costos ni descripciones."""

    id: int
    nombre: str
    precio: float
    stock: int
    categoria_id: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


class StockUpdate(BaseModel):
    nuevo_stock: int = Field(..., ge=0)


class StockAjuste(BaseModel):
    """Variación de stock: positiva para ingresar, negativa para descontar."""

    delta: int = Field(..., ge=-1000000, le=1000000)


class ProductoFiltroOut(BaseModel):
    """Respuesta paginada del inventario."""
    items: List[ProductoOut]
    total: int
    stock_total: int = 0
    limite: int
    offset: int
    paginas: int


class PedidoHistorialOut(BaseModel):
    """Datos del historial de ventas."""
    id: int
    fecha: datetime
    estado: str
    forma_pago: Optional[str] = None
    total: float
    mesa_numero: Optional[int] = None
    mesa_etiqueta: Optional[str] = None
    usuario_nombre: str = ""
    usuario_cierre_nombre: str = ""
    productos: List[str] = []


# ---------- Mesas ----------

class MesaBase(BaseModel):
    numero: int = Field(..., gt=0)
    capacidad: int = Field(default=4, gt=0)
    estado: str = Field(default="disponible", max_length=20)


class MesaCreate(MesaBase):
    pass


class ClienteIndividualCreate(BaseModel):
    """Crea un cliente individual (cuenta personal sin mesa ni barra)."""

    nombre: str = Field(..., min_length=1, max_length=60)


class MesaOut(MesaBase):
    id: int
    # Los clientes individuales usan números negativos.
    numero: int
    tipo: str = "mesa"
    grupo: Optional[str] = None
    posicion: int = 1
    nombre: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class PosicionBarra(BaseModel):
    """Puesto (cliente) dentro de una barra."""
    id: int
    posicion: int = 1
    estado: str
    total_cuenta: float = 0.0


class MesaListadoOut(MesaBase):
    """Mesa (o barra agrupada) con el resumen de su cuenta pendiente."""
    id: int
    # Los clientes individuales usan números negativos.
    numero: int
    tipo: str = "mesa"
    grupo: Optional[str] = None
    posicion: int = 1
    nombre: Optional[str] = None
    total_cuenta: float = 0.0
    tiene_cuenta_pendiente: bool = False
    detalle_pendiente: str = ""
    en_bolirana: bool = False
    bolirana_nombre: Optional[str] = None
    posiciones: List[PosicionBarra] = []
    model_config = ConfigDict(from_attributes=True)


class OcuparMesaOut(BaseModel):
    """Resultado de asignar un cliente a una mesa o barra."""
    mesa_id: int
    mesa_numero: int
    tipo: str = "mesa"
    mensaje: str
    nueva: bool = False


class BarraCreate(BaseModel):
    """Crea una barra.

    La capacidad define cuantos clientes (posiciones) puede tener la barra;
    cada posicion es una cuenta independiente, igual que una mesa.
    """
    numero: int = Field(..., gt=0)
    capacidad: int = Field(default=1, gt=0)
    # Opcional: si se indica, sobrescribe el numero de posiciones
    cuentas: Optional[int] = Field(default=None, ge=1, le=20)


class TransferirCuentaOut(BaseModel):
    mensaje: str
    mesa_origen: int
    mesa_destino: int
    total_transferido: float


# ---------- Formas de pago y corte de caja ----------

FORMAS_PAGO = ["efectivo", "tarjeta", "transferencia"]


class FormaPago(BaseModel):
    forma_pago: str = Field(default="efectivo", max_length=20)


class TotalesFormaPago(BaseModel):
    efectivo: float = 0.0
    tarjeta: float = 0.0
    transferencia: float = 0.0
    total: float = 0.0
    operaciones: int = 0


class TurnoCajaOut(BaseModel):
    id: int
    usuario_nombre: str
    fecha_apertura: datetime
    fecha_cierre: Optional[datetime] = None
    observaciones: Optional[str] = None
    estado: str
    fondo_inicial: float = 0.0
    totales: TotalesFormaPago
    # Solo se envía cuando el usuario tiene permiso para ver ganancias.
    ganancia: Optional[float] = None


class AbrirTurnoIn(BaseModel):
    """Datos para abrir un turno: cajero y base en efectivo."""

    usuario_id: int = Field(default=1, gt=0)
    fondo_inicial: float = Field(..., ge=0)


class AbrirTurnoOut(BaseModel):
    mensaje: str
    turno: TurnoCajaOut


class CerrarTurnoIn(BaseModel):
    observaciones: Optional[str] = Field(default=None, max_length=255)


class ResumenCajaOut(BaseModel):
    desde: Optional[datetime] = None
    hasta: Optional[datetime] = None
    totales: TotalesFormaPago
    # Solo se envía cuando el usuario tiene permiso para ver ganancias.
    ganancia: Optional[float] = None
    pedidos_cerrados: int
    mesas_atendidas: int
    por_forma_pago: dict = {}


# ---------- Personalización ----------

class ConfiguracionNegocioIn(BaseModel):
    nombre_negocio: str = Field(..., min_length=1, max_length=80)
    logo: Optional[str] = Field(default=None, max_length=1_600_000)


class ConfiguracionNegocioOut(BaseModel):
    nombre_negocio: str = "Inventario POS"
    logo: Optional[str] = None
    modulo_bolirana: bool = False
    actualizado_en: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class ConfiguracionModulosIn(BaseModel):
    """Interruptores de módulos adicionales. Solo los cambia un Administrador."""

    usuario_id: int = Field(..., gt=0)
    modulo_bolirana: bool


# ---------- Tickets internos ----------

class TicketItemOut(BaseModel):
    nombre: str
    cantidad: int
    precio_unitario: float
    subtotal: float
    # Sub-línea del cargo (bebidas de la partida y fracción cobrada).
    detalle: Optional[str] = None
    # true cuando la línea es un cargo de Bolirana y no un producto.
    es_cargo: bool = False


class TicketOut(BaseModel):
    id: str
    tipo: str  # pedido | division | individual
    folio: str
    mesa: str
    fecha_ocupacion: datetime
    fecha_pago: datetime
    alias: Optional[str] = None
    forma_pago: str = "efectivo"
    total: Optional[float] = None
    items: List[TicketItemOut]


class TicketsTurnoOut(BaseModel):
    turno_id: int
    estado: str
    fecha_apertura: datetime
    fecha_cierre: Optional[datetime] = None
    nombre_negocio: str = "Inventario POS"
    tickets: List[TicketOut]


class EstadoUpdate(BaseModel):
    nuevo_estado: str = Field(..., max_length=20)


# ---------- Pedidos ----------

class PedidoItemCreate(BaseModel):
    producto_id: int = Field(..., gt=0)
    cantidad: int = Field(default=1, ge=1)


class PedidoItemOut(BaseModel):
    id: int
    producto_id: int
    producto_nombre: str
    cantidad: int
    precio_unitario: float
    subtotal: float


class PedidoCreate(BaseModel):
    # Los clientes individuales usan IDs de mesa negativos.
    mesa_id: int
    usuario_id: int = Field(..., gt=0)
    # NULL o ausente = cuenta general de la mesa/barra.
    participante_id: Optional[int] = Field(default=None, gt=0)
    # Si se envía, crea el alias y le asigna todo el pedido en una transacción.
    nuevo_alias: Optional[str] = Field(default=None, min_length=1, max_length=60)
    items: List[PedidoItemCreate]

    @model_validator(mode="after")
    def _destino_unico(self):
        if self.participante_id is not None and self.nuevo_alias:
            raise ValueError(
                "Elegí un alias existente o creá uno nuevo, pero no ambos."
            )
        return self


class PagoPedidoCreate(BaseModel):
    """Una parte del pago de una venta para llevar."""

    forma_pago: str = Field(..., max_length=20)
    monto: float = Field(..., gt=0)


class PedidoParaLlevarCreate(BaseModel):
    """Venta de mostrador cobrada en el momento, sin mesa física."""

    usuario_id: int = Field(..., gt=0)
    items: List[PedidoItemCreate]
    pagos: List[PagoPedidoCreate]
    # Cliente frecuente o persona que recoge. Opcional: sin alias la venta
    # queda a nombre de "Mostrador" en el historial.
    alias_cliente: Optional[str] = Field(default=None, max_length=60)

    @model_validator(mode="after")
    def _pagos_validos(self):
        if not 1 <= len(self.pagos) <= 2:
            raise ValueError("El pago debe tener uno o dos métodos.")
        formas = [p.forma_pago for p in self.pagos]
        if len(set(formas)) != len(formas):
            raise ValueError("Los métodos de pago deben ser distintos.")
        return self


class PedidoItemAjuste(BaseModel):
    """Ajuste de cantidad de una línea de un pedido abierto."""
    cantidad: int = Field(..., ge=0)


class AjusteLineaOut(BaseModel):
    """Resultado de ajustar una línea de la cuenta de un alias."""

    participante_id: Optional[int] = None
    division_id: Optional[int] = None
    eliminado: bool = False
    subtotal: float = 0.0
    total_division: float = 0.0


class PedidoOut(BaseModel):
    id: int
    mesa: Optional[MesaOut] = None
    mesa_numero_historico: Optional[int] = None
    usuario: UsuarioOut
    items: List[PedidoItemOut]
    fecha: datetime
    fecha_cierre: Optional[datetime] = None
    total: float
    estado: str
    participante_id: Optional[int] = None
    alias: Optional[str] = None
    concepto: Optional[str] = None
    concepto_detalle: Optional[str] = None
    bolirana_numero: Optional[int] = None
    bolirana_equipo: Optional[str] = None
    bolirana_fraccion_num: Optional[int] = None
    bolirana_fraccion_den: Optional[int] = None
    bolirana_bebidas: Optional[str] = None
    bolirana_partida_id: Optional[int] = None
    es_pago_division: bool = False
    usuario_cierre_id: Optional[int] = None
    model_config = ConfigDict(from_attributes=True)


# ---------- Bolirana ----------

class BoliranaCreate(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=60)
    usuario_id: int = Field(..., gt=0)


class ParticipanteBoliranaIn(BaseModel):
    tipo: str = Field(..., max_length=20)  # mesa | barra | alias
    mesa_id: Optional[int] = None
    barra_numero: Optional[int] = Field(default=None, gt=0)
    alias: Optional[str] = Field(default=None, max_length=60)
    # Cuenta a la que se carga la deuda cuando el participante es un alias.
    origen_tipo: Optional[str] = Field(default=None, max_length=20)
    origen_mesa_id: Optional[int] = None
    origen_barra_numero: Optional[int] = Field(default=None, gt=0)
    # Equipo cuando la partida se juega en modalidad "equipos".
    equipo: Optional[str] = Field(default=None, max_length=60)

    @model_validator(mode="after")
    def _referencia_valida(self):
        if self.tipo == "mesa" and self.mesa_id is None:
            raise ValueError("Selecciona la mesa del participante.")
        if self.tipo == "barra" and self.barra_numero is None:
            raise ValueError("Selecciona la barra del participante.")
        if self.tipo == "alias" and not (self.alias or "").strip():
            raise ValueError("Escribe el nombre del jugador.")
        if self.tipo not in {"mesa", "barra", "alias"}:
            raise ValueError("Tipo de participante inválido.")

        if self.tipo == "alias":
            if self.origen_tipo not in {"mesa", "barra", "individual"}:
                raise ValueError(
                    "Selecciona la mesa, barra o cliente individual del jugador."
                )
            if self.origen_tipo in {"mesa", "individual"}:
                if self.origen_mesa_id is None:
                    raise ValueError(
                        "Selecciona la mesa o cliente individual del alias."
                    )
                if self.origen_barra_numero is not None:
                    raise ValueError(
                        "La cuenta de origen no puede ser mesa y barra a la vez."
                    )
            elif self.origen_tipo == "barra":
                if self.origen_barra_numero is None:
                    raise ValueError("Selecciona la barra del alias.")
                if self.origen_mesa_id is not None:
                    raise ValueError(
                        "La cuenta de origen no puede ser barra y mesa a la vez."
                    )
        elif self.origen_tipo or self.origen_mesa_id or self.origen_barra_numero:
            raise ValueError("Solo los alias pueden vincularse a una cuenta de origen.")
        return self


class IniciarPartidaBoliranaIn(BaseModel):
    usuario_id: int = Field(..., gt=0)
    modalidad: str = Field(default="directo", max_length=20)
    participantes: List[ParticipanteBoliranaIn]

    @model_validator(mode="after")
    def _participantes_validos(self):
        if len(self.participantes) < 2:
            raise ValueError("Selecciona al menos dos participantes.")
        if self.modalidad not in {"directo", "equipos"}:
            raise ValueError("Modalidad de partida inválida.")

        if self.modalidad == "equipos":
            equipos: dict = {}
            for participante in self.participantes:
                nombre = (participante.equipo or "").strip()
                if not nombre:
                    raise ValueError("Asigna un equipo a cada participante.")
                equipos[nombre] = equipos.get(nombre, 0) + 1
            if len(equipos) < 2:
                raise ValueError("Crea al menos dos equipos con integrantes.")
        elif any((p.equipo or "").strip() for p in self.participantes):
            raise ValueError("La modalidad directa no usa equipos.")
        return self


class ParticipanteBoliranaOut(BaseModel):
    id: int
    tipo: str
    mesa_id: Optional[int] = None
    barra_numero: Optional[int] = None
    alias: Optional[str] = None
    origen_tipo: Optional[str] = None
    origen_mesa_id: Optional[int] = None
    origen_barra_numero: Optional[int] = None
    origen_etiqueta: Optional[str] = None
    equipo: Optional[str] = None
    etiqueta: str
    es_perdedor: bool = False
    monto_asignado: float = 0.0
    estado_pago: str = "pendiente"
    model_config = ConfigDict(from_attributes=True)


class ConsumoBoliranaOut(BaseModel):
    producto_id: int
    producto_nombre: str
    cantidad: int
    precio_unitario: float
    subtotal: float


class PartidaBoliranaOut(BaseModel):
    id: int
    bolirana_id: int
    estado: str
    modalidad: str = "directo"
    fecha_inicio: datetime
    fecha_fin: Optional[datetime] = None
    total_bebidas: float = 0.0
    participantes: List[ParticipanteBoliranaOut] = []
    consumo: List[ConsumoBoliranaOut] = []
    model_config = ConfigDict(from_attributes=True)


class BoliranaOut(BaseModel):
    id: int
    nombre: str
    activa: bool = True
    creado_en: Optional[datetime] = None
    estado: str = "disponible"  # disponible | en_partida
    partida: Optional[PartidaBoliranaOut] = None
    model_config = ConfigDict(from_attributes=True)


class ParticipanteConfigAnteriorOut(BaseModel):
    """Participante de la última partida finalizada, listo para reutilizar."""

    tipo: str
    mesa_id: Optional[int] = None
    barra_numero: Optional[int] = None
    alias: Optional[str] = None
    origen_tipo: Optional[str] = None
    origen_mesa_id: Optional[int] = None
    origen_barra_numero: Optional[int] = None
    equipo: Optional[str] = None
    etiqueta: str
    disponible: bool = True
    motivo: Optional[str] = None


class ConfiguracionPartidaAnteriorOut(BaseModel):
    """Memoria de la última partida finalizada de una bolirana.

    Se arma desde la partida anterior (no se guarda una copia aparte) para
    reutilizar participantes, cuentas y equipos sin tocar mesas, alias,
    divisiones ni historial.
    """

    disponible: bool = False
    partida_id: Optional[int] = None
    modalidad: Optional[str] = None
    fecha_fin: Optional[datetime] = None
    equipos: List[str] = []
    participantes: List[ParticipanteConfigAnteriorOut] = []


class PedidoBoliranaCreate(BaseModel):
    usuario_id: int = Field(..., gt=0)
    items: List[PedidoItemCreate]


class LiquidarPartidaBoliranaIn(BaseModel):
    usuario_id: int = Field(..., gt=0)
    # Modalidad directa: ids de los participantes perdedores.
    perdedores: List[int] = []
    # Modalidad por equipos: nombres de los equipos perdedores.
    equipos_perdedores: List[str] = []

    @model_validator(mode="after")
    def _al_menos_un_perdedor(self):
        if not self.perdedores and not self.equipos_perdedores:
            raise ValueError("Selecciona al menos un perdedor o un equipo.")
        if len(set(self.perdedores)) != len(self.perdedores):
            raise ValueError("No repitas el mismo perdedor.")
        if len(set(self.equipos_perdedores)) != len(self.equipos_perdedores):
            raise ValueError("No repitas el mismo equipo.")
        return self


class CargoBoliranaOut(BaseModel):
    pedido_id: int
    partida_id: int
    bolirana_id: int
    bolirana_nombre: str
    alias: Optional[str] = None
    concepto: str
    total: float
    fecha: datetime


class PagarCargoBoliranaIn(BaseModel):
    usuario_id: int = Field(..., gt=0)
    pagos: List[PagoPedidoCreate]

    @model_validator(mode="after")
    def _pagos_validos(self):
        if not 1 <= len(self.pagos) <= 2:
            raise ValueError("El pago debe tener uno o dos métodos.")
        formas = [p.forma_pago for p in self.pagos]
        if len(set(formas)) != len(formas):
            raise ValueError("Los métodos de pago deben ser distintos.")
        return self


# ---------- Cuenta de la mesa ----------

class LineaCuenta(BaseModel):
    """Producto o cargo dentro de la cuenta, con el alias al que fue asignado."""
    producto_id: Optional[int] = None
    producto_nombre: str
    cantidad: int
    precio_unitario: float
    subtotal: float
    alias: Optional[str] = None
    participante_id: Optional[int] = None
    # Identificadores para editar la línea desde el panel de pedidos.
    participante_item_id: Optional[int] = None
    pedido_id: Optional[int] = None
    # Los cargos sin producto (Bolirana) se muestran como una línea más.
    participante_cargo_id: Optional[int] = None
    detalle: Optional[str] = None
    es_cargo: bool = False


class ParticipanteResumen(BaseModel):
    id: int
    alias: str
    subtotal: float
    pagado: bool
    forma_pago: Optional[str] = None
    fecha_pago: Optional[datetime] = None
    items: List[LineaCuenta]


class DivisionResumen(BaseModel):
    id: int
    total: float
    total_pendiente: float
    estado: str
    fecha: datetime
    participantes: List[ParticipanteResumen]


class CuentaMesaOut(BaseModel):
    mesa_id: int
    mesa_numero: int
    estado_mesa: str
    # Tipo y nombre permiten titular la cuenta de un cliente individual.
    mesa_tipo: str = "mesa"
    mesa_nombre: Optional[str] = None
    total: float
    total_general: float = 0.0
    total_divisiones: float = 0.0
    # La cuenta queda en modo consulta mientras la mesa/barra participe en
    # una partida de Bolirana sin liquidar.
    en_bolirana: bool = False
    bolirana_nombre: Optional[str] = None
    pedidos: List[PedidoOut]
    divisiones: List[DivisionResumen]


# ---------- División de cuenta ----------

class ParticipanteItemCreate(BaseModel):
    producto_id: int = Field(..., gt=0)
    cantidad: int = Field(default=1, ge=1)


class ParticipanteCreate(BaseModel):
    alias: str = Field(..., min_length=1, max_length=60)
    items: List[ParticipanteItemCreate] = []


class DivisionCreate(BaseModel):
    """División de una mesa o de una barra completa.

    Se debe indicar `mesa_id` (mesa o plaza concreta) o `barra_numero`
    (cuenta agregada de la barra, con todas sus plazas).
    """

    mesa_id: Optional[int] = None
    barra_numero: Optional[int] = Field(default=None, gt=0)
    usuario_id: int = Field(..., gt=0)
    participantes: List[ParticipanteCreate]


class AliasCreate(BaseModel):
    """Crea un cliente/alias vacío para una mesa o barra."""

    mesa_id: Optional[int] = None
    barra_numero: Optional[int] = Field(default=None, gt=0)
    usuario_id: int = Field(..., gt=0)
    alias: str = Field(..., min_length=1, max_length=60)

    @model_validator(mode="after")
    def _cuenta_unica(self):
        if (self.mesa_id is None) == (self.barra_numero is None):
            raise ValueError("Indicá la mesa o la barra, pero no ambas.")
        return self


class ParticipanteItemOut(BaseModel):
    id: int
    producto_id: Optional[int] = None
    producto_nombre: str
    cantidad: int
    precio_unitario: float
    subtotal: float
    # Los cargos sin producto (Bolirana) se muestran como una línea más.
    participante_cargo_id: Optional[int] = None
    detalle: Optional[str] = None
    es_cargo: bool = False


class ParticipanteOut(BaseModel):
    id: int
    alias: str
    subtotal: float
    pagado: bool
    forma_pago: Optional[str] = None
    fecha_pago: Optional[datetime] = None
    items: List[ParticipanteItemOut]


class DivisionOut(BaseModel):
    id: int
    mesa_id: Optional[int] = None
    total: float
    estado: str
    fecha: datetime
    participantes: List[ParticipanteOut]
