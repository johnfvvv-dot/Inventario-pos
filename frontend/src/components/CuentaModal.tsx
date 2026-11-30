/**
 * Ventana emergente con la cuenta actual de una mesa o barra.
 *
 * - La Cuenta General y cada Cuenta de Cliente tienen la misma estructura.
 * - "Cobrar Cuenta General" cobra solo los pedidos generales.
 * - "Cobrar cuenta [cliente]" cobra solo la parte de un cliente.
 * - "Cobrar cuenta total" cobra la Cuenta General y todas las partes
 *   pendientes, con opción de liberar el lugar.
 */

import { useEffect, useState } from "react";
import { api } from "../services/api";
import { formatearFechaHora, formatearPrecio } from "../utils/format";
import CobroModal from "./CobroModal";
import Icon from "./Icon";

interface LineaItem {
  producto_id?: number | null;
  producto_nombre: string;
  cantidad: number;
  subtotal: number;
  participante_item_id?: number | null;
  pedido_id?: number | null;
  /** Identificador de un cargo sin producto (Bolirana). */
  participante_cargo_id?: number | null;
  /** Sub-línea de los cargos de Bolirana (bebidas y fracción). */
  detalle?: string | null;
  /** True cuando la línea es un cargo de Bolirana y no un producto. */
  es_cargo?: boolean;
}

interface Participante {
  id: number;
  alias: string;
  subtotal: number;
  pagado: boolean;
  forma_pago?: string | null;
  fecha_pago?: string | null;
  items: LineaItem[];
}

interface Division {
  id: number;
  total: number;
  total_pendiente: number;
  estado: string;
  participantes: Participante[];
}

interface Pedido {
  id: number;
  total: number;
  estado: string;
  participante_id?: number | null;
  alias?: string | null;
  /** Concepto de los cargos sin productos (ej. consumo de Bolirana). */
  concepto?: string | null;
  concepto_detalle?: string | null;
  bolirana_numero?: number | null;
  bolirana_equipo?: string | null;
  bolirana_fraccion_num?: number | null;
  bolirana_fraccion_den?: number | null;
  bolirana_bebidas?: string | null;
  bolirana_partida_id?: number | null;
  items: LineaItem[];
}

interface Cuenta {
  mesa_id: number;
  mesa_numero: number;
  estado_mesa: string;
  mesa_tipo?: string;
  mesa_nombre?: string | null;
  total: number;
  total_general: number;
  total_divisiones: number;
  /** True si la mesa/barra participa en una partida de Bolirana sin liquidar. */
  en_bolirana?: boolean;
  bolirana_nombre?: string | null;
  pedidos: Pedido[];
  divisiones: Division[];
}

type Cobro =
  | { tipo: "general"; total: number }
  | { tipo: "alias"; participanteId: number; alias: string; total: number }
  | { tipo: "cuenta"; total: number };

interface Props {
  mesaId: number;
  /** Si se indica, la cuenta es la agregada de la barra con ese numero */
  barraNumero?: number | null;
  onClose: () => void;
  onDividir?: () => void;
  onTransferir?: () => void;
  onActualizado?: () => void;
}

interface LineaGeneral extends LineaItem {
  pedidoId: number;
  indice: number;
}

/** Une nombres con lenguaje natural: "Fabio y Camilo". */
function unirNombres(nombres: string[]): string {
  if (nombres.length <= 1) return nombres[0] || "";
  if (nombres.length === 2) return `${nombres[0]} y ${nombres[1]}`;
  return `${nombres.slice(0, -1).join(", ")} y ${nombres[nombres.length - 1]}`;
}

/** Fracción compacta y reducida: ½, 1/3, 2/3, 1/4... */
function fraccionCorta(numerador: number, denominador: number): string | null {
  if (denominador <= 0 || numerador >= denominador) return null;
  const mcd = (a: number, b: number): number => (b === 0 ? a : mcd(b, a % b));
  const divisor = mcd(numerador, denominador);
  const num = numerador / divisor;
  const den = denominador / divisor;
  if (num === 1 && den === 2) return "½";
  return `${num}/${den}`;
}

/** Título agrupado: "Bolirana #1 · Fabio y Camilo (Equipo B)". */
function tituloCargoGrupo(cargos: Pedido[]): string {
  const primero = cargos[0];
  let numero =
    cargos.find((p) => p.bolirana_numero != null)?.bolirana_numero ?? null;
  if (numero == null) {
    for (const pedido of cargos) {
      const coincidencia = /#\s*(\d+)/.exec(pedido.concepto || "");
      if (coincidencia) {
        numero = Number(coincidencia[1]);
        break;
      }
    }
  }
  if (numero == null) return primero.concepto || "Bolirana";

  const nombres: string[] = [];
  for (const pedido of cargos) {
    const alias = (pedido.alias || "").trim();
    if (alias && !nombres.includes(alias)) nombres.push(alias);
  }
  const equipo = cargos.find((p) => p.bolirana_equipo)?.bolirana_equipo;

  let titulo = `Bolirana #${numero}`;
  if (nombres.length > 0) titulo += ` · ${unirNombres(nombres)}`;
  if (equipo) titulo += ` (${equipo})`;
  return titulo;
}

/** Sub-línea agrupada: "2/3 de: ..." o "Ronda completa: ...". */
function detalleCargoGrupo(cargos: Pedido[]): string | null {
  const bebidas = cargos.find((p) => p.bolirana_bebidas)?.bolirana_bebidas;
  const fracciones = cargos.map((p) => ({
    num: p.bolirana_fraccion_num,
    den: p.bolirana_fraccion_den,
  }));
  if (
    bebidas &&
    fracciones.every((f) => f.num != null && f.den != null && f.den > 0)
  ) {
    const denominador = fracciones[0].den as number;
    if (fracciones.every((f) => f.den === denominador)) {
      const numerador = fracciones.reduce((suma, f) => suma + (f.num || 0), 0);
      const fraccion = fraccionCorta(numerador, denominador);
      return fraccion
        ? `${fraccion} de: ${bebidas}`
        : `Ronda completa: ${bebidas}`;
    }
  }
  return cargos.find((p) => p.concepto_detalle)?.concepto_detalle || null;
}

/**
 * Líneas de la Cuenta General. Los productos se listan uno a uno y los
 * cargos de Bolirana de una misma partida se agrupan en una sola fila,
 * sumando montos y fracciones (por ejemplo "2/3 de: ...").
 */
function construirLineasGenerales(pedidos: Pedido[]): LineaGeneral[] {
  const lineas: LineaGeneral[] = [];
  const cargos = new Map<
    string,
    { linea: LineaGeneral; pedidos: Pedido[] }
  >();

  for (const pedido of pedidos) {
    if (pedido.items.length > 0) {
      pedido.items.forEach((item, indice) => {
        lineas.push({ ...item, pedidoId: pedido.id, indice });
      });
      continue;
    }
    if (!pedido.concepto) continue;

    const clave =
      pedido.bolirana_partida_id != null
        ? `partida-${pedido.bolirana_partida_id}`
        : `pedido-${pedido.id}`;
    const acumulado = cargos.get(clave);
    if (acumulado) {
      acumulado.pedidos.push(pedido);
      acumulado.linea.cantidad += 1;
      acumulado.linea.subtotal = Number(
        (acumulado.linea.subtotal + Number(pedido.total || 0)).toFixed(2)
      );
      acumulado.linea.producto_nombre = tituloCargoGrupo(acumulado.pedidos);
      acumulado.linea.detalle = detalleCargoGrupo(acumulado.pedidos);
      continue;
    }

    const linea: LineaGeneral = {
      producto_id: 0,
      producto_nombre: tituloCargoGrupo([pedido]),
      cantidad: 1,
      subtotal: Number(pedido.total || 0),
      pedido_id: pedido.id,
      pedidoId: pedido.id,
      indice: 0,
      detalle: detalleCargoGrupo([pedido]),
      es_cargo: true,
    };
    cargos.set(clave, { linea, pedidos: [pedido] });
    lineas.push(linea);
  }

  return lineas;
}

export default function CuentaModal({
  mesaId,
  barraNumero = null,
  onClose,
  onDividir,
  onTransferir,
  onActualizado,
}: Props) {
  const [cuenta, setCuenta] = useState<Cuenta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mensaje, setMensaje] = useState<string | null>(null);
  const [procesando, setProcesando] = useState(false);
  const [errorCobro, setErrorCobro] = useState<string | null>(null);
  const [cobro, setCobro] = useState<Cobro | null>(null);

  const esBarra = barraNumero != null;
  const esIndividual = cuenta?.mesa_tipo === "individual";
  const etiqueta = esIndividual ? "cliente" : esBarra ? "barra" : "mesa";
  const enBolirana = Boolean(cuenta?.en_bolirana);
  const nombreBolirana = cuenta?.bolirana_nombre || "Bolirana";
  const usuario = JSON.parse(localStorage.getItem("user") || "{}");
  const usuarioId: number = usuario?.id || 1;
  const nombreUsuario: string =
    usuario?.nombre || usuario?.alias || "el usuario actual";

  const cargar = async () => {
    try {
      const data: any =
        barraNumero != null
          ? await api.getCuentaBarra(barraNumero)
          : await api.getCuentaMesa(mesaId);
      // El cliente individual se archiva al quedar saldado: la tarjeta ya no
      // existe en Gestión de mesas, así que la ventana se cierra sola.
      if (
        data.mesa_tipo === "individual" &&
        data.estado_mesa === "cerrada" &&
        Number(data.total || 0) === 0
      ) {
        onActualizado?.();
        onClose();
        return;
      }
      setCuenta(data);
      setError(null);
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    const timer = setTimeout(cargar, 0);
    return () => clearTimeout(timer);
  }, [mesaId, barraNumero]);

  const confirmarCobro = async (formaPago: string, liberar = false) => {
    if (!cobro) return;
    setProcesando(true);
    setErrorCobro(null);
    setError(null);
    setMensaje(null);
    try {
      if (cobro.tipo === "general") {
        if (barraNumero != null) {
          await api.cerrarGeneralBarra(
            barraNumero,
            formaPago,
            usuarioId,
            true
          );
        } else {
          await api.cerrarGeneralMesa(mesaId, formaPago, usuarioId, true);
        }
        setMensaje(
          `Cuenta General cobrada con ${formaPago} por ${nombreUsuario}. Las cuentas de clientes pendientes, si existen, siguen abiertas.`
        );
      } else if (cobro.tipo === "alias") {
        await api.pagarParticipante(
          cobro.participanteId,
          formaPago,
          usuarioId
        );
        setMensaje(
          `Cuenta de cliente "${cobro.alias}" cobrada con ${formaPago} por ${nombreUsuario}.`
        );
      } else {
        if (barraNumero != null) {
          await api.cerrarCuentaBarra(
            barraNumero,
            liberar,
            formaPago,
            usuarioId
          );
        } else {
          await api.cerrarCuentaMesa(
            mesaId,
            liberar,
            formaPago,
            usuarioId
          );
        }
        setCobro(null);
        onActualizado?.();
        onClose();
        return;
      }
      setCobro(null);
      await cargar();
      onActualizado?.();
    } catch (err: any) {
      setErrorCobro(err.message);
    } finally {
      setProcesando(false);
    }
  };

  const cerrarCobro = () => {
    if (procesando) return;
    setCobro(null);
    setErrorCobro(null);
  };

  const lineasGenerales = cuenta ? construirLineasGenerales(cuenta.pedidos) : [];

  const clientes = cuenta
    ? cuenta.divisiones.flatMap((division) =>
        division.participantes.map((participante) => ({
          ...participante,
          divisionId: division.id,
        }))
      )
    : [];

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-box modal-xl" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3>
            {cuenta
              ? cuenta.mesa_tipo === "individual"
                ? `Cuenta — ${cuenta.mesa_nombre || "Cliente"} (Individual)`
                : `Cuenta ${esBarra ? "Barra" : "Mesa"} ${cuenta.mesa_numero}`
              : "Cargando cuenta..."}
          </h3>
          <button className="btn-icon" onClick={onClose} title="Cerrar">
            <Icon nombre="cerrar" size={15} />
          </button>
        </div>

        {error && <p className="error-msg">{error}</p>}
        {mensaje && <p className="success-msg">{mensaje}</p>}

        {enBolirana && (
          <div className="cuenta-bolirana-aviso" role="alert">
            <span className="cuenta-bolirana-aviso-icono">
              <Icon nombre="candado" size={17} />
            </span>
            <p>
              <strong>En partida en {nombreBolirana}.</strong> No se puede
              cobrar ni cerrar esta cuenta hasta finalizar y liquidar la
              partida.
            </p>
          </div>
        )}

        {cuenta && (
          <>
            <div className="cuenta-resumen">
              <div className="cuenta-resumen-item cuenta-resumen-item--general">
                <span>
                  <Icon nombre="recibo" size={14} />
                  Cuenta General
                </span>
                <strong>{formatearPrecio(cuenta.total_general || 0)}</strong>
              </div>
              <div className="cuenta-resumen-item cuenta-resumen-item--clientes">
                <span>
                  <Icon nombre="usuarios" size={14} />
                  Cuentas de clientes pendientes
                </span>
                <strong>{formatearPrecio(cuenta.total_divisiones || 0)}</strong>
              </div>
              <div className="cuenta-total">
                <span>Total pendiente</span>
                <strong>{formatearPrecio(cuenta.total)}</strong>
              </div>
            </div>

            <div className="cuenta-scroll">
              {cuenta.pedidos.length === 0 && clientes.length === 0 && (
                <p className="empty-state">La cuenta está vacía.</p>
              )}

              <div className="cuenta-grupo cuenta-grupo--general">
                <div className="cuenta-grupo-head">
                  <div>
                    <h4>
                      Cuenta General de{" "}
                      {esIndividual
                        ? "el cliente"
                        : esBarra
                        ? "la barra"
                        : "la mesa"}
                    </h4>
                    <span className="muted small">
                      {cuenta.pedidos.length} pedido(s) ·{" "}
                      {formatearPrecio(cuenta.total_general || 0)}
                    </span>
                  </div>
                  {cuenta.total_general > 0 && (
                    <button
                      className="btn-primary btn-small cuenta-cobro-btn"
                      onClick={() =>
                        setCobro({
                          tipo: "general",
                          total: cuenta.total_general,
                        })
                      }
                      disabled={procesando || enBolirana}
                      title={
                        enBolirana
                          ? `Finaliza la partida en ${nombreBolirana} para cobrar la cuenta.`
                          : undefined
                      }
                    >
                      Cobrar Cuenta General
                    </button>
                  )}
                </div>

                {lineasGenerales.length === 0 ? (
                  <p className="muted small">
                    Sin productos pendientes en la Cuenta General.
                  </p>
                ) : (
                  lineasGenerales.map((item, indice) => (
                    <div
                      className="cuenta-linea"
                      key={`general-${item.pedidoId}-${
                        item.producto_id ?? indice
                      }-${item.indice}`}
                    >
                      <span className="cuenta-linea-texto">
                        {item.es_cargo
                          ? item.producto_nombre
                          : `${item.cantidad} × ${item.producto_nombre}`}
                        {item.detalle && (
                          <small className="cuenta-linea-detalle">
                            {item.detalle}
                          </small>
                        )}
                      </span>
                      <strong>{formatearPrecio(item.subtotal)}</strong>
                    </div>
                  ))
                )}
              </div>

              {clientes.map((cliente) => (
                <div
                  key={`cliente-${cliente.id}`}
                  className="cuenta-grupo cuenta-grupo--cliente"
                >
                  <div className="cuenta-grupo-head">
                    <div>
                      <h4>
                        Cuenta de cliente {cliente.alias}{" "}
                        {cliente.pagado && (
                          <span className="badge badge-success">pagado</span>
                        )}
                      </h4>
                      <span className="muted small">
                        {cliente.items.length} línea(s) ·{" "}
                        {formatearPrecio(cliente.subtotal)}
                      </span>
                    </div>
                    {!cliente.pagado && (
                      <button
                        className="btn-primary btn-small cuenta-cobro-btn"
                        title={
                          enBolirana
                            ? `Finaliza la partida en ${nombreBolirana} para cobrar esta cuenta.`
                            : `Cobrar solo la cuenta de ${cliente.alias}`
                        }
                        onClick={() =>
                          setCobro({
                            tipo: "alias",
                            participanteId: cliente.id,
                            alias: cliente.alias,
                            total: cliente.subtotal,
                          })
                        }
                        disabled={procesando || enBolirana}
                      >
                        Cobrar cuenta {cliente.alias}
                      </button>
                    )}
                  </div>

                  {cliente.pagado && (
                    <span className="cuenta-pago-info">
                      Pagado con {cliente.forma_pago || "—"}
                      {cliente.fecha_pago
                        ? ` · ${formatearFechaHora(cliente.fecha_pago)}`
                        : ""}
                    </span>
                  )}

                  {cliente.items.length === 0 ? (
                    <p className="muted small">
                      Sin productos ni cargos en esta cuenta de cliente.
                    </p>
                  ) : (
                    cliente.items.map((item, indice) => (
                      <div
                        className={
                          item.es_cargo
                            ? "cuenta-linea cuenta-linea--cargo"
                            : "cuenta-linea"
                        }
                        key={`cliente-${cliente.id}-${
                          item.participante_item_id ??
                          item.participante_cargo_id ??
                          item.producto_id ??
                          indice
                        }-${indice}`}
                      >
                        <span className="cuenta-linea-texto">
                          {item.es_cargo
                            ? item.producto_nombre
                            : `${item.cantidad} × ${item.producto_nombre}`}
                          {item.detalle && (
                            <small className="cuenta-linea-detalle">
                              {item.detalle}
                            </small>
                          )}
                        </span>
                        <strong>{formatearPrecio(item.subtotal)}</strong>
                      </div>
                    ))
                  )}
                </div>
              ))}
            </div>

            <div className="modal-actions modal-actions-wrap">
              {onDividir && (
                <button
                  className="btn-secondary"
                  onClick={onDividir}
                  disabled={procesando || enBolirana}
                  title={
                    enBolirana
                      ? `Finaliza la partida en ${nombreBolirana} para dividir la cuenta.`
                      : undefined
                  }
                >
                  <Icon nombre="filtrar" size={16} />
                  Dividir cuenta
                </button>
              )}
              {onTransferir && (
                <button
                  className="btn-secondary"
                  onClick={onTransferir}
                  disabled={procesando || enBolirana}
                  title={
                    enBolirana
                      ? `Finaliza la partida en ${nombreBolirana} para transferir la cuenta.`
                      : undefined
                  }
                >
                  <Icon nombre="transferencia" size={16} />
                  Transferir cuenta
                </button>
              )}
              <button
                className="btn-primary"
                onClick={() =>
                  setCobro({
                    tipo: "cuenta",
                    total: cuenta.total,
                  })
                }
                disabled={procesando || cuenta.total === 0 || enBolirana}
                title={
                  enBolirana
                    ? `Finaliza la partida en ${nombreBolirana} para cobrar la cuenta.`
                    : undefined
                }
              >
                <Icon nombre="caja" size={16} />
                Cobrar cuenta total
              </button>
            </div>

            <p className="muted small">
              "Cobrar Cuenta General" cobra únicamente los pedidos generales.
              "Cobrar cuenta [Nombre del cliente]" cobra solo la parte de un
              cliente. "Cobrar cuenta total" cobra la Cuenta General y todas las
              cuentas de clientes pendientes.
            </p>
          </>
        )}

        {cobro && (
          <CobroModal
            titulo={
              cobro.tipo === "general"
                ? "Cobrar Cuenta General"
                : cobro.tipo === "alias"
                ? `Cobrar cuenta de "${cobro.alias}"`
                : esIndividual
                ? `Cobrar cuenta total de ${cuenta?.mesa_nombre || "el cliente"}`
                : `Cobrar cuenta total de la ${etiqueta}`
            }
            total={cobro.total}
            extra={
              cobro.tipo === "general"
                ? "Solo se cobra la Cuenta General. Las cuentas de clientes pendientes, si existen, permanecen abiertas."
                : cobro.tipo === "alias"
                ? `Se registra el pago de ${cobro.alias} con ${nombreUsuario}.`
                : esIndividual
                ? "Se cobrarán la Cuenta General y todas las cuentas pendientes. Al cobrar, la tarjeta del cliente individual se cierra y desaparece de Gestión de mesas."
                : "Se cobrarán la Cuenta General y todas las cuentas de clientes pendientes. \"Aceptar\" mantiene el lugar ocupado; \"Aceptar y liberar mesa\" lo deja disponible."
            }
            procesando={procesando}
            error={errorCobro}
            confirmar={(formaPago) => confirmarCobro(formaPago, false)}
            confirmarLiberar={
              cobro.tipo === "cuenta" && !esIndividual
                ? (formaPago) => confirmarCobro(formaPago, true)
                : undefined
            }
            textoConfirmar="Aceptar"
            textoLiberar="Aceptar y liberar mesa"
            onClose={cerrarCobro}
          />
        )}
      </div>
    </div>
  );
}
