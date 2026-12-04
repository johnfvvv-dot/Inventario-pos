"""Validaciones de permisos reutilizables.

El frontend envía el usuario activo en la cabecera ``X-Usuario-Id``. El
backend es la fuente de verdad: nunca se confía únicamente en que la pantalla
oculte un botón.

Nota de seguridad: mientras no exista una sesión firmada en el servidor, un
cliente malicioso podría falsificar esa cabecera. Estas validaciones evitan
errores operativos y elevan el costo de un abuso, pero la autenticación real
debe implementarse con tokens de sesión.
"""

from typing import Optional

from fastapi import Header, HTTPException
from sqlalchemy.orm import Session

from app.models import Usuario


def id_solicitante(
    x_usuario_id: Optional[int] = Header(default=None, alias="X-Usuario-Id")
) -> Optional[int]:
    """Usuario que realiza la petición (cabecera enviada por el frontend)."""
    return x_usuario_id


def _buscar_usuario(db: Session, usuario_id: Optional[int]) -> Optional[Usuario]:
    if not usuario_id:
        return None
    return db.query(Usuario).filter(Usuario.id == usuario_id).first()


def puede_ver_ganancias(db: Session, usuario_id: Optional[int]) -> bool:
    """Administrador siempre; Bartender solo con ``mostrar_ganancias``."""
    usuario = _buscar_usuario(db, usuario_id)
    if not usuario or not usuario.activo:
        return False
    return usuario.rol == "admin" or bool(usuario.mostrar_ganancias)


def exigir_admin(db: Session, usuario_id: Optional[int]) -> Usuario:
    """Devuelve el usuario si es Administrador activo; si no, responde 403."""
    usuario = _buscar_usuario(db, usuario_id)
    if not usuario or not usuario.activo or usuario.rol != "admin":
        raise HTTPException(
            status_code=403,
            detail="Solo el Administrador puede realizar esta acción.",
        )
    return usuario


def exigir_ingreso_stock(db: Session, usuario_id: Optional[int]) -> Usuario:
    """Administrador o Bartender con el permiso de ingreso de stock."""
    usuario = _buscar_usuario(db, usuario_id)
    if not usuario or not usuario.activo:
        raise HTTPException(
            status_code=403,
            detail="No tienes permiso para ingresar stock.",
        )
    if usuario.rol == "admin" or bool(usuario.ingreso_stock):
        return usuario
    raise HTTPException(
        status_code=403,
        detail="No tienes permiso para ingresar stock.",
    )
