"""Endpoints para gestión de inventario de productos (con búsqueda y paginación)."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.auditoria_servicio import registrar_auditoria
from app.database import get_db
from app.models import ParticipanteItem, PedidoItem, Producto
from app.permisos import (
    exigir_admin,
    exigir_ingreso_stock,
    id_solicitante,
    puede_ver_ganancias,
)
from app.schemas import (
    ProductoCatalogoOut,
    ProductoCreate,
    ProductoFiltroOut,
    ProductoOut,
    ProductoUpdate,
    StockAjuste,
    StockUpdate,
)

router = APIRouter(tags=["inventario"])


def _producto_out(producto: Producto, mostrar_compra: bool) -> ProductoOut:
    """Convierte el producto ocultando el costo cuando no hay permiso."""
    return ProductoOut(
        id=producto.id,
        nombre=producto.nombre,
        descripcion=producto.descripcion,
        precio=producto.precio,
        stock=producto.stock,
        categoria_id=producto.categoria_id,
        precio_compra=(
            float(producto.precio_compra or 0.0) if mostrar_compra else None
        ),
    )


@router.post("/", response_model=ProductoOut, status_code=201)
def crear_producto(
    datos: ProductoCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crear nuevo producto en inventario (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    nuevo_producto = Producto(
        nombre=datos.nombre,
        descripcion=datos.descripcion,
        precio=datos.precio,
        precio_compra=datos.precio_compra,
        stock=datos.stock,
        categoria_id=datos.categoria_id,
    )
    db.add(nuevo_producto)
    db.flush()
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="crear_producto",
        entidad="producto",
        entidad_id=nuevo_producto.id,
        despues={
            "nombre": nuevo_producto.nombre,
            "precio": nuevo_producto.precio,
            "precio_compra": nuevo_producto.precio_compra,
            "stock": nuevo_producto.stock,
        },
    )
    db.commit()
    db.refresh(nuevo_producto)
    return _producto_out(nuevo_producto, True)


@router.get("/", response_model=ProductoFiltroOut)
def listar_productos(
    buscar: Optional[str] = None,
    categoria_id: Optional[int] = None,
    limite: int = 50,
    offset: int = 0,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Lista los productos con búsqueda, filtro por categoría y paginación.

    El precio de compra solo se envía al Administrador o al Bartender con
    permiso ``mostrar_ganancias``. Es información sensible de rentabilidad.
    """
    limite = max(1, min(limite, 500))
    offset = max(0, offset)

    query = db.query(Producto)

    if buscar:
        texto = f"%{buscar.strip().lower()}%"
        query = query.filter(
            or_(
                func.lower(Producto.nombre).like(texto),
                func.lower(func.coalesce(Producto.descripcion, "")).like(texto),
            )
        )

    if categoria_id:
        query = query.filter(Producto.categoria_id == categoria_id)

    total = query.count()
    # Stock de todo el inventario (sin filtros), usado por reportes.
    stock_total = int(
        db.query(func.coalesce(func.sum(Producto.stock), 0)).scalar() or 0
    )
    items = (
        query.order_by(Producto.nombre).offset(offset).limit(limite).all()
    )
    mostrar_compra = puede_ver_ganancias(db, solicitante_id)

    return ProductoFiltroOut(
        items=[_producto_out(p, mostrar_compra) for p in items],
        total=total,
        stock_total=stock_total,
        limite=limite,
        offset=offset,
        paginas=max(1, (total + limite - 1) // limite),
    )


@router.get("/catalogo", response_model=List[ProductoCatalogoOut])
def listar_catalogo(db: Session = Depends(get_db)):
    """Catálogo completo y ligero para filtros y reportes.

    No aplica el límite de 500 de la vista paginada y no expone costos ni
    descripciones. Se usa en Historial y Reportes para traducir productos.
    """
    return (
        db.query(Producto)
        .order_by(Producto.nombre, Producto.id)
        .all()
    )


@router.put("/{producto_id}/stock", response_model=ProductoOut)
def actualizar_stock(
    producto_id: int,
    datos: StockUpdate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Actualizar stock de un producto (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    producto = (
        db.query(Producto)
        .filter(Producto.id == producto_id)
        .with_for_update()
        .first()
    )
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    stock_anterior = producto.stock
    producto.stock = datos.nuevo_stock
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="actualizar_stock",
        entidad="producto",
        entidad_id=producto.id,
        antes={"stock": stock_anterior},
        despues={"stock": producto.stock},
    )
    db.commit()
    db.refresh(producto)
    return _producto_out(producto, True)


@router.post("/{producto_id}/stock/ajuste", response_model=ProductoOut)
def ajustar_stock(
    producto_id: int,
    datos: StockAjuste,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Suma o resta una cantidad al stock actual de forma atómica.

    Se usa para el ingreso de mercadería y los botones +/-. Al operar sobre
    el valor actual de la base evita sobrescribir cambios hechos por otro
    usuario entre la lectura y la escritura.

    El Bartender solo puede ingresar stock (delta positivo) y únicamente si
    el Administrador habilitó ``ingreso_stock``.
    """
    usuario = exigir_ingreso_stock(db, solicitante_id)
    if usuario.rol != "admin" and datos.delta < 0:
        raise HTTPException(
            status_code=403,
            detail="El Bartender solo puede ingresar stock, no descontarlo.",
        )

    producto = (
        db.query(Producto)
        .filter(Producto.id == producto_id)
        .with_for_update()
        .first()
    )
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    stock_anterior = producto.stock
    producto.stock = max(0, producto.stock + datos.delta)
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="ajustar_stock",
        entidad="producto",
        entidad_id=producto.id,
        antes={"stock": stock_anterior},
        despues={"stock": producto.stock, "delta": datos.delta},
    )
    db.commit()
    db.refresh(producto)
    return _producto_out(
        producto, puede_ver_ganancias(db, solicitante_id)
    )


@router.put("/{producto_id}", response_model=ProductoOut)
def actualizar_producto(
    producto_id: int,
    datos: ProductoUpdate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Editar un producto (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    producto = (
        db.query(Producto)
        .filter(Producto.id == producto_id)
        .with_for_update()
        .first()
    )
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    antes = {
        "nombre": producto.nombre,
        "precio": producto.precio,
        "precio_compra": producto.precio_compra,
        "stock": producto.stock,
        "categoria_id": producto.categoria_id,
    }
    producto.nombre = datos.nombre
    producto.descripcion = datos.descripcion
    producto.precio = datos.precio
    producto.precio_compra = datos.precio_compra
    producto.categoria_id = datos.categoria_id
    if datos.stock_delta:
        producto.stock = max(0, producto.stock + datos.stock_delta)
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="actualizar_producto",
        entidad="producto",
        entidad_id=producto.id,
        antes=antes,
        despues={
            "nombre": producto.nombre,
            "precio": producto.precio,
            "precio_compra": producto.precio_compra,
            "stock": producto.stock,
            "categoria_id": producto.categoria_id,
        },
    )
    db.commit()
    db.refresh(producto)
    return _producto_out(producto, True)


@router.delete("/{producto_id}")
def eliminar_producto(
    producto_id: int,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Eliminar producto del inventario (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    producto = db.query(Producto).filter(Producto.id == producto_id).first()
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    # Las ventas y divisiones referencian el producto. Si se borra, el
    # historial pierde el nombre; se conserva el producto y se sugiere
    # dejar el stock en cero.
    tiene_historial = (
        db.query(PedidoItem).filter(PedidoItem.producto_id == producto_id).first()
        or db.query(ParticipanteItem)
        .filter(ParticipanteItem.producto_id == producto_id)
        .first()
    )
    if tiene_historial:
        raise HTTPException(
            status_code=400,
            detail=(
                "No se puede eliminar: el producto tiene ventas registradas "
                "en el historial. Deja su stock en 0 si ya no se vende."
            ),
        )

    nombre = producto.nombre
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="eliminar_producto",
        entidad="producto",
        entidad_id=producto.id,
        antes={"nombre": nombre, "precio": producto.precio},
    )
    db.delete(producto)
    db.commit()
    return {"message": f"Producto {nombre} eliminado"}
