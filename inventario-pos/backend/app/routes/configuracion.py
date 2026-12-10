"""Personalización visual del negocio: nombre y logotipo.

El nombre oficial del sistema sigue siendo "Inventario POS". Esta
configuración solo cambia lo que se muestra en la cabecera y en los tickets.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auditoria_servicio import registrar_auditoria
from app.database import get_db
from app.models import ConfiguracionNegocio
from app.permisos import exigir_admin, id_solicitante
from app.schemas import (
    ConfiguracionModulosIn,
    ConfiguracionNegocioIn,
    ConfiguracionNegocioOut,
)
from app.tiempo import ahora_local

router = APIRouter(tags=["configuracion"])

NOMBRE_POR_DEFECTO = "Inventario POS"
PREFIJOS_LOGO = (
    "data:image/png;base64,",
    "data:image/jpeg;base64,",
    "data:image/webp;base64,",
)


def _configuracion(db: Session) -> ConfiguracionNegocio | None:
    return db.query(ConfiguracionNegocio).filter(ConfiguracionNegocio.id == 1).first()


def _salida(config: ConfiguracionNegocio | None) -> ConfiguracionNegocioOut:
    if not config:
        return ConfiguracionNegocioOut(
            nombre_negocio=NOMBRE_POR_DEFECTO,
            logo=None,
            modulo_bolirana=False,
        )
    return ConfiguracionNegocioOut(
        nombre_negocio=config.nombre_negocio or NOMBRE_POR_DEFECTO,
        logo=config.logo or None,
        modulo_bolirana=bool(config.modulo_bolirana),
        actualizado_en=config.actualizado_en,
    )


@router.get("/", response_model=ConfiguracionNegocioOut)
def obtener_configuracion(db: Session = Depends(get_db)):
    """Devuelve el nombre y el logo configurados (valores por defecto si no hay)."""
    return _salida(_configuracion(db))


@router.put("/", response_model=ConfiguracionNegocioOut)
def actualizar_configuracion(
    datos: ConfiguracionNegocioIn,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Guarda el nombre del negocio y un logotipo cuadrado opcional."""
    exigir_admin(db, solicitante_id)
    nombre = (datos.nombre_negocio or "").strip()
    if not nombre:
        raise HTTPException(status_code=400, detail="El nombre del negocio es obligatorio")

    logo = (datos.logo or "").strip() or None
    if logo and not logo.startswith(PREFIJOS_LOGO):
        raise HTTPException(
            status_code=400,
            detail="El logotipo debe ser una imagen PNG, JPEG o WebP",
        )

    config = _configuracion(db)
    anterior = _salida(config).model_dump()
    if not config:
        config = ConfiguracionNegocio(id=1, nombre_negocio=nombre, logo=logo)
        db.add(config)
    else:
        config.nombre_negocio = nombre
        config.logo = logo
        config.actualizado_en = ahora_local()

    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="actualizar_configuracion",
        entidad="configuracion",
        entidad_id=1,
        antes={
            "nombre_negocio": anterior.get("nombre_negocio"),
            "tiene_logo": bool(anterior.get("logo")),
        },
        despues={"nombre_negocio": nombre, "tiene_logo": bool(logo)},
    )
    db.commit()
    db.refresh(config)
    return _salida(config)


@router.put("/modulos", response_model=ConfiguracionNegocioOut)
def actualizar_modulos(
    datos: ConfiguracionModulosIn,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Activa o desactiva módulos adicionales (solo Administrador).

    La identidad se toma de la sesión: el ``usuario_id`` del cuerpo queda
    ignorado para autorizar. El cambio es global.
    """
    exigir_admin(db, solicitante_id)

    config = _configuracion(db)
    anterior = _salida(config).model_dump()
    if not config:
        config = ConfiguracionNegocio(
            id=1,
            nombre_negocio=NOMBRE_POR_DEFECTO,
            logo=None,
            modulo_bolirana=1 if datos.modulo_bolirana else 0,
        )
        db.add(config)
    else:
        config.modulo_bolirana = 1 if datos.modulo_bolirana else 0
        config.actualizado_en = ahora_local()

    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="actualizar_modulos",
        entidad="configuracion",
        entidad_id=1,
        antes={"modulo_bolirana": bool(anterior.get("modulo_bolirana"))},
        despues={"modulo_bolirana": bool(datos.modulo_bolirana)},
    )
    db.commit()
    db.refresh(config)
    return _salida(config)
