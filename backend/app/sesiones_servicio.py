"""Sesiones de servidor y bloqueo de intentos de login.

El frontend recibe un token aleatorio al iniciar sesión y lo envía como
``Authorization: Bearer <token>``. En la base solo se guarda el hash SHA-256
del token, de modo que una copia de la base no permite reutilizar sesiones.

La sesión se valida en cada petición a ``/api/*``. El rol y los permisos se
leen del usuario actual en la base, no de cabeceras ni de ids enviados por el
cliente (H-01/H-10).
"""

import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app.models import Sesion, Usuario
from app.tiempo import ahora_local

DURACION_HORAS = max(1, int(os.getenv("SESION_HORAS", "12")))
MAX_INTENTOS_LOGIN = 5
BLOQUEO_MINUTOS = 15


@dataclass(frozen=True)
class Identidad:
    """Datos mínimos del usuario autenticado para autorizar la petición."""

    id: int
    alias: str
    nombre: Optional[str]
    rol: str
    activo: bool
    ingreso_stock: bool
    editar_cantidades: bool
    mostrar_ganancias: bool
    debe_cambiar_clave: bool

    @property
    def es_admin(self) -> bool:
        return self.rol == "admin"


def hash_token(token: str) -> str:
    """Hash estable del token; es lo único que se persiste."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _identidad(usuario: Usuario) -> Identidad:
    return Identidad(
        id=usuario.id,
        alias=usuario.alias,
        nombre=usuario.nombre,
        rol=usuario.rol,
        activo=bool(usuario.activo),
        ingreso_stock=bool(usuario.ingreso_stock),
        editar_cantidades=bool(usuario.editar_cantidades),
        mostrar_ganancias=bool(usuario.mostrar_ganancias),
        debe_cambiar_clave=bool(usuario.debe_cambiar_clave),
    )


def crear_sesion(
    db: Session,
    usuario: Usuario,
    ip: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Tuple[str, Sesion]:
    """Crea una sesión nueva y devuelve el token en claro (una sola vez)."""
    ahora = ahora_local()
    # Limpieza oportunista de sesiones vencidas.
    db.query(Sesion).filter(Sesion.expira_en <= ahora).delete(
        synchronize_session=False
    )

    token = secrets.token_urlsafe(32)
    sesion = Sesion(
        usuario_id=usuario.id,
        token_hash=hash_token(token),
        creado_en=ahora,
        expira_en=ahora + timedelta(hours=DURACION_HORAS),
        ultimo_uso=ahora,
        ip=(ip or "")[:64] or None,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(sesion)
    return token, sesion


def resolver_sesion(
    db: Session, token: Optional[str]
) -> Tuple[Optional[Sesion], Optional[Usuario]]:
    """Busca la sesión por token y valida expiración y estado del usuario."""
    if not token:
        return None, None

    sesion = (
        db.query(Sesion)
        .filter(Sesion.token_hash == hash_token(token))
        .first()
    )
    if not sesion:
        return None, None

    ahora = ahora_local()
    if sesion.expira_en <= ahora:
        return None, None

    usuario = db.query(Usuario).filter(Usuario.id == sesion.usuario_id).first()
    if not usuario or not usuario.activo:
        return sesion, usuario

    # Actualiza la marca de uso sin escribir en cada petición.
    if (
        sesion.ultimo_uso is None
        or (ahora - sesion.ultimo_uso).total_seconds() >= 60
    ):
        sesion.ultimo_uso = ahora
        db.commit()

    return sesion, usuario


def identidad_de_usuario(usuario: Usuario) -> Identidad:
    """Expone los datos de autorización sin arrastrar el ORM a la petición."""
    return _identidad(usuario)


def cerrar_sesion(db: Session, token_hash: str) -> bool:
    """Invalida una sesión concreta."""
    eliminadas = (
        db.query(Sesion)
        .filter(Sesion.token_hash == token_hash)
        .delete(synchronize_session=False)
    )
    return bool(eliminadas)


def cerrar_sesiones_usuario(
    db: Session,
    usuario_id: int,
    excepto_hash: Optional[str] = None,
) -> int:
    """Invalida todas las sesiones de un usuario (al cambiar clave o rol)."""
    consulta = db.query(Sesion).filter(Sesion.usuario_id == usuario_id)
    if excepto_hash:
        consulta = consulta.filter(Sesion.token_hash != excepto_hash)
    return consulta.delete(synchronize_session=False)


def extraer_bearer(authorization: Optional[str]) -> Optional[str]:
    """Devuelve el token de ``Authorization: Bearer ...`` o ``None``."""
    if not authorization:
        return None
    partes = authorization.strip().split(None, 1)
    if len(partes) != 2 or partes[0].lower() != "bearer":
        return None
    token = partes[1].strip()
    return token or None


def segundos_para_desbloqueo(usuario: Usuario, ahora: Optional[datetime] = None) -> int:
    """Segundos restantes de bloqueo (0 si ya puede intentar)."""
    if not usuario.bloqueado_hasta:
        return 0
    ahora = ahora or ahora_local()
    if usuario.bloqueado_hasta <= ahora:
        return 0
    return max(1, int((usuario.bloqueado_hasta - ahora).total_seconds()))
