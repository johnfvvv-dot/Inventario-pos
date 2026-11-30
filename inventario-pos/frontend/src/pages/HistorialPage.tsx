/** Pantalla de Historial de Ventas - Administrador. Filtros por fecha, mesa, producto y forma de pago. */

import { useEffect, useState } from "react";
import { api } from "../services/api";
import {
  fechaParaArchivo,
  formatearFechaHora,
  formatearPrecio,
} from "../utils/format";
import {
  esPagoMixto,
  etiquetaFormaPago,
  formatearDetallePago,
  parsearPagoMixto,
} from "../utils/pagoMixto";
import Icon from "../components/Icon";

interface PedidoHistorial {
  id: number;
  fecha: string | null;
  estado: string;
  forma_pago: string;
  /** Desglose exacto de los métodos usados (uno o dos). */
  pagos?: PagoHistorial[];
  total: number;
  mesa_numero: number | null;
  mesa_etiqueta: string | null;
  usuario_nombre: string;
  usuario_cierre_nombre?: string;
  alias?: string | null;
  concepto?: string | null;
  concepto_detalle?: string | null;
  productos: string[];
}

interface PagoHistorial {
  forma_pago: string;
  monto: number;
}

interface Producto {
  id: number;
  nombre: string;
}

interface Mesa {
  id: number;
  numero: number;
  tipo?: string;
  grupo?: string | null;
}

const POR_PAGINA = 25;
const FILTROS_VACIOS = {
  desde: "",
  hasta: "",
  mesa: "" as number | "para-llevar" | "",
  producto: "" as number | "",
  forma_pago: "" as string | "",
};
type Filtros = typeof FILTROS_VACIOS;

const etiquetaMesa = (m: Mesa) =>
  m.tipo === "barra" ? `Barra ${m.numero}` : `Mesa ${m.numero}`;

/** Color semántico de la píldora según la forma de pago. */
const claseFormaPago = (forma: string): string => {
  const texto = (forma || "").toLowerCase();
  if (texto.startsWith("mixto")) return "badge badge-pago-mixto";
  if (texto.includes("efectivo")) return "badge badge-pago-efectivo";
  if (texto.includes("transfer")) return "badge badge-pago-transferencia";
  if (texto.includes("tarjeta")) return "badge badge-pago-tarjeta";
  return "badge badge-neutral";
};

/**
 * Devuelve siempre el origen del pedido ("Mesa N" / "Barra N").
 * Usa la etiqueta guardada y, si falta, la reconstruye desde el número
 * histórico (las plazas de barra se codifican como N*100 + posición).
 */
const etiquetaOrigen = (p: PedidoHistorial): string => {
  if (p.mesa_etiqueta) return p.mesa_etiqueta;
  if (p.mesa_numero != null) {
    const posicion = p.mesa_numero % 100;
    if (p.mesa_numero >= 100 && posicion >= 1 && posicion <= 20) {
      return `Barra ${Math.floor(p.mesa_numero / 100)}`;
    }
    return `Mesa ${p.mesa_numero}`;
  }
  return "—";
};

/**
 * Detalle completo del pago combinado para el tooltip del badge y el CSV.
 * Prefiere el desglose estructurado que envía el backend y recurre al texto
 * "Mixto: ..." solo si la respuesta es antigua.
 */
const detallePagoMixto = (p: PedidoHistorial): string => {
  const desdeApi = (p.pagos || [])
    .filter((pago) => pago && Number.isFinite(Number(pago.monto)))
    .map((pago) => ({
      forma: pago.forma_pago,
      etiqueta: etiquetaFormaPago(pago.forma_pago),
      monto: Number(pago.monto),
    }));
  if (desdeApi.length > 1) return formatearDetallePago(desdeApi);

  const parseados = parsearPagoMixto(p.forma_pago);
  if (parseados.length > 1) return formatearDetallePago(parseados);

  return p.forma_pago;
};

/** Un pedido es mixto si el backend lo marca o si trae dos pagos. */
const pedidoEsMixto = (p: PedidoHistorial): boolean =>
  esPagoMixto(p.forma_pago) || (p.pagos?.length ?? 0) > 1;

/** Consumo compartido de Bolirana ya compactado para la tabla. */
interface ConsumoCompartido {
  titulo: string;
  detalle: string | null;
  completo: string;
}

/**
 * Título compacto del cargo: "Bolirana #1 | Fabio | Equipo B".
 * Acepta el formato actual ("Bolirana #1 · Fabio (Equipo B)") y el legacy
 * ("Consumo Bolirana # 1 (Partida) — Fabio · Equipo B (Equipo perdedor)").
 */
const tituloCompactoBolirana = (titulo: string): string | null => {
  const coincidencia = titulo
    .trim()
    .match(/^(?:Consumo\s+)?Bolirana\s*#\s*(\d+)\b(.*)$/i);
  if (!coincidencia) return null;

  const numero = coincidencia[1];
  let resto = (coincidencia[2] || "")
    .replace(/^[\s·|—–-]+/, "")
    .replace(/\(\s*partida\s*\)/gi, "")
    .replace(/\(\s*equipo\s+(?:perdedor|ganador|empate)\s*\)/gi, "")
    .replace(/\s*[—–-]\s*equipo\s+(?:perdedor|ganador|empate)\s*$/gi, "")
    .trim();

  let jugador = "";
  let equipo = "";
  const equipoParentesis = resto.match(/\(([^)]*)\)/);
  if (equipoParentesis) {
    // El equipo puede venir entre paréntesis: "Fabio (Equipo B)" o "Ana (Azules)".
    equipo = equipoParentesis[1].trim();
    jugador = resto.replace(equipoParentesis[0], " ").trim();
  } else {
    const partes = resto
      .split(/\s*[·|—–]\s*/)
      .map((parte) => parte.trim())
      .filter(Boolean);
    if (partes.length === 1) {
      if (/^equipo\b/i.test(partes[0])) equipo = partes[0];
      else jugador = partes[0];
    } else if (partes.length > 1) {
      // En el formato legacy el equipo va al final: "Fabio · Equipo B".
      equipo = partes[partes.length - 1];
      jugador = partes.slice(0, -1).join(" y ");
    }
  }

  const piezas = [`Bolirana #${numero}`];
  if (jugador) piezas.push(jugador);
  if (equipo) piezas.push(equipo);
  return piezas.join(" | ");
};

/** Acorta el nombre solo en la línea visible; el detalle completo conserva el original. */
const nombreProductoCompacto = (nombre: string): string => {
  const sinMedida = nombre
    .replace(/\b\d+(?:[.,]\d+)?\s*(?:ml|cc|l|lt|litros?|g|gr|kg|oz)\b\.?/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!sinMedida) return nombre;
  const palabras = sinMedida.split(" ");
  if (palabras.length >= 3) {
    // "Clud Colombia Roja" -> "Clud Roja"; conserva la primera y la última.
    return `${palabras[0]} ${palabras[palabras.length - 1]}`;
  }
  return sinMedida;
};

/** Convierte "2 × Aguila 350ml" o "2 Aguila 350ml" en "Aguila x2". */
const productoCompacto = (parte: string): string => {
  const limpio = parte.trim();
  if (!limpio) return "";
  const coincidencia =
    limpio.match(/^(\d+)\s*(?:×|x)\s*(.+)$/i) ||
    limpio.match(/^(\d+)\s+(.+)$/);
  if (!coincidencia) return limpio;
  const cantidad = Number(coincidencia[1]);
  const nombre = coincidencia[2].trim();
  if (!Number.isFinite(cantidad) || cantidad <= 0 || !nombre) return limpio;
  return `${nombreProductoCompacto(nombre)} x${cantidad}`;
};

/**
 * Sub-línea compacta: "½ Consumo: Aguila x2 · Poker x2".
 * Acepta "½ de: ...", "Ronda completa: ..." y el legacy "Mitad de (...)".
 */
const detalleCompactoBolirana = (
  detalle: string
): { etiqueta: string; productos: string } | null => {
  let resto = detalle.trim();
  if (!resto) return null;

  let etiqueta = "";
  const fraccion = resto.match(/^(½|\d+\s*\/\s*\d+)\s*(?:de)?\s*:\s*/i);
  if (fraccion) {
    etiqueta = `${fraccion[1].replace(/\s+/g, "")} Consumo:`;
    resto = resto.slice(fraccion[0].length);
  } else if (/^mitad\s+de\s*:?\s*/i.test(resto)) {
    etiqueta = "½ Consumo:";
    resto = resto.replace(/^mitad\s+de\s*:?\s*/i, "");
  } else if (/^ronda\s+completa\s*:?\s*/i.test(resto)) {
    etiqueta = "Consumo completo:";
    resto = resto.replace(/^ronda\s+completa\s*:?\s*/i, "");
  } else if (/^consumo\s+completo\s*:?\s*/i.test(resto)) {
    etiqueta = "Consumo completo:";
    resto = resto.replace(/^consumo\s+completo\s*:?\s*/i, "");
  } else {
    return null;
  }

  resto = resto.trim().replace(/^\((.*)\)$/, "$1").trim();
  if (!resto) return null;

  const partes = resto.includes("·")
    ? resto.split(/\s*·\s*/)
    : resto.split(/\s*,\s*/);
  const productos = partes
    .map(productoCompacto)
    .filter(Boolean)
    .join(" · ");
  if (!productos) return null;

  return { etiqueta, productos };
};

/**
 * Detecta un cargo de Bolirana y devuelve el texto compacto. El detalle
 * completo original queda en `completo` para el tooltip y el desplegable.
 */
const compactarConsumoBolirana = (
  p: PedidoHistorial
): ConsumoCompartido | null => {
  const tituloOriginal = (
    p.concepto ||
    (p.productos.length === 1 ? p.productos[0] : "") ||
    ""
  ).trim();
  const titulo = tituloCompactoBolirana(tituloOriginal);
  if (!titulo) return null;

  const detalleOriginal = (p.concepto_detalle || "").trim();
  const detalle = detalleOriginal
    ? detalleCompactoBolirana(detalleOriginal)
    : null;

  return {
    titulo,
    detalle: detalle
      ? `${detalle.etiqueta} ${detalle.productos}`
      : detalleOriginal || null,
    completo: [tituloOriginal, detalleOriginal].filter(Boolean).join("\n"),
  };
};

export default function HistorialPage() {
  const [items, setItems] = useState<PedidoHistorial[]>([]);
  const [total, setTotal] = useState(0);
  const [pagina, setPagina] = useState(0);
  const [productos, setProductos] = useState<Producto[]>([]);
  const [mesas, setMesas] = useState<Mesa[]>([]);
  const [filtros, setFiltros] = useState<Filtros>({ ...FILTROS_VACIOS });
  // Filtros que están aplicados a la tabla (pueden diferir del formulario).
  const [aplicados, setAplicados] = useState<Filtros>({ ...FILTROS_VACIOS });
  const [exportando, setExportando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cargar = async () => {
    try {
      const paraLlevar = aplicados.mesa === "para-llevar";
      const mesaFiltro =
        typeof aplicados.mesa === "number" ? aplicados.mesa : undefined;
      const data: any = await api.getHistorial({
        desde: aplicados.desde || undefined,
        hasta: aplicados.hasta || undefined,
        mesa: mesaFiltro,
        producto: aplicados.producto || undefined,
        forma_pago: aplicados.forma_pago || undefined,
        origen: paraLlevar ? "para_llevar" : undefined,
        limite: POR_PAGINA,
        offset: pagina * POR_PAGINA,
      });
      setItems(data.items);
      setTotal(data.total);
      setError(null);
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    cargar();
  }, [aplicados, pagina]);

  useEffect(() => {
    (async () => {
      try {
        const [p, m]: any = await Promise.all([
          api.getProductos({ limite: 500 }),
          api.getMesas(),
        ]);
        setProductos(p.items);
        setMesas(m);
      } catch (err: any) {
        setError(err.message);
      }
    })();
  }, []);

  const aplicar = () => {
    setPagina(0);
    // Un objeto nuevo dispara la consulta aunque los valores no cambien.
    setAplicados({ ...filtros });
  };

  const limpiar = () => {
    const vacios = { ...FILTROS_VACIOS };
    setFiltros(vacios);
    setPagina(0);
    // Siempre se vuelve a consultar, incluso si ya se estaba en la página 0.
    setAplicados({ ...vacios });
  };

  const exportarCSV = async () => {
    setExportando(true);
    setError(null);
    try {
      // Se exportan TODAS las ventas del filtro aplicado, no solo la página
      // visible. Se recorre el endpoint por bloques de 500.
      const todos: PedidoHistorial[] = [];
      const limite = 500;
      let offset = 0;
      const paraLlevar = aplicados.mesa === "para-llevar";
      const mesaFiltro =
        typeof aplicados.mesa === "number" ? aplicados.mesa : undefined;

      while (true) {
        const data: any = await api.getHistorial({
          desde: aplicados.desde || undefined,
          hasta: aplicados.hasta || undefined,
          mesa: mesaFiltro,
          producto: aplicados.producto || undefined,
          forma_pago: aplicados.forma_pago || undefined,
          origen: paraLlevar ? "para_llevar" : undefined,
          limite,
          offset,
        });
        const bloque = Array.isArray(data.items) ? data.items : [];
        todos.push(...bloque);
        if (
          bloque.length === 0 ||
          todos.length >= Number(data.total || 0) ||
          offset > 20000
        ) {
          break;
        }
        offset += limite;
      }

      const filas: string[][] = [
        ["HISTORIAL DE VENTAS"],
        [
          "Pedido",
          "Fecha",
          "Mesa / Barra",
          "Cliente",
          "Usuario creador",
          "Cobrado por",
          "Forma de pago",
          "Total",
          "Productos",
          "Detalle",
        ],
        ...todos.map((p) => [
          String(p.id),
          formatearFechaHora(p.fecha),
          etiquetaOrigen(p),
          p.alias ||
            (p.mesa_etiqueta === "Para llevar" ? "Mostrador" : "Cuenta general"),
          p.usuario_nombre,
          p.usuario_cierre_nombre || "",
          // Una sola fila por venta; el CSV conserva el desglose completo
          // para que el cuadre por método siga siendo verificable.
          pedidoEsMixto(p)
            ? `Mixto: ${detallePagoMixto(p)}`
            : p.forma_pago,
          formatearPrecio(p.total),
          p.productos.join(" | "),
          p.concepto_detalle || "",
        ]),
      ];
      const csv = filas
        .map((f) => f.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(";"))
        .join("\n");
      const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const enlace = document.createElement("a");
      enlace.href = url;
      enlace.download = `historial-ventas-${fechaParaArchivo()}.csv`;
      enlace.click();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err.message || "No se pudo exportar el CSV");
    } finally {
      setExportando(false);
    }
  };

  const paginas = Math.max(1, Math.ceil(total / POR_PAGINA));

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h2>Historial de ventas</h2>
          <p className="page-subtitulo">
            Registro detallado de transacciones cobradas, responsables y
            desglose de productos
          </p>
        </div>
        <div className="filters page-head-acciones">
          <button className="btn-secondary" onClick={aplicar}>
            <Icon nombre="filtrar" size={16} />
            Aplicar filtros
          </button>
          <button className="btn-secondary" onClick={limpiar}>
            <Icon nombre="cerrar" size={16} />
            Limpiar
          </button>
          <button
            className="btn-primary"
            onClick={exportarCSV}
            disabled={exportando}
          >
            <Icon nombre="descargar" size={16} />
            {exportando ? "Exportando..." : "Exportar CSV"}
          </button>
        </div>
      </div>

      {error && <p className="error-msg">{error}</p>}

      {/* Filtros */}
      <div className="filtros-barra historial-filtros">
        <div className="form-group">
          <label>Desde</label>
          <input
            type="date"
            value={filtros.desde}
            onChange={(e) => setFiltros((f) => ({ ...f, desde: e.target.value }))}
          />
        </div>
        <div className="form-group">
          <label>Hasta</label>
          <input
            type="date"
            value={filtros.hasta}
            onChange={(e) => setFiltros((f) => ({ ...f, hasta: e.target.value }))}
          />
        </div>
        <div className="form-group">
          <label>Mesa / Barra</label>
          <select
            value={filtros.mesa}
            onChange={(e) =>
              setFiltros((f) => ({
                ...f,
                mesa:
                  e.target.value === "para-llevar"
                    ? "para-llevar"
                    : e.target.value
                    ? Number(e.target.value)
                    : "",
              }))
            }
          >
            <option value="">Todas</option>
            <option value="para-llevar">Para llevar</option>
            {mesas.map((m) => (
              <option key={m.id} value={m.id}>
                {etiquetaMesa(m)}
              </option>
            ))}
          </select>
        </div>
        <div className="form-group">
          <label>Producto</label>
          <select
            value={filtros.producto}
            onChange={(e) =>
              setFiltros((f) => ({
                ...f,
                producto: e.target.value ? Number(e.target.value) : "",
              }))
            }
          >
            <option value="">Todos</option>
            {productos.map((p) => (
              <option key={p.id} value={p.id}>
                {p.nombre}
              </option>
            ))}
          </select>
        </div>
        <div className="form-group">
          <label>Forma de pago</label>
          <select
            value={filtros.forma_pago}
            onChange={(e) => setFiltros((f) => ({ ...f, forma_pago: e.target.value }))}
          >
            <option value="">Todas</option>
            <option value="efectivo">Efectivo</option>
            <option value="tarjeta">Tarjeta</option>
            <option value="transferencia">Transferencia</option>
            <option value="mixto">Mixto</option>
          </select>
        </div>
      </div>

      <div className="panel tabla-card">
        <div className="table-wrap">
          <table className="historial-tabla">
            <thead>
              <tr>
                <th>#</th>
                <th>Fecha</th>
                <th>Mesa / Barra</th>
                <th>Cliente</th>
                <th>Usuario creador</th>
                <th>Cobrado por</th>
                <th>Forma de pago</th>
                <th>Productos</th>
                <th>Total</th>
              </tr>
            </thead>
            <tbody>
              {items.map((p) => {
                const mixto = pedidoEsMixto(p);
                const consumo = compactarConsumoBolirana(p);
                return (
                  <tr key={p.id}>
                    <td>{p.id}</td>
                    <td>{formatearFechaHora(p.fecha)}</td>
                    <td>{etiquetaOrigen(p)}</td>
                    <td>
                      {p.alias ? (
                        <span className="badge badge-warning">{p.alias}</span>
                      ) : p.mesa_etiqueta === "Para llevar" ? (
                        <span className="muted small">Mostrador</span>
                      ) : (
                        <span className="muted small">Cuenta general</span>
                      )}
                    </td>
                    <td>{p.usuario_nombre}</td>
                    <td>{p.usuario_cierre_nombre || "—"}</td>
                    <td>
                      <span
                        className={claseFormaPago(mixto ? "mixto" : p.forma_pago)}
                        title={mixto ? detallePagoMixto(p) : undefined}
                      >
                        {mixto ? "mixto" : p.forma_pago}
                      </span>
                    </td>
                    <td className="muted small historial-productos">
                      {consumo ? (
                        <details className="historial-consumo">
                          <summary title={consumo.completo}>
                            <span className="historial-consumo-titulo">
                              {consumo.titulo}
                              <Icon
                                nombre="chevron"
                                size={12}
                                className="historial-consumo-flecha"
                              />
                            </span>
                            {consumo.detalle && (
                              <span className="historial-detalle">
                                {consumo.detalle}
                              </span>
                            )}
                          </summary>
                          <span className="historial-consumo-completo">
                            {consumo.completo}
                          </span>
                        </details>
                      ) : (
                        <>
                          {p.productos.join(", ")}
                          {p.concepto_detalle && (
                            <span className="historial-detalle">
                              {p.concepto_detalle}
                            </span>
                          )}
                        </>
                      )}
                    </td>
                    <td className="historial-total">
                      <strong>{formatearPrecio(p.total)}</strong>
                    </td>
                  </tr>
                );
              })}
              {items.length === 0 && (
                <tr>
                  <td colSpan={9} className="empty-state">
                    No hay ventas que coincidan con los filtros.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="paginacion">
        <button
          className="btn-secondary btn-small"
          disabled={pagina === 0}
          onClick={() => setPagina((p) => p - 1)}
        >
          ‹ Anterior
        </button>
        <span className="muted small">
          Página {pagina + 1} de {paginas} · {total} ventas
        </span>
        <button
          className="btn-secondary btn-small"
          disabled={pagina >= paginas - 1}
          onClick={() => setPagina((p) => p + 1)}
        >
          Siguiente ›
        </button>
      </div>
    </div>
  );
}
