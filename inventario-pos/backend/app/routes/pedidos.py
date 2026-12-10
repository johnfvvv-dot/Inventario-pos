"""Endpoints para gestión de pedidos y ventas por mesa."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.auditoria_servicio import registrar_auditoria
from app.cuentas_servicio import (
    alias_existente_en_cuenta,
    bloquear_cuenta,
    crear_participante,
    liberar_mesa_si_corresponde,
    mesas_de_cuenta,
    obtener_o_crear_division_pendiente,
    recalcular_division,
    recalcular_participante,
    validar_permiso_cantidades,
)
from app.database import get_db
from app.models import (
    Division,
    Mesa,
    Participante,
    ParticipanteItem,
    Pedido,
    PedidoItem,
    Producto,
)
from app.permisos import exigir_usuario_activo, id_solicitante
from app.schemas import (
    FORMAS_PAGO,
    PedidoCreate,
    PedidoItemAjuste,
    PedidoItemOut,
    PedidoOut,
    PedidoParaLlevarCreate,
)
from app.tiempo import ahora_local
from app.turnos import exigir_turno_abierto

router = APIRouter(tags=["pedidos"])


def _pedido_to_out(pedido: Pedido) -> PedidoOut:
    """Convertir un Pedido ORM al esquema de respuesta."""
    items = [
        PedidoItemOut(
            id=item.id,
            producto_id=item.producto_id,
            producto_nombre=item.producto.nombre if item.producto else "Desconocido",
            cantidad=item.cantidad,
            precio_unitario=item.precio_unitario,
            subtotal=item.subtotal,
        )
        for item in pedido.items
    ]
    return PedidoOut(
        id=pedido.id,
        mesa=pedido.mesa,
        mesa_numero_historico=(
            pedido.mesa_numero_historico
            if pedido.mesa is None
            else (pedido.mesa.numero if pedido.mesa else None)
        ),
        usuario=pedido.usuario,
        items=items,
        fecha=pedido.fecha,
        fecha_cierre=pedido.fecha_cierre,
        total=pedido.total,
        estado=pedido.estado,
        participante_id=pedido.participante_id,
        alias=(
            pedido.participante.alias
            if pedido.participante
            else pedido.alias_cliente
        ),
        concepto=pedido.concepto,
        concepto_detalle=pedido.concepto_detalle,
        bolirana_numero=pedido.bolirana_numero,
        bolirana_equipo=pedido.bolirana_equipo,
        bolirana_fraccion_num=pedido.bolirana_fraccion_num,
        bolirana_fraccion_den=pedido.bolirana_fraccion_den,
        bolirana_bebidas=pedido.bolirana_bebidas,
        bolirana_partida_id=pedido.bolirana_partida_id,
        es_pago_division=bool(pedido.es_pago_division),
        usuario_cierre_id=pedido.usuario_cierre_id,
    )


def _cargar_pedido(db: Session, pedido_id: int) -> Pedido:
    return (
        db.query(Pedido)
        .options(
            joinedload(Pedido.mesa),
            joinedload(Pedido.usuario),
            joinedload(Pedido.participante),
            joinedload(Pedido.items).joinedload(PedidoItem.producto),
        )
        .filter(Pedido.id == pedido_id)
        .first()
    )


def _cargar_pedidos_mesa(db: Session, mesa_id: int) -> List[Pedido]:
    return (
        db.query(Pedido)
        .options(
            joinedload(Pedido.mesa),
            joinedload(Pedido.usuario),
            joinedload(Pedido.participante),
            joinedload(Pedido.items).joinedload(PedidoItem.producto),
        )
        .filter(Pedido.mesa_id == mesa_id)
        .order_by(Pedido.id.desc())
        .all()
    )


def _misma_cuenta(division: Division, mesa: Mesa) -> bool:
    """True si la división pertenece a la misma mesa o a la misma barra."""
    if division.mesa_id == mesa.id:
        return True
    if (
        (mesa.tipo or "mesa") == "barra"
        and mesa.grupo
        and division.mesa
        and (division.mesa.tipo or "mesa") == "barra"
        and division.mesa.grupo == mesa.grupo
    ):
        return True
    return False


@router.post("/", response_model=PedidoOut, status_code=201)
def crear_pedido(
    datos: PedidoCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crear un pedido y asignarlo a la cuenta general o a un alias.

    Un pedido completo tiene un solo destino. Si se envía
    ``participante_id``, el pedido nace como ``dividido`` y sus líneas se
    copian al alias; la cuenta general no se modifica. Sin ese campo el
    pedido queda ``abierto`` en la cuenta general.
    """
    exigir_turno_abierto(db)

    mesa = db.query(Mesa).filter(Mesa.id == datos.mesa_id).first()
    if not mesa:
        raise HTTPException(status_code=404, detail="Mesa no encontrada")
    if (mesa.tipo or "mesa") == "individual" and mesa.estado == "cerrada":
        raise HTTPException(
            status_code=409,
            detail="La cuenta del cliente individual ya fue cobrada y cerrada.",
        )

    usuario = exigir_usuario_activo(db, solicitante_id)

    if not datos.items:
        raise HTTPException(status_code=400, detail="El pedido no tiene productos")

    participante = None
    division = None
    mesa_destino = mesa
    estado_pedido = "abierto"
    nuevo_alias = (datos.nuevo_alias or "").strip()

    if datos.participante_id is not None:
        # Primera lectura para saber qué cuenta (mesa o barra) hay que bloquear.
        participante = (
            db.query(Participante)
            .options(joinedload(Participante.division).joinedload(Division.mesa))
            .filter(Participante.id == datos.participante_id)
            .first()
        )
        if not participante:
            raise HTTPException(status_code=404, detail="Cliente no encontrado")
        division = participante.division
        if not division:
            raise HTTPException(
                status_code=409, detail="El cliente no pertenece a una división activa."
            )

        mesa_destino = division.mesa or db.query(Mesa).filter(
            Mesa.id == division.mesa_id
        ).first()
        if not mesa_destino:
            raise HTTPException(status_code=404, detail="Mesa de la división no encontrada")

        bloquear_cuenta(db, mesa_destino)

        # Releer bajo el lock para que un pago simultáneo no pase inadvertido.
        participante = (
            db.query(Participante)
            .filter(Participante.id == datos.participante_id)
            .with_for_update()
            .first()
        )
        division = (
            db.query(Division)
            .filter(Division.id == division.id)
            .with_for_update()
            .first()
        )
        if not participante or not division:
            raise HTTPException(status_code=404, detail="Cliente no encontrado")

        if participante.pagado:
            raise HTTPException(
                status_code=409,
                detail="El cliente ya pagó su cuenta; elige otro destino.",
            )
        if division.estado != "pendiente":
            raise HTTPException(
                status_code=409, detail="La división ya está cerrada."
            )
        if not _misma_cuenta(division, mesa):
            raise HTTPException(
                status_code=400, detail="El cliente no pertenece a esta cuenta."
            )
        if mesa_destino.estado != "ocupada":
            raise HTTPException(
                status_code=409,
                detail="La cuenta ya no está activa; actualiza y vuelve a intentar.",
            )

        estado_pedido = "dividido"
    else:
        bloquear_cuenta(db, mesa)
        if nuevo_alias:
            existente = alias_existente_en_cuenta(
                db, mesas_de_cuenta(db, mesa), nuevo_alias
            )
            if existente:
                raise HTTPException(
                    status_code=409,
                    detail=f"Ya existe un alias activo llamado {existente.alias}.",
                )

    # Validar y bloquear todos los productos en orden de id para evitar
    # interbloqueos entre pedidos concurrentes.
    ids_productos = sorted({item.producto_id for item in datos.items})
    productos = {
        p.id: p
        for p in (
            db.query(Producto)
            .filter(Producto.id.in_(ids_productos))
            .order_by(Producto.id)
            .with_for_update()
            .all()
        )
    }
    for item in datos.items:
        if item.producto_id not in productos:
            raise HTTPException(
                status_code=404,
                detail=f"Producto con ID {item.producto_id} no encontrado",
            )

    usado: dict = {}
    for item in datos.items:
        producto = productos[item.producto_id]
        solicitado = usado.get(producto.id, 0) + item.cantidad
        if producto.stock < solicitado:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Stock insuficiente para {producto.nombre}. "
                    f"Disponible: {producto.stock}, solicitado: {solicitado}"
                ),
            )
        usado[producto.id] = solicitado

    try:
        if nuevo_alias:
            # Crear el alias dentro de la misma cuenta. La división se crea si
            # la mesa/barra todavía no tenía una cuenta dividida.
            division = obtener_o_crear_division_pendiente(
                db, mesa_destino, usuario.id
            )
            participante = crear_participante(db, division, nuevo_alias)
            mesa_division = division.mesa or db.query(Mesa).filter(
                Mesa.id == division.mesa_id
            ).first()
            if mesa_division:
                mesa_destino = mesa_division
            estado_pedido = "dividido"

        if not mesa_destino.fecha_ocupacion:
            mesa_destino.fecha_ocupacion = ahora_local()

        nuevo_pedido = Pedido(
            mesa_id=mesa_destino.id,
            usuario_id=usuario.id,
            estado=estado_pedido,
            total=0.0,
            fecha_ocupacion=mesa_destino.fecha_ocupacion,
            participante_id=participante.id if participante else None,
            alias_cliente=(
                mesa_destino.nombre
                if (mesa_destino.tipo or "mesa") == "individual"
                else None
            ),
            es_pago_division=0,
        )
        nuevo_pedido.guardar_origen(mesa_destino)
        db.add(nuevo_pedido)
        db.flush()  # obtener ID sin confirmar todavía

        total = 0.0
        items_creados = []
        for item in datos.items:
            producto = productos[item.producto_id]
            subtotal = round(producto.precio * item.cantidad, 2)
            producto.stock -= item.cantidad
            pedido_item = PedidoItem(
                pedido_id=nuevo_pedido.id,
                producto_id=producto.id,
                cantidad=item.cantidad,
                precio_unitario=producto.precio,
                subtotal=subtotal,
            )
            db.add(pedido_item)
            items_creados.append((pedido_item, producto, item.cantidad))
            total += subtotal

        db.flush()  # obtener IDs de las líneas para vincular los alias
        nuevo_pedido.total = round(total, 2)

        if participante and division:
            for pedido_item, producto, cantidad in items_creados:
                db.add(
                    ParticipanteItem(
                        participante_id=participante.id,
                        producto_id=producto.id,
                        cantidad=cantidad,
                        precio_unitario=producto.precio,
                        subtotal=round(producto.precio * cantidad, 2),
                        pedido_id=nuevo_pedido.id,
                        pedido_item_id=pedido_item.id,
                    )
                )
            db.flush()
            recalcular_participante(db, participante)
            # La división suma los subtotales ya guardados de sus alias.
            recalcular_division(db, division)

        mesa_destino.estado = "ocupada"
        registrar_auditoria(
            db,
            usuario_id=solicitante_id,
            accion="crear_pedido",
            entidad="pedido",
            entidad_id=nuevo_pedido.id,
            despues={
                "mesa_id": nuevo_pedido.mesa_id,
                "total": nuevo_pedido.total,
                "estado": nuevo_pedido.estado,
                "participante_id": (
                    participante.id if participante else None
                ),
                "items": len(items_creados),
            },
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    pedido_cargado = _cargar_pedido(db, nuevo_pedido.id)
    return _pedido_to_out(pedido_cargado)


@router.post("/para-llevar", response_model=PedidoOut, status_code=201)
def crear_pedido_para_llevar(
    datos: PedidoParaLlevarCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Cobra una venta de mostrador sin crear ni ocupar una mesa.

    El pedido se guarda directamente como cerrado, con el desglose de uno o
    dos métodos de pago. El stock se descuenta en la misma transacción.
    """
    exigir_turno_abierto(db)

    usuario = exigir_usuario_activo(db, solicitante_id)

    if not datos.items:
        raise HTTPException(status_code=400, detail="El pedido no tiene productos")

    alias_cliente = (datos.alias_cliente or "").strip() or None

    formas = [p.forma_pago for p in datos.pagos]
    if any(forma not in FORMAS_PAGO for forma in formas):
        raise HTTPException(
            status_code=400,
            detail=f"Forma de pago invalida. Use: {', '.join(FORMAS_PAGO)}",
        )
    if len(set(formas)) != len(formas):
        raise HTTPException(
            status_code=400,
            detail="Los métodos de pago deben ser distintos.",
        )

    montos = [round(float(p.monto), 2) for p in datos.pagos]
    if any(monto <= 0 for monto in montos):
        raise HTTPException(
            status_code=400,
            detail="Cada monto de pago debe ser mayor a cero.",
        )

    ids_productos = sorted({item.producto_id for item in datos.items})
    productos = {
        producto.id: producto
        for producto in (
            db.query(Producto)
            .filter(Producto.id.in_(ids_productos))
            .order_by(Producto.id)
            .with_for_update()
            .all()
        )
    }
    for item in datos.items:
        if item.producto_id not in productos:
            raise HTTPException(
                status_code=404,
                detail=f"Producto con ID {item.producto_id} no encontrado",
            )

    usado: dict = {}
    total = 0.0
    for item in datos.items:
        producto = productos[item.producto_id]
        solicitado = usado.get(producto.id, 0) + item.cantidad
        if producto.stock < solicitado:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Stock insuficiente para {producto.nombre}. "
                    f"Disponible: {producto.stock}, solicitado: {solicitado}"
                ),
            )
        usado[producto.id] = solicitado
        total += producto.precio * item.cantidad

    total = round(total, 2)
    suma_pagos = round(sum(montos), 2)
    if abs(suma_pagos - total) > 0.01:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Los pagos suman {suma_pagos:.2f} y el total del pedido "
                f"es {total:.2f}."
            ),
        )

    ahora = ahora_local()
    try:
        nuevo_pedido = Pedido(
            mesa_id=None,
            usuario_id=usuario.id,
            fecha=ahora,
            total=total,
            estado="cerrado",
            forma_pago=("mixto" if len(montos) > 1 else formas[0]),
            pago_1_forma=formas[0],
            pago_1_monto=montos[0],
            pago_2_forma=formas[1] if len(montos) > 1 else None,
            pago_2_monto=montos[1] if len(montos) > 1 else None,
            fecha_cierre=ahora,
            fecha_ocupacion=ahora,
            mesa_etiqueta_historica="Para llevar",
            alias_cliente=alias_cliente,
            es_pago_division=0,
            usuario_cierre_id=usuario.id,
        )
        db.add(nuevo_pedido)
        db.flush()

        for item in datos.items:
            producto = productos[item.producto_id]
            subtotal = round(producto.precio * item.cantidad, 2)
            producto.stock -= item.cantidad
            db.add(
                PedidoItem(
                    pedido_id=nuevo_pedido.id,
                    producto_id=producto.id,
                    cantidad=item.cantidad,
                    precio_unitario=producto.precio,
                    subtotal=subtotal,
                )
            )

        registrar_auditoria(
            db,
            usuario_id=solicitante_id,
            accion="crear_pedido_para_llevar",
            entidad="pedido",
            entidad_id=nuevo_pedido.id,
            despues={
                "total": nuevo_pedido.total,
                "forma_pago": nuevo_pedido.forma_pago,
                "alias_cliente": nuevo_pedido.alias_cliente,
                "items": len(datos.items),
            },
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    pedido_cargado = _cargar_pedido(db, nuevo_pedido.id)
    return _pedido_to_out(pedido_cargado)


@router.put("/{pedido_id}/items/{item_id}", response_model=PedidoOut)
def ajustar_item_pedido(
    pedido_id: int,
    item_id: int,
    datos: PedidoItemAjuste,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Ajusta la cantidad de una línea de un pedido abierto.

    cantidad=0 elimina la línea; devuelve el stock al inventario. Requiere el
    permiso ``editar_cantidades`` para bartenders; el Administrador siempre
    puede. El usuario se toma de la sesión, no del cliente.
    """
    exigir_turno_abierto(db)
    validar_permiso_cantidades(db, solicitante_id)

    pedido = (
        db.query(Pedido)
        .options(joinedload(Pedido.mesa))
        .filter(Pedido.id == pedido_id)
        .first()
    )
    if not pedido:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    if pedido.estado != "abierto":
        raise HTTPException(
            status_code=400, detail="Solo se pueden editar pedidos abiertos"
        )

    if pedido.mesa:
        bloquear_cuenta(db, pedido.mesa)

    pedido = (
        db.query(Pedido)
        .options(joinedload(Pedido.items).joinedload(PedidoItem.producto))
        .filter(Pedido.id == pedido_id)
        .populate_existing()
        .first()
    )
    if not pedido:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")

    item = next((i for i in pedido.items if i.id == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Línea no encontrada")

    producto = (
        db.query(Producto)
        .filter(Producto.id == item.producto_id)
        .with_for_update()
        .first()
    )
    if not producto:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    diferencia = datos.cantidad - item.cantidad
    cantidad_anterior = item.cantidad
    total_anterior = pedido.total
    if diferencia > 0 and producto.stock < diferencia:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Stock insuficiente de {producto.nombre}: "
                f"disponible {producto.stock}"
            ),
        )

    producto.stock -= diferencia
    item.cantidad = datos.cantidad
    item.subtotal = round(producto.precio * datos.cantidad, 2)

    # Si la cantidad llega a 0, se elimina la línea
    if datos.cantidad == 0:
        db.delete(item)

    # Recalcular el total
    db.flush()
    total = round(
        sum(
            i.subtotal
            for i in db.query(PedidoItem).filter(PedidoItem.pedido_id == pedido.id).all()
        ),
        2,
    )
    pedido.total = total

    # Si el pedido se queda sin líneas, se cierra
    if total == 0:
        pedido.estado = "cerrado"
        pedido.forma_pago = "efectivo"
        pedido.fecha_cierre = ahora_local()
        pedido.usuario_cierre_id = solicitante_id
        if not pedido.fecha_ocupacion:
            pedido.fecha_ocupacion = (
                pedido.mesa.fecha_ocupacion if pedido.mesa else None
            ) or pedido.fecha
        if pedido.mesa:
            pedido.guardar_origen(pedido.mesa)

    db.flush()
    if pedido.mesa_id:
        liberar_mesa_si_corresponde(db, pedido.mesa_id)

    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="ajustar_pedido_item",
        entidad="pedido",
        entidad_id=pedido.id,
        antes={
            "item_id": item_id,
            "cantidad": cantidad_anterior,
            "total": total_anterior,
        },
        despues={"item_id": item_id, "cantidad": datos.cantidad, "total": total},
    )
    db.commit()
    pedido_cargado = _cargar_pedido(db, pedido.id)
    return _pedido_to_out(pedido_cargado)


@router.get("/", response_model=List[PedidoOut])
def listar_pedidos(db: Session = Depends(get_db)):
    """Listar todos los pedidos."""
    pedidos = (
        db.query(Pedido)
        .options(
            joinedload(Pedido.mesa),
            joinedload(Pedido.usuario),
            joinedload(Pedido.participante),
            joinedload(Pedido.items).joinedload(PedidoItem.producto),
        )
        .order_by(Pedido.id.desc())
        .all()
    )
    return [_pedido_to_out(p) for p in pedidos]


@router.get("/mesa/{mesa_id}", response_model=List[PedidoOut])
def pedidos_por_mesa(mesa_id: int, db: Session = Depends(get_db)):
    """Listar pedidos de una mesa específica."""
    return [_pedido_to_out(p) for p in _cargar_pedidos_mesa(db, mesa_id)]


@router.get("/barra/{numero_barra}", response_model=List[PedidoOut])
def pedidos_por_barra(numero_barra: int, db: Session = Depends(get_db)):
    """Listar los pedidos de todas las plazas de una barra.

    La pantalla de pedidos usa este endpoint para mostrar tanto la cuenta
    general de la barra como los pedidos asignados a alias que quedaron
    guardados en otra plaza.
    """
    grupo = f"Barra {numero_barra}"
    mesas = db.query(Mesa).filter(Mesa.grupo == grupo).order_by(Mesa.posicion).all()
    if not mesas:
        raise HTTPException(status_code=404, detail="Barra no encontrada")
    ids = [m.id for m in mesas]
    pedidos = (
        db.query(Pedido)
        .options(
            joinedload(Pedido.mesa),
            joinedload(Pedido.usuario),
            joinedload(Pedido.participante),
            joinedload(Pedido.items).joinedload(PedidoItem.producto),
        )
        .filter(Pedido.mesa_id.in_(ids))
        .order_by(Pedido.id.desc())
        .all()
    )
    return [_pedido_to_out(p) for p in pedidos]


@router.put("/{pedido_id}/cerrar", response_model=PedidoOut)
def cerrar_pedido(
    pedido_id: int,
    forma_pago: str = "efectivo",
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Cerrar un pedido (cobrar) y liberar la mesa si no quedan cuentas pendientes."""
    exigir_turno_abierto(db)

    pedido = db.query(Pedido).filter(Pedido.id == pedido_id).first()
    if not pedido:
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    if pedido.estado == "cerrado":
        raise HTTPException(status_code=400, detail="El pedido ya estaba cerrado")
    if pedido.estado == "dividido" or pedido.participante_id is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Este pedido pertenece a una división; cobra la parte del "
                "cliente desde la cuenta."
            ),
        )
    if pedido.es_pago_division:
        raise HTTPException(
            status_code=400,
            detail="Este pedido es un pago de división y ya está cerrado.",
        )

    if forma_pago not in FORMAS_PAGO:
        raise HTTPException(
            status_code=400,
            detail=f"Forma de pago invalida. Use: {', '.join(FORMAS_PAGO)}",
        )

    if pedido.mesa:
        bloquear_cuenta(db, pedido.mesa)

    total_anterior = pedido.total
    pedido.estado = "cerrado"
    pedido.forma_pago = forma_pago
    pedido.fecha_cierre = ahora_local()
    pedido.usuario_cierre_id = solicitante_id
    if not pedido.fecha_ocupacion:
        pedido.fecha_ocupacion = (
            pedido.mesa.fecha_ocupacion if pedido.mesa else None
        ) or pedido.fecha
    if pedido.mesa:
        pedido.guardar_origen(pedido.mesa)

    # La mesa se libera solo si no quedan pedidos abiertos NI divisiones pendientes
    db.flush()
    if pedido.mesa_id:
        liberar_mesa_si_corresponde(db, pedido.mesa_id)

    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="cerrar_pedido",
        entidad="pedido",
        entidad_id=pedido.id,
        antes={"estado": "abierto", "total": total_anterior},
        despues={"estado": "cerrado", "forma_pago": forma_pago},
    )
    db.commit()
    pedido_cargado = _cargar_pedido(db, pedido.id)
    return _pedido_to_out(pedido_cargado)
