/**
 * Modal para iniciar una partida de Bolirana.
 *
 * Reutiliza la última configuración finalizada de la máquina (participantes,
 * cuentas y equipos) para reducir la carga operativa. El bartender puede
 * quitar jugadores con [X], agregar nuevos y cambiar equipos sin tocar los
 * alias, mesas, divisiones, consumos ni el historial real.
 */

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../services/api";
import { formatearFechaHora } from "../utils/format";
import Icon from "./Icon";
import type {
  Bolirana,
  ConfiguracionPartidaAnterior,
  ParticipanteConfigAnterior,
} from "../types/bolirana";

interface MesaDisponible {
  id: number;
  numero: number;
  tipo: string;
  estado: string;
  grupo?: string | null;
  nombre?: string | null;
  en_bolirana?: boolean;
  posiciones?: { id: number; estado: string }[];
}

type Modalidad = "directo" | "equipos";
type CuentaTipo = "mesa" | "individual" | "barra";

interface AliasSeleccion {
  nombre: string;
  /** Cuenta de origen codificada: mesa:ID | individual:ID | barra:N. */
  origen: string;
}

interface CuentaInfo {
  clave: string;
  tipo: CuentaTipo;
  etiqueta: string;
  mesaId?: number;
  barraNumero?: number;
  nombre?: string | null;
}

interface Seleccionado {
  clave: string;
  etiqueta: string;
  tipo: "mesa" | "individual" | "barra" | "alias";
  mesaId?: number;
  barraNumero?: number;
  alias?: AliasSeleccion;
}

interface Props {
  bolirana: Bolirana;
  mesas: MesaDisponible[];
  onClose: () => void;
  onIniciado: () => void;
}

const EQUIPOS_INICIALES = ["Equipo A", "Equipo B"];

const claveMesa = (id: number) => `mesa:${id}`;
const claveIndividual = (id: number) => `individual:${id}`;
const claveBarra = (numero: number) => `barra:${numero}`;
// Un mismo nombre puede repetirse si está vinculado a cuentas distintas.
const claveAlias = (nombre: string, origen: string) =>
  `alias:${nombre.trim().toLowerCase()}:${origen}`;

const ordenCuenta: Record<CuentaTipo, number> = {
  mesa: 0,
  individual: 1,
  barra: 2,
};

export default function IniciarPartidaBoliranaModal({
  bolirana,
  mesas,
  onClose,
  onIniciado,
}: Props) {
  const usuario = JSON.parse(localStorage.getItem("user") || "{}");
  const usuarioId = Number(usuario?.id) || 1;

  const [modalidad, setModalidad] = useState<Modalidad>("directo");
  // Cuentas que compiten directamente (mesa, barra o cliente individual).
  const [directas, setDirectas] = useState<string[]>([]);
  const [alias, setAlias] = useState<AliasSeleccion[]>([]);
  // Cuentas abiertas con "+ Jugador" que aún no compiten por sí mismas.
  const [cuentasAbiertas, setCuentasAbiertas] = useState<string[]>([]);
  const [nuevoJugador, setNuevoJugador] = useState<Record<string, string>>({});
  const [equipos, setEquipos] = useState<string[]>(EQUIPOS_INICIALES);
  const [nuevoEquipo, setNuevoEquipo] = useState("");
  const [equipoAsignado, setEquipoAsignado] = useState<
    Record<string, string>
  >({});
  const [error, setError] = useState<string | null>(null);
  const [procesando, setProcesando] = useState(false);

  const [configuracionAnterior, setConfiguracionAnterior] =
    useState<ConfiguracionPartidaAnterior | null>(null);
  const [cargandoAnterior, setCargandoAnterior] = useState(true);
  const [reusoAplicado, setReusoAplicado] = useState(false);
  const [reusoDescartado, setReusoDescartado] = useState(false);
  const inputsJugador = useRef<Record<string, HTMLInputElement | null>>({});

  useEffect(() => {
    let activo = true;
    setCargandoAnterior(true);
    api
      .getConfiguracionAnteriorBolirana(bolirana.id)
      .then((datos: ConfiguracionPartidaAnterior) => {
        if (activo) setConfiguracionAnterior(datos);
      })
      .catch(() => {
        if (activo) setConfiguracionAnterior(null);
      })
      .finally(() => {
        if (activo) setCargandoAnterior(false);
      });
    return () => {
      activo = false;
    };
  }, [bolirana.id]);

  const mesasLibres = useMemo(
    () =>
      mesas.filter(
        (m) =>
          m.tipo !== "barra" &&
          m.tipo !== "individual" &&
          m.estado === "ocupada" &&
          !m.en_bolirana
      ),
    [mesas]
  );

  const individualesActivos = useMemo(
    () =>
      mesas.filter(
        (m) =>
          m.tipo === "individual" && m.estado === "ocupada" && !m.en_bolirana
      ),
    [mesas]
  );

  const barrasLibres = useMemo(
    () =>
      mesas.filter(
        (m) =>
          m.tipo === "barra" &&
          !m.en_bolirana &&
          (m.estado === "ocupada" ||
            (m.posiciones || []).some((p) => p.estado === "ocupada"))
      ),
    [mesas]
  );

  const cuentaMesa = (m: MesaDisponible): CuentaInfo => ({
    clave: claveMesa(m.id),
    tipo: "mesa",
    etiqueta: `Mesa ${m.numero}`,
    mesaId: m.id,
  });

  const cuentaIndividual = (m: MesaDisponible): CuentaInfo => ({
    clave: claveIndividual(m.id),
    tipo: "individual",
    etiqueta: `Individual — ${m.nombre || "Cliente"}`,
    mesaId: m.id,
    nombre: m.nombre,
  });

  const cuentaBarra = (m: MesaDisponible): CuentaInfo => ({
    clave: claveBarra(m.numero),
    tipo: "barra",
    etiqueta: `Barra ${m.numero}`,
    barraNumero: m.numero,
    nombre: m.grupo,
  });

  // Cuentas visibles: las disponibles ahora y las que ya están en la partida
  // (aunque hayan cambiado de estado) para poder quitarlas o terminarlas.
  const cuentasDisponibles = useMemo<CuentaInfo[]>(() => {
    const mapa = new Map<string, CuentaInfo>();
    const agregar = (cuenta: CuentaInfo) => {
      if (!mapa.has(cuenta.clave)) mapa.set(cuenta.clave, cuenta);
    };

    mesasLibres.forEach((m) => agregar(cuentaMesa(m)));
    individualesActivos.forEach((m) => agregar(cuentaIndividual(m)));
    barrasLibres.forEach((m) => agregar(cuentaBarra(m)));

    [...directas, ...alias.map((j) => j.origen), ...cuentasAbiertas].forEach(
      (clave) => {
        if (mapa.has(clave)) return;
        const [tipo, valor] = clave.split(":");
        if (tipo === "mesa" || tipo === "individual") {
          const mesa = mesas.find((m) => m.id === Number(valor));
          if (!mesa) return;
          agregar({
            clave,
            tipo: tipo as "mesa" | "individual",
            etiqueta:
              tipo === "individual"
                ? `Individual — ${mesa.nombre || "Cliente"}`
                : `Mesa ${mesa.numero}`,
            mesaId: mesa.id,
            nombre: mesa.nombre,
          });
        } else if (tipo === "barra") {
          const numero = Number(valor);
          const barra = mesas.find(
            (m) => m.tipo === "barra" && m.numero === numero
          );
          agregar({
            clave,
            tipo: "barra",
            etiqueta: `Barra ${numero}`,
            barraNumero: numero,
            nombre: barra?.grupo,
          });
        }
      }
    );

    return Array.from(mapa.values()).sort((a, b) => {
      if (ordenCuenta[a.tipo] !== ordenCuenta[b.tipo]) {
        return ordenCuenta[a.tipo] - ordenCuenta[b.tipo];
      }
      return a.etiqueta.localeCompare(b.etiqueta, "es", { numeric: true });
    });
  }, [
    mesasLibres,
    individualesActivos,
    barrasLibres,
    directas,
    alias,
    cuentasAbiertas,
    mesas,
  ]);

  const etiquetaOrigen = (origen: string) => {
    const cuenta = cuentasDisponibles.find((c) => c.clave === origen);
    if (cuenta) return cuenta.etiqueta;
    const [tipo, valor] = origen.split(":");
    if (tipo === "mesa") {
      const mesa = mesas.find((m) => m.id === Number(valor));
      return mesa ? `Mesa ${mesa.numero}` : "Mesa";
    }
    if (tipo === "individual") {
      const mesa = mesas.find((m) => m.id === Number(valor));
      return `Individual — ${mesa?.nombre || "Cliente"}`;
    }
    if (tipo === "barra") return `Barra ${valor}`;
    return "";
  };

  const seleccionados = useMemo<Seleccionado[]>(() => {
    const lista: Seleccionado[] = [];
    directas.forEach((clave) => {
      const cuenta = cuentasDisponibles.find((c) => c.clave === clave);
      if (!cuenta) return;
      lista.push({
        clave,
        etiqueta: cuenta.etiqueta,
        tipo: cuenta.tipo,
        mesaId: cuenta.mesaId,
        barraNumero: cuenta.barraNumero,
      });
    });
    alias.forEach((jugador) => {
      const origen = etiquetaOrigen(jugador.origen);
      lista.push({
        clave: claveAlias(jugador.nombre, jugador.origen),
        etiqueta: origen
          ? `${jugador.nombre} → ${origen}`
          : jugador.nombre,
        tipo: "alias",
        alias: jugador,
      });
    });
    return lista;
  }, [directas, alias, cuentasDisponibles]);

  const cuentasPartida = useMemo(() => {
    return cuentasDisponibles
      .map((cuenta) => {
        const directa = directas.includes(cuenta.clave);
        const jugadores = alias.filter((j) => j.origen === cuenta.clave);
        const abierta = cuentasAbiertas.includes(cuenta.clave);
        if (!directa && jugadores.length === 0 && !abierta) return null;
        return { cuenta, directa, jugadores };
      })
      .filter(
        (
          fila
        ): fila is {
          cuenta: CuentaInfo;
          directa: boolean;
          jugadores: AliasSeleccion[];
        } => fila !== null
      );
  }, [cuentasDisponibles, directas, alias, cuentasAbiertas]);

  const totalParticipantes = seleccionados.length;

  const registrarEquipo = (clave: string) => {
    if (modalidad !== "equipos") return;
    const inicial = equipos[0] || "Equipo A";
    setEquipoAsignado((actual) =>
      actual[clave] ? actual : { ...actual, [clave]: inicial }
    );
  };

  const quitarEquipo = (clave: string) => {
    setEquipoAsignado((actual) => {
      if (!(clave in actual)) return actual;
      const copia = { ...actual };
      delete copia[clave];
      return copia;
    });
  };

  const cambiarModalidad = (nueva: Modalidad) => {
    setModalidad(nueva);
    setError(null);
    if (nueva === "equipos") {
      const inicial = equipos[0] || "Equipo A";
      setEquipoAsignado((actual) => {
        const copia = { ...actual };
        seleccionados.forEach((seleccionado) => {
          if (!copia[seleccionado.clave]) {
            copia[seleccionado.clave] = inicial;
          }
        });
        return copia;
      });
    }
  };

  const alternarDirecta = (cuenta: CuentaInfo) => {
    const clave = cuenta.clave;
    if (directas.includes(clave)) {
      setDirectas((actual) => actual.filter((c) => c !== clave));
      quitarEquipo(clave);
      setError(null);
      return;
    }

    // Un cliente individual representa a una sola persona.
    if (cuenta.tipo === "individual") {
      const vinculado = alias.find((j) => j.origen === clave);
      if (vinculado) {
        setError(
          `La cuenta individual ya está vinculada al jugador ${vinculado.nombre}.`
        );
        return;
      }
    }

    setDirectas((actual) => [...actual, clave]);
    registrarEquipo(clave);
    setCuentasAbiertas((actual) => actual.filter((c) => c !== clave));
    setError(null);
  };

  const abrirCuentaParaJugador = (cuenta: CuentaInfo) => {
    if (
      cuenta.tipo === "individual" &&
      (directas.includes(cuenta.clave) ||
        alias.some((j) => j.origen === cuenta.clave))
    ) {
      setError("Ese cliente individual ya está participando en esta partida.");
      return;
    }
    setCuentasAbiertas((actual) =>
      actual.includes(cuenta.clave) ? actual : [...actual, cuenta.clave]
    );
    setError(null);
    window.setTimeout(() => {
      inputsJugador.current[cuenta.clave]?.focus();
    }, 0);
  };

  const agregarJugador = (cuenta: CuentaInfo) => {
    const nombre = (nuevoJugador[cuenta.clave] || "").trim();
    if (!nombre) return;

    if (cuenta.tipo === "individual") {
      if (
        directas.includes(cuenta.clave) ||
        alias.some((j) => j.origen === cuenta.clave)
      ) {
        setError(
          "Ese cliente individual ya está participando en esta partida."
        );
        return;
      }
    }

    const duplicado = alias.some(
      (j) =>
        j.nombre.toLowerCase() === nombre.toLowerCase() &&
        j.origen === cuenta.clave
    );
    if (duplicado) {
      setError(`El jugador ${nombre} ya está en la lista con ${cuenta.etiqueta}.`);
      return;
    }

    setAlias((actual) => [...actual, { nombre, origen: cuenta.clave }]);
    registrarEquipo(claveAlias(nombre, cuenta.clave));
    setNuevoJugador((actual) => ({ ...actual, [cuenta.clave]: "" }));
    setError(null);
    window.setTimeout(() => {
      inputsJugador.current[cuenta.clave]?.focus();
    }, 0);
  };

  const quitarAlias = (jugador: AliasSeleccion) => {
    setAlias((actual) =>
      actual.filter(
        (a) => !(a.nombre === jugador.nombre && a.origen === jugador.origen)
      )
    );
    quitarEquipo(claveAlias(jugador.nombre, jugador.origen));
    setError(null);
  };

  const agregarEquipo = () => {
    const limpio = nuevoEquipo.trim();
    if (!limpio) return;
    if (equipos.some((e) => e.toLowerCase() === limpio.toLowerCase())) {
      setError("Ese equipo ya existe.");
      return;
    }
    setEquipos((actual) => [...actual, limpio]);
    setNuevoEquipo("");
    setError(null);
  };

  const quitarNombreEquipo = (nombre: string) => {
    if (seleccionados.some((s) => equipoAsignado[s.clave] === nombre)) {
      setError("No puedes quitar un equipo que tiene integrantes.");
      return;
    }
    if (equipos.length <= 2) {
      setError("La partida por equipos necesita al menos dos equipos.");
      return;
    }
    setEquipos((actual) => actual.filter((e) => e !== nombre));
    setError(null);
  };

  // ------------------------------------------------------------------
  // Reutilización de la partida anterior
  // ------------------------------------------------------------------

  const configDisponibleAhora = (
    participante: ParticipanteConfigAnterior
  ): boolean => {
    if (!participante.disponible) return false;

    if (participante.tipo === "barra") {
      const barra = mesas.find(
        (m) =>
          m.tipo === "barra" && m.numero === participante.barra_numero
      );
      if (!barra || barra.en_bolirana) return false;
      return (
        barra.estado === "ocupada" ||
        (barra.posiciones || []).some((p) => p.estado === "ocupada")
      );
    }

    if (participante.tipo === "mesa") {
      const mesa = mesas.find((m) => m.id === participante.mesa_id);
      return !!mesa && mesa.estado === "ocupada" && !mesa.en_bolirana;
    }

    if (participante.origen_tipo === "barra") {
      const barra = mesas.find(
        (m) =>
          m.tipo === "barra" &&
          m.numero === participante.origen_barra_numero
      );
      if (!barra || barra.en_bolirana) return false;
      return (
        barra.estado === "ocupada" ||
        (barra.posiciones || []).some((p) => p.estado === "ocupada")
      );
    }

    const mesa = mesas.find((m) => m.id === participante.origen_mesa_id);
    return !!mesa && mesa.estado === "ocupada" && !mesa.en_bolirana;
  };

  const motivoNoDisponible = (
    participante: ParticipanteConfigAnterior
  ): string | null => {
    if (!participante.disponible) {
      return participante.motivo || "No disponible ahora.";
    }
    if (!configDisponibleAhora(participante)) {
      return "La cuenta cambió de estado.";
    }
    return null;
  };

  const configPreview = useMemo(() => {
    const config = configuracionAnterior;
    if (!config?.disponible) return null;
    const grupos = new Map<string, ParticipanteConfigAnterior[]>();
    const sueltos: ParticipanteConfigAnterior[] = [];
    config.participantes.forEach((participante) => {
      const equipo = (participante.equipo || "").trim();
      if (equipo) {
        const integrantes = grupos.get(equipo) || [];
        integrantes.push(participante);
        grupos.set(equipo, integrantes);
      } else {
        sueltos.push(participante);
      }
    });
    return { grupos: Array.from(grupos.entries()), sueltos };
  }, [configuracionAnterior]);

  const totalAnterior = configuracionAnterior?.participantes.length || 0;
  const disponiblesAnterior =
    configuracionAnterior?.participantes.filter(
      (p) => !motivoNoDisponible(p)
    ).length || 0;
  const noDisponiblesAnterior = totalAnterior - disponiblesAnterior;

  const origenConfig = (participante: ParticipanteConfigAnterior): string => {
    if (participante.origen_tipo === "barra") {
      return participante.origen_barra_numero
        ? `Barra ${participante.origen_barra_numero}`
        : "Barra";
    }
    if (participante.origen_tipo === "individual") {
      const mesa = mesas.find((m) => m.id === participante.origen_mesa_id);
      return `Individual — ${mesa?.nombre || "Cliente"}`;
    }
    if (participante.origen_mesa_id) {
      const mesa = mesas.find((m) => m.id === participante.origen_mesa_id);
      return mesa ? `Mesa ${mesa.numero}` : "Mesa";
    }
    return participante.etiqueta;
  };

  const descripcionConfig = (participante: ParticipanteConfigAnterior) =>
    participante.tipo === "alias"
      ? `${participante.alias || "Jugador"} → ${origenConfig(participante)}`
      : participante.etiqueta;

  const origenClaveConfig = (
    participante: ParticipanteConfigAnterior
  ): string | null => {
    if (participante.origen_tipo === "barra") {
      return participante.origen_barra_numero
        ? claveBarra(participante.origen_barra_numero)
        : null;
    }
    if (!participante.origen_mesa_id) return null;
    const mesa = mesas.find((m) => m.id === participante.origen_mesa_id);
    if (
      participante.origen_tipo === "individual" ||
      (mesa && mesa.tipo === "individual")
    ) {
      return claveIndividual(participante.origen_mesa_id);
    }
    return claveMesa(participante.origen_mesa_id);
  };

  const aplicarAnterior = () => {
    const config = configuracionAnterior;
    if (!config?.disponible) return;

    const disponibles = config.participantes.filter(
      (p) => !motivoNoDisponible(p)
    );
    const directasNuevas: string[] = [];
    const aliasNuevos: AliasSeleccion[] = [];
    const abiertas: string[] = [];
    const equiposAsignados: Record<string, string> = {};

    disponibles.forEach((participante) => {
      if (participante.tipo === "alias") {
        const origen = origenClaveConfig(participante);
        if (!origen || !participante.alias) return;
        aliasNuevos.push({ nombre: participante.alias, origen });
        if (!abiertas.includes(origen)) abiertas.push(origen);
        if (participante.equipo) {
          equiposAsignados[
            claveAlias(participante.alias, origen)
          ] = participante.equipo;
        }
        return;
      }

      if (participante.tipo === "barra") {
        if (!participante.barra_numero) return;
        const clave = claveBarra(participante.barra_numero);
        directasNuevas.push(clave);
        if (participante.equipo) {
          equiposAsignados[clave] = participante.equipo;
        }
        return;
      }

      if (!participante.mesa_id) return;
      const mesa = mesas.find((m) => m.id === participante.mesa_id);
      const clave =
        mesa && mesa.tipo === "individual"
          ? claveIndividual(mesa.id)
          : claveMesa(participante.mesa_id);
      directasNuevas.push(clave);
      if (participante.equipo) {
        equiposAsignados[clave] = participante.equipo;
      }
    });

    const nombresEquipos = new Set<string>(config.equipos);
    disponibles.forEach((p) => {
      if (p.equipo) nombresEquipos.add(p.equipo);
    });
    const equiposFinal = Array.from(nombresEquipos);
    EQUIPOS_INICIALES.forEach((nombre) => {
      if (equiposFinal.length < 2 && !nombresEquipos.has(nombre)) {
        equiposFinal.push(nombre);
        nombresEquipos.add(nombre);
      }
    });
    if (equiposFinal.length < 2) {
      equiposFinal.push(
        equiposFinal[0] === "Equipo A" ? "Equipo B" : "Equipo A"
      );
    }

    setDirectas(Array.from(new Set(directasNuevas)));
    setAlias(aliasNuevos);
    setCuentasAbiertas(abiertas);
    setEquipoAsignado(equiposAsignados);
    setModalidad(config.modalidad === "equipos" ? "equipos" : "directo");
    setEquipos(equiposFinal);
    setNuevoJugador({});
    setReusoAplicado(true);
    setReusoDescartado(false);
    setError(null);
  };

  const limpiarTodo = () => {
    setDirectas([]);
    setAlias([]);
    setCuentasAbiertas([]);
    setNuevoJugador({});
    setEquipoAsignado({});
    setModalidad("directo");
    setEquipos(EQUIPOS_INICIALES);
    setNuevoEquipo("");
    setError(null);
    setReusoAplicado(false);
    setReusoDescartado(true);
  };

  // ------------------------------------------------------------------
  // Envío
  // ------------------------------------------------------------------

  const enviar = async (evento?: FormEvent) => {
    evento?.preventDefault();
    if (procesando) return;

    if (totalParticipantes < 2) {
      setError("Selecciona al menos dos participantes para iniciar la partida.");
      return;
    }

    if (modalidad === "equipos") {
      const equiposConIntegrantes = new Set<string>();
      for (const seleccionado of seleccionados) {
        const equipo = (equipoAsignado[seleccionado.clave] || "").trim();
        if (!equipo) {
          setError(`Asigna un equipo a ${seleccionado.etiqueta}.`);
          return;
        }
        equiposConIntegrantes.add(equipo);
      }
      if (equiposConIntegrantes.size < 2) {
        setError(
          "Crea al menos dos equipos y asigna un integrante a cada uno."
        );
        return;
      }
    }

    setProcesando(true);
    setError(null);
    try {
      const participantes = seleccionados.map((seleccionado) => {
        const equipo =
          modalidad === "equipos"
            ? (equipoAsignado[seleccionado.clave] || "").trim()
            : undefined;

        if (
          seleccionado.tipo === "mesa" ||
          seleccionado.tipo === "individual"
        ) {
          return {
            tipo: "mesa",
            mesa_id: seleccionado.mesaId,
            equipo,
          };
        }
        if (seleccionado.tipo === "barra") {
          return {
            tipo: "barra",
            barra_numero: seleccionado.barraNumero,
            equipo,
          };
        }

        const jugador = seleccionado.alias!;
        const base = {
          tipo: "alias",
          alias: jugador.nombre,
          equipo,
        };

        const [tipoOrigen, valor] = jugador.origen.split(":");
        if (tipoOrigen === "barra") {
          return {
            ...base,
            origen_tipo: "barra" as const,
            origen_barra_numero: Number(valor),
          };
        }
        return {
          ...base,
          origen_tipo: tipoOrigen as "mesa" | "individual",
          origen_mesa_id: Number(valor),
        };
      });

      await api.iniciarPartidaBolirana(bolirana.id, {
        usuario_id: usuarioId,
        modalidad,
        participantes,
      });
      onIniciado();
      onClose();
    } catch (err: any) {
      setError(err?.message || "No se pudo iniciar la partida.");
    } finally {
      setProcesando(false);
    }
  };

  // ------------------------------------------------------------------
  // Render auxiliar
  // ------------------------------------------------------------------

  const renderCuentaOpcion = (cuenta: CuentaInfo) => {
    const directa = directas.includes(cuenta.clave);
    const jugadores = alias.filter((j) => j.origen === cuenta.clave);
    const individualOcupado =
      cuenta.tipo === "individual" && (directa || jugadores.length > 0);
    const puedeAgregar = !(
      cuenta.tipo === "individual" && individualOcupado
    );

    return (
      <div
        key={cuenta.clave}
        className={`bolirana-opcion bolirana-opcion--cuenta ${
          directa ? "bolirana-opcion--activa" : ""
        }`}
      >
        <label className="bolirana-opcion-check">
          <input
            type="checkbox"
            checked={directa}
            onChange={() => alternarDirecta(cuenta)}
            disabled={
              procesando ||
              (cuenta.tipo === "individual" && !directa && jugadores.length > 0)
            }
          />
          <span>{cuenta.etiqueta}</span>
        </label>
        {jugadores.length > 0 && (
          <span className="bolirana-opcion-conteo">
            {jugadores.length} jugador{jugadores.length === 1 ? "" : "es"}
          </span>
        )}
        {puedeAgregar && (
          <button
            type="button"
            className="bolirana-opcion-boton"
            onClick={() => abrirCuentaParaJugador(cuenta)}
            disabled={procesando}
            title={`Agregar un jugador a ${cuenta.etiqueta}`}
          >
            <Icon nombre="mas" size={12} />
            Jugador
          </button>
        )}
        {cuenta.tipo === "individual" && individualOcupado && !directa && (
          <span className="bolirana-opcion-nota">ya tiene jugador</span>
        )}
      </div>
    );
  };

  return (
    <div className="modal-overlay" onClick={procesando ? undefined : onClose}>
      <form
        className="modal-box modal-bolirana modal-xl"
        onClick={(e) => e.stopPropagation()}
        onSubmit={enviar}
      >
        <div className="modal-head">
          <h3>
            <Icon nombre="bolirana" size={17} />
            Iniciar partida — {bolirana.nombre}
          </h3>
          <button
            type="button"
            className="btn-icon"
            onClick={onClose}
            title="Cerrar"
            disabled={procesando}
          >
            <Icon nombre="cerrar" size={15} />
          </button>
        </div>

        {cargandoAnterior ? (
          <p className="muted small modal-nota">
            <Icon nombre="actualizar" size={14} />
            Buscando la configuración de la partida anterior...
          </p>
        ) : reusoAplicado ? (
          <div className="bolirana-reuso bolirana-reuso--aplicado">
            <div className="bolirana-reuso-head">
              <span className="bolirana-reuso-icono">
                <Icon nombre="check" size={16} />
              </span>
              <div>
                <strong>Configuración anterior cargada</strong>
                <p className="muted small">
                  Ajusta equipos, quita jugadores con [X] o agrega nuevos antes
                  de iniciar.
                </p>
              </div>
            </div>
            <div className="bolirana-reuso-acciones">
              <button
                type="button"
                className="btn-secondary"
                onClick={aplicarAnterior}
                disabled={procesando}
              >
                <Icon nombre="actualizar" size={14} />
                Volver a cargar
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={limpiarTodo}
                disabled={procesando}
              >
                Empezar de cero
              </button>
            </div>
          </div>
        ) : configuracionAnterior?.disponible && !reusoDescartado ? (
          <div className="bolirana-reuso">
            <div className="bolirana-reuso-head">
              <span className="bolirana-reuso-icono">
                <Icon nombre="actualizar" size={16} />
              </span>
              <div>
                <strong>Reutilizar configuración anterior</strong>
                <p className="muted small">
                  {configuracionAnterior.modalidad === "equipos"
                    ? "Por equipos"
                    : "Directo"}
                  {" · "}
                  {formatearFechaHora(configuracionAnterior.fecha_fin)}
                  {" · "}
                  {totalAnterior} participante{totalAnterior === 1 ? "" : "s"}
                </p>
              </div>
            </div>

            <div className="bolirana-reuso-resumen">
              {configPreview?.grupos.map(([equipo, integrantes]) => (
                <div key={equipo} className="bolirana-reuso-equipo">
                  <strong>{equipo}</strong>
                  <span className="bolirana-reuso-chips">
                    {integrantes.map((participante, indice) => {
                      const motivo = motivoNoDisponible(participante);
                      return (
                        <span
                          key={`${participante.tipo}-${participante.mesa_id}-${participante.barra_numero}-${participante.alias}-${indice}`}
                          className={`bolirana-reuso-chip ${
                            motivo ? "no-disponible" : ""
                          }`}
                          title={motivo || undefined}
                        >
                          {descripcionConfig(participante)}
                          {motivo ? " · no disponible" : ""}
                        </span>
                      );
                    })}
                  </span>
                </div>
              ))}
              {configPreview && configPreview.sueltos.length > 0 && (
                <div className="bolirana-reuso-equipo">
                  <strong>Participantes</strong>
                  <span className="bolirana-reuso-chips">
                    {configPreview.sueltos.map((participante, indice) => {
                      const motivo = motivoNoDisponible(participante);
                      return (
                        <span
                          key={`${participante.tipo}-${participante.mesa_id}-${participante.barra_numero}-${participante.alias}-${indice}`}
                          className={`bolirana-reuso-chip ${
                            motivo ? "no-disponible" : ""
                          }`}
                          title={motivo || undefined}
                        >
                          {descripcionConfig(participante)}
                          {motivo ? " · no disponible" : ""}
                        </span>
                      );
                    })}
                  </span>
                </div>
              )}
            </div>

            {noDisponiblesAnterior > 0 && (
              <p className="bolirana-reuso-aviso">
                <Icon nombre="info" size={14} />
                {noDisponiblesAnterior} participante
                {noDisponiblesAnterior === 1 ? "" : "s"} no{" "}
                {noDisponiblesAnterior === 1 ? "se puede" : "se pueden"}{" "}
                reutilizar ahora.
                {disponiblesAnterior > 0
                  ? ` Se cargarán ${disponiblesAnterior}.`
                  : " Inicia una nueva configuración."}
              </p>
            )}

            <div className="bolirana-reuso-acciones">
              <button
                type="button"
                className="btn-primary"
                onClick={aplicarAnterior}
                disabled={procesando || disponiblesAnterior === 0}
              >
                <Icon nombre="check" size={15} />
                Reutilizar configuración anterior
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={limpiarTodo}
                disabled={procesando}
              >
                Nueva configuración
              </button>
            </div>
          </div>
        ) : configuracionAnterior?.disponible && reusoDescartado ? (
          <div className="bolirana-reuso bolirana-reuso--descartado">
            <span>
              <Icon nombre="info" size={14} />
              Hay una partida anterior disponible.
            </span>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setReusoDescartado(false);
                setReusoAplicado(false);
              }}
              disabled={procesando}
            >
              Usar partida anterior
            </button>
          </div>
        ) : null}

        <p className="muted small modal-nota">
          <Icon nombre="info" size={14} />
          Elige las cuentas y agrega jugadores. Cada jugador queda vinculado a su
          mesa, barra o cliente individual; su consumo se cargará allí al
          finalizar.
        </p>

        <div className="bolirana-modalidad" role="group" aria-label="Modalidad">
          <button
            type="button"
            className={`bolirana-modalidad-opcion ${
              modalidad === "directo" ? "activa" : ""
            }`}
            onClick={() => cambiarModalidad("directo")}
            disabled={procesando}
          >
            <Icon nombre="usuario" size={15} />
            Directo
          </button>
          <button
            type="button"
            className={`bolirana-modalidad-opcion ${
              modalidad === "equipos" ? "activa" : ""
            }`}
            onClick={() => cambiarModalidad("equipos")}
            disabled={procesando}
          >
            <Icon nombre="usuarios" size={15} />
            Por equipos
          </button>
        </div>

        <div className="bolirana-modal-grid">
          <section>
            <h4>Mesas ocupadas</h4>
            {mesasLibres.length === 0 ? (
              <p className="muted small">No hay mesas disponibles.</p>
            ) : (
              <div className="bolirana-opciones">
                {mesasLibres.map((mesa) =>
                  renderCuentaOpcion(cuentaMesa(mesa))
                )}
              </div>
            )}
          </section>

          <section>
            <h4>Barras ocupadas</h4>
            {barrasLibres.length === 0 ? (
              <p className="muted small">
                No hay barras ocupadas disponibles.
              </p>
            ) : (
              <div className="bolirana-opciones">
                {barrasLibres.map((barra) =>
                  renderCuentaOpcion(cuentaBarra(barra))
                )}
              </div>
            )}
          </section>

          <section>
            <h4>Clientes individuales activos</h4>
            {individualesActivos.length === 0 ? (
              <p className="muted small">
                No hay clientes individuales activos.
              </p>
            ) : (
              <div className="bolirana-opciones">
                {individualesActivos.map((cliente) =>
                  renderCuentaOpcion(cuentaIndividual(cliente))
                )}
              </div>
            )}
          </section>
        </div>

        <section className="bolirana-alias-seccion">
          <h4>Jugadores y cuentas de la partida</h4>
          <p className="muted small">
            Cada jugador muestra la cuenta a la que se cargará su consumo. Usa
            [X] para quitarlo solo de esta partida: no se borran alias, mesas,
            cuentas, consumos ni historial.
          </p>

          {cuentasPartida.length === 0 ? (
            <p className="muted small">
              Selecciona una mesa, barra o cliente individual. Usa “+ Jugador”
              para agregar jugadores a una cuenta.
            </p>
          ) : (
            <div className="bolirana-participantes-lista">
              {cuentasPartida.map(({ cuenta, directa, jugadores }) => (
                <div key={cuenta.clave} className="bolirana-cuenta-card">
                  <div className="bolirana-cuenta-card-head">
                    <div className="bolirana-cuenta-card-titulo">
                      <strong>{cuenta.etiqueta}</strong>
                      <span
                        className={`bolirana-cuenta-card-tipo ${
                          directa ? "es-directa" : ""
                        }`}
                      >
                        {directa
                          ? "Cuenta participante"
                          : "Cuenta de jugadores"}
                      </span>
                    </div>
                    <div className="bolirana-cuenta-card-acciones">
                      {modalidad === "equipos" && directa && (
                        <select
                          value={equipoAsignado[cuenta.clave] || equipos[0]}
                          onChange={(e) =>
                            setEquipoAsignado((actual) => ({
                              ...actual,
                              [cuenta.clave]: e.target.value,
                            }))
                          }
                          disabled={procesando}
                          title={`Equipo de ${cuenta.etiqueta}`}
                        >
                          {equipos.map((equipo) => (
                            <option key={equipo} value={equipo}>
                              {equipo}
                            </option>
                          ))}
                        </select>
                      )}
                      {directa && (
                        <button
                          type="button"
                          className="btn-icon danger"
                          title={`Quitar ${cuenta.etiqueta} de esta partida`}
                          onClick={() => alternarDirecta(cuenta)}
                          disabled={procesando}
                        >
                          <Icon nombre="cerrar" size={12} />
                        </button>
                      )}
                      {!directa && jugadores.length === 0 && (
                        <button
                          type="button"
                          className="btn-icon"
                          title={`Cerrar ${cuenta.etiqueta}`}
                          onClick={() =>
                            setCuentasAbiertas((actual) =>
                              actual.filter((c) => c !== cuenta.clave)
                            )
                          }
                          disabled={procesando}
                        >
                          <Icon nombre="cerrar" size={12} />
                        </button>
                      )}
                    </div>
                  </div>

                  {jugadores.length > 0 && (
                    <div className="bolirana-cuenta-jugadores">
                      {jugadores.map((jugador) => {
                        const clave = claveAlias(
                          jugador.nombre,
                          jugador.origen
                        );
                        return (
                          <div key={clave} className="bolirana-jugador-fila">
                            <span className="bolirana-jugador-nombre">
                              {jugador.nombre}
                            </span>
                            <span className="bolirana-jugador-destino">
                              → {cuenta.etiqueta}
                            </span>
                            {modalidad === "equipos" && (
                              <select
                                value={
                                  equipoAsignado[clave] || equipos[0]
                                }
                                onChange={(e) =>
                                  setEquipoAsignado((actual) => ({
                                    ...actual,
                                    [clave]: e.target.value,
                                  }))
                                }
                                disabled={procesando}
                                title={`Equipo de ${jugador.nombre}`}
                              >
                                {equipos.map((equipo) => (
                                  <option key={equipo} value={equipo}>
                                    {equipo}
                                  </option>
                                ))}
                              </select>
                            )}
                            <button
                              type="button"
                              className="btn-icon danger"
                              title={`Quitar a ${jugador.nombre} de esta partida`}
                              onClick={() => quitarAlias(jugador)}
                              disabled={procesando}
                            >
                              <Icon nombre="cerrar" size={12} />
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {!(
                    cuenta.tipo === "individual" &&
                    (directa || jugadores.length > 0)
                  ) && (
                    <div className="bolirana-cuenta-agregar">
                      <input
                        ref={(el) => {
                          inputsJugador.current[cuenta.clave] = el;
                        }}
                        value={nuevoJugador[cuenta.clave] || ""}
                        onChange={(e) =>
                          setNuevoJugador((actual) => ({
                            ...actual,
                            [cuenta.clave]: e.target.value,
                          }))
                        }
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            agregarJugador(cuenta);
                          }
                        }}
                        placeholder={`Agregar jugador a ${cuenta.etiqueta}`}
                        maxLength={60}
                        disabled={procesando}
                      />
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => agregarJugador(cuenta)}
                        disabled={
                          procesando ||
                          !(nuevoJugador[cuenta.clave] || "").trim()
                        }
                      >
                        <Icon nombre="mas" size={14} />
                        Agregar
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {modalidad === "equipos" && (
          <section className="bolirana-equipos-seccion">
            <h4>Equipos</h4>
            <p className="muted small">
              Cambia el equipo de cada jugador con el selector de su fila. Los
              equipos sin integrantes no se incluyen en la partida.
            </p>
            <div className="bolirana-equipos-chips">
              {equipos.map((equipo) => {
                const integrantes = seleccionados.filter(
                  (seleccionado) =>
                    equipoAsignado[seleccionado.clave] === equipo
                ).length;
                return (
                  <span
                    key={equipo}
                    className="bolirana-chip bolirana-chip--equipo"
                  >
                    {equipo}
                    <span className="bolirana-equipo-conteo">
                      {integrantes}
                    </span>
                    <button
                      type="button"
                      className="btn-icon"
                      title={`Quitar ${equipo}`}
                      onClick={() => quitarNombreEquipo(equipo)}
                      disabled={procesando}
                    >
                      <Icon nombre="cerrar" size={12} />
                    </button>
                  </span>
                );
              })}
            </div>
            <div className="bolirana-alias-fila bolirana-equipo-fila">
              <input
                value={nuevoEquipo}
                onChange={(e) => setNuevoEquipo(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    agregarEquipo();
                  }
                }}
                placeholder="Ej.: Equipo C"
                maxLength={60}
                disabled={procesando}
              />
              <button
                type="button"
                className="btn-secondary"
                onClick={agregarEquipo}
                disabled={procesando || !nuevoEquipo.trim()}
              >
                <Icon nombre="mas" size={14} />
                Agregar equipo
              </button>
            </div>
          </section>
        )}

        <div className="bolirana-resumen-seleccion">
          Participantes seleccionados: <strong>{totalParticipantes}</strong>
          {modalidad === "equipos" && (
            <>
              {" · "}
              Equipos con integrantes:{" "}
              <strong>
                {
                  new Set(
                    seleccionados
                      .map((s) => equipoAsignado[s.clave])
                      .filter(Boolean)
                  ).size
                }
              </strong>
            </>
          )}
        </div>

        {error && <p className="error-msg">{error}</p>}

        <div className="modal-actions">
          <button
            type="button"
            className="btn-secondary"
            onClick={onClose}
            disabled={procesando}
          >
            Cancelar
          </button>
          <button type="submit" className="btn-primary" disabled={procesando}>
            <Icon nombre="check" size={15} />
            {procesando ? "Iniciando..." : "Iniciar partida"}
          </button>
        </div>
      </form>
    </div>
  );
}
