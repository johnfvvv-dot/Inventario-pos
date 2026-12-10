/** Captura errores de render para evitar una pantalla en blanco. */

import { Component, ErrorInfo, ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Error no controlado en la interfaz:", error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          style={{
            alignItems: "center",
            display: "flex",
            flexDirection: "column",
            gap: "16px",
            justifyContent: "center",
            minHeight: "100vh",
            padding: "24px",
            textAlign: "center",
          }}
        >
          <h1>Algo salió mal</h1>
          <p style={{ maxWidth: "420px" }}>
            La pantalla encontró un error inesperado. Los datos guardados no se
            ven afectados.
          </p>
          <button
            onClick={() => window.location.reload()}
            style={{
              background: "#1f2937",
              border: "none",
              borderRadius: "8px",
              color: "#ffffff",
              cursor: "pointer",
              fontSize: "1rem",
              padding: "10px 20px",
            }}
            type="button"
          >
            Recargar
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}
