"""Endpoints de categorías de productos."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auditoria_servicio import registrar_auditoria
from app.database import get_db
from app.models import Categoria, Producto
from app.permisos import exigir_admin, id_solicitante
from app.schemas import CategoriaCreate, CategoriaOut

router = APIRouter(tags=["categorias"])

MENSAJE_CATEGORIA_DUPLICADA = "La categoría ya existe"


def _nombre_ocupado(
    db: Session, nombre: str, excluir_id: Optional[int] = None
) -> bool:
    """True si otra categoría ya usa el mismo nombre sin distinguir mayúsculas."""
    consulta = db.query(Categoria).filter(
        func.lower(Categoria.nombre) == nombre.lower()
    )
    if excluir_id is not None:
        consulta = consulta.filter(Categoria.id != excluir_id)
    return consulta.first() is not None


@router.get("/", response_model=List[CategoriaOut])
def listar_categorias(db: Session = Depends(get_db)):
    """Lista las categorías con la cantidad de productos de cada una."""
    categorias = db.query(Categoria).order_by(Categoria.nombre).all()
    conteo = dict(
        db.query(Producto.categoria_id, func.count(Producto.id))
        .group_by(Producto.categoria_id)
        .all()
    )
    return [
        CategoriaOut(
            id=c.id,
            nombre=c.nombre,
            activa=bool(c.activa),
            total_productos=conteo.get(c.id, 0),
        )
        for c in categorias
    ]


@router.post("/", response_model=CategoriaOut, status_code=201)
def crear_categoria(
    datos: CategoriaCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crea una nueva categoría (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    nombre = datos.nombre.strip()
    if _nombre_ocupado(db, nombre):
        raise HTTPException(status_code=409, detail=MENSAJE_CATEGORIA_DUPLICADA)

    categoria = Categoria(nombre=nombre, activa=1)
    db.add(categoria)
    db.flush()
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="crear_categoria",
        entidad="categoria",
        entidad_id=categoria.id,
        despues={"nombre": categoria.nombre},
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail=MENSAJE_CATEGORIA_DUPLICADA
        ) from None
    db.refresh(categoria)
    return CategoriaOut(id=categoria.id, nombre=categoria.nombre, activa=True, total_productos=0)


@router.put("/{categoria_id}", response_model=CategoriaOut)
def actualizar_categoria(
    categoria_id: int,
    datos: CategoriaCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Renombra una categoría (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    categoria = db.query(Categoria).filter(Categoria.id == categoria_id).first()
    if not categoria:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")

    nombre = datos.nombre.strip()
    if _nombre_ocupado(db, nombre, excluir_id=categoria_id):
        raise HTTPException(status_code=409, detail=MENSAJE_CATEGORIA_DUPLICADA)

    nombre_anterior = categoria.nombre
    categoria.nombre = nombre
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="actualizar_categoria",
        entidad="categoria",
        entidad_id=categoria.id,
        antes={"nombre": nombre_anterior},
        despues={"nombre": nombre},
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail=MENSAJE_CATEGORIA_DUPLICADA
        ) from None
    db.refresh(categoria)

    total = (
        db.query(func.count(Producto.id))
        .filter(Producto.categoria_id == categoria.id)
        .scalar()
        or 0
    )
    return CategoriaOut(
        id=categoria.id,
        nombre=categoria.nombre,
        activa=bool(categoria.activa),
        total_productos=total,
    )


@router.delete("/{categoria_id}")
def eliminar_categoria(
    categoria_id: int,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Elimina una categoría (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    categoria = db.query(Categoria).filter(Categoria.id == categoria_id).first()
    if not categoria:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")

    db.query(Producto).filter(Producto.categoria_id == categoria.id).update(
        {"categoria_id": None}
    )
    nombre = categoria.nombre
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="eliminar_categoria",
        entidad="categoria",
        entidad_id=categoria.id,
        antes={"nombre": nombre},
    )
    db.delete(categoria)
    db.commit()
    return {"message": f"Categoría '{nombre}' eliminada"}
