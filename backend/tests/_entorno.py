"""Configuración compartida de la base de datos temporal para las pruebas.

Todos los módulos de prueba se ejecutan en el mismo proceso con
``unittest discover``. La URL de la base se define una sola vez, antes de
importar ``app.database``, y la limpieza se hace al finalizar el proceso.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

# Clave de pruebas distinta de la inicial: con H-09, la clave "1234" obliga
# a cambiarla y bloquearía el resto de la API en las sesiones de prueba.
CLAVE_PRUEBAS = "prueba-segura-2026"

if not os.environ.get("DATABASE_URL"):
    _TEMP_DIR = tempfile.mkdtemp(prefix="inventario_pos_test_")
    _DB_PATH = Path(_TEMP_DIR) / "inventario_pos_test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
    os.environ.setdefault("APP_TIMEZONE", "America/Bogota")
    os.environ.setdefault("ADMIN_PASSWORD", CLAVE_PRUEBAS)

    def _limpiar_entorno() -> None:
        try:
            from app.database import engine

            engine.dispose()
        except Exception:
            pass
        shutil.rmtree(_TEMP_DIR, ignore_errors=True)

    atexit.register(_limpiar_entorno)
