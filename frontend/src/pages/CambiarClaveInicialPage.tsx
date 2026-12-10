/** Cambio obligatorio de la clave inicial antes de operar. */

import { FormEvent, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { api } from "../services/api";
import { APP_VERSION } from "../version";

interface SesionGuardada {
  id?: number;
  rol?: string;
  debe_cambiar_clave?: boolean;
}

export default function CambiarClaveInicialPage() {
  const navigate = useNavigate();
  const usuario: SesionGuardada = JSON.parse(
    localStorage.getItem("user") || "{}"
  );
  const [password, setPassword] = useState("");
  const [confirmacion, setConfirmacion] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [cargando, setCargando] = useState(false);

  if (!usuario?.id) return <Navigate to="/" replace />;
  if (!usuario.debe_cambiar_clave) {
    return (
      <Navigate
        to={usuario.rol === "admin" ? "/admin" : "/bartender"}
        replace
      />
    );
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    if (password.length < 4) {
      setError("La nueva clave debe tener al menos 4 caracteres.");
      return;
    }
    if (password === "1234") {
      setError("La nueva clave no puede ser la clave inicial.");
      return;
    }
    if (password !== confirmacion) {
      setError("Las claves no coinciden.");
      return;
    }

    setCargando(true);
    try {
      await api.cambiarClave(Number(usuario.id), password);
      // El backend invalida todas las sesiones al cambiar la clave.
      localStorage.removeItem("user");
      navigate("/", {
        replace: true,
        state: { mensaje: "Clave actualizada. Inicia sesión de nuevo." },
      });
    } catch (err: any) {
      setError(err.message || "No se pudo cambiar la clave.");
    } finally {
      setCargando(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-card">
        <h1>Cambia tu clave inicial</h1>
        <p className="muted">
          Por seguridad, debes reemplazar la clave inicial antes de usar el
          sistema.
        </p>

        <form onSubmit={handleSubmit} className="login-form">
          <div className="form-group">
            <label htmlFor="nueva-clave">Nueva clave</label>
            <input
              id="nueva-clave"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Mínimo 4 caracteres"
              autoComplete="new-password"
              required
            />
          </div>

          <div className="form-group">
            <label htmlFor="confirmar-clave">Repetir nueva clave</label>
            <input
              id="confirmar-clave"
              type="password"
              value={confirmacion}
              onChange={(e) => setConfirmacion(e.target.value)}
              placeholder="Repite la clave"
              autoComplete="new-password"
              required
            />
          </div>

          <button
            type="submit"
            className="btn-primary btn-block"
            disabled={cargando}
          >
            {cargando ? "Guardando..." : "Cambiar clave"}
          </button>

          {error && <p className="error-msg">{error}</p>}
        </form>

        <p className="muted api-version">Inventario POS v{APP_VERSION}</p>
      </div>
    </div>
  );
}
