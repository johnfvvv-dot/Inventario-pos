"""Registro de acciones sensibles (H-07).

La auditoría se guarda en la misma transacción que la acción cuando es
posible. Nunca se almacenan claves ni hashes: solo identificadores y valores
de negocio acotados.
"""

import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import Auditoria
from app.tiempo import ahora_local

MAX_DETALLE = 4000


def _json(valor: Any) -> Optional[str]:
    if valor is None:
        return None
    texto = json.dumps(valor, ensure_ascii=False, default=str, sort_keys=True)
    return texto[:MAX_DETALLE]


def registrar_auditoria(
    db: Session,
    *,
    usuario_id: Optional[int],
    accion: str,
    entidad: str,
    entidad_id: Optional[int] = None,
    antes: Optional[Any] = None,
    despues: Optional[Any] = None,
    ip: Optional[str] = None,
) -> Auditoria:
    """Añade una fila de auditoría; el llamador decide cuándo hacer commit."""
    registro = Auditoria(
        usuario_id=usuario_id,
        accion=accion,
        entidad=entidad,
        entidad_id=entidad_id,
        datos_anteriores=_json(antes),
        datos_nuevos=_json(despues),
        fecha=ahora_local(),
        ip=(ip or "")[:64] or None,
    )
    db.add(registro)
    return registro
