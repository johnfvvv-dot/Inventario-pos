/** Polling que se pausa cuando la pestaña no está visible. */

import { useEffect, useRef } from "react";

/**
 * Ejecuta ``callback`` cada ``intervaloMs`` solo con la pestaña visible.
 * Al volver a la pestaña se refresca de inmediato.
 */
export function usePollingVisible(callback: () => void, intervaloMs: number) {
  const callbackRef = useRef(callback);

  useEffect(() => {
    callbackRef.current = callback;
  }, [callback]);

  useEffect(() => {
    const ejecutar = () => {
      if (document.visibilityState === "visible") callbackRef.current();
    };
    const intervalo = window.setInterval(ejecutar, intervaloMs);
    const alVolver = () => {
      if (document.visibilityState === "visible") callbackRef.current();
    };
    document.addEventListener("visibilitychange", alVolver);
    return () => {
      window.clearInterval(intervalo);
      document.removeEventListener("visibilitychange", alVolver);
    };
  }, [intervaloMs]);
}
