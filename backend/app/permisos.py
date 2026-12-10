"""Validaciones de permisos reutilizables.

La identidad se obtiene de la sesión validada por el middleware (token
``Authorization: Bearer``). Nunca se confía en ``X-Usuario-Id`` ni en ids
enviados por el cliente para autorizar operaciones (H-01/H-10).
"""

from typing import Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.models import Usuario
from app.sesiones_servicio import Identidad


def identidad_actual(request: Request) -> Identidad:
    """Identidad autenticada que dejó el middleware en la petición."""
    identidad = getattr(request.state, "identidad", None)
    if identidad is None:
        raise HTTPException(
            status_code=401,
            detail="Sesión requerida. Inicia sesión de nuevo.",
        )
    return identidad


def id_solicitante(
    identidad: Identidad = Depends(identidad_actual),
) -> int:
    """Id del usuario autenticado, derivado de la sesión."""
    return identidad.id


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


def exigir_usuario_activo(db: Session, usuario_id: Optional[int]) -> Usuario:
    """Devuelve el usuario si existe y está activo; si no, responde 403/404."""
    usuario = _buscar_usuario(db, usuario_id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if not usuario.activo:
        raise HTTPException(
            status_code=403, detail="El usuario está desactivado."
        )
    return usuario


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
