"""Endpoints para gestión de mesas y barras."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.boliranas_servicio import (
    exigir_barra_sin_bolirana,
    exigir_mesa_sin_bolirana,
    mapa_boliranas_activas,
)
from app.auditoria_servicio import registrar_auditoria
from app.clientes_individuales import archivar_cliente_individual
from app.database import get_db
from app.models import (
    Division,
    Mesa,
    Participante,
    ParticipanteBolirana,
    Pedido,
)
from app.permisos import id_solicitante
from app.schemas import (
    BarraCreate,
    ClienteIndividualCreate,
    EstadoUpdate,
    MesaCreate,
    MesaListadoOut,
    MesaOut,
    OcuparMesaOut,
    PosicionBarra,
)
from app.tiempo import ahora_local
from app.turnos import exigir_turno_abierto

router = APIRouter(tags=["mesas"])

ESTADOS_PERMITIDOS = ["disponible", "ocupada", "cerrada"]

MENSAJE_ELIMINACION_ORDENADA = (
    "No es posible eliminar esta mesa/barra.\n\n"
    "Las mesas y barras deben eliminarse de la numeración más alta hacia la más baja.\n\n"
    "Por favor elimine primero la última mesa/barra creada."
)


def _resumen_cuenta(db: Session, mesas: List[Mesa]):
    """Calcula el total pendiente y el detalle por mesa."""
    if not mesas:
        return {}

    ids = [m.id for m in mesas]

    pedidos = (
        db.query(Pedido.mesa_id, func.count(Pedido.id), func.coalesce(func.sum(Pedido.total), 0.0))
        .filter(Pedido.mesa_id.in_(ids), Pedido.estado == "abierto")
        .group_by(Pedido.mesa_id)
        .all()
    )
    divisiones = (
        db.query(Division.mesa_id, func.count(func.distinct(Division.id)))
        .filter(Division.mesa_id.in_(ids), Division.estado == "pendiente")
        .group_by(Division.mesa_id)
        .all()
    )
    participantes = (
        db.query(
            Division.mesa_id,
            func.count(Participante.id),
            func.coalesce(func.sum(Participante.subtotal), 0.0),
        )
        .join(Participante, Participante.division_id == Division.id)
        .filter(
            Division.mesa_id.in_(ids),
            Division.estado == "pendiente",
            Participante.pagado == 0,
        )
        .group_by(Division.mesa_id)
        .all()
    )

    resumen: dict = {}
    for mesa_id, cantidad, total in pedidos:
        resumen[mesa_id] = {
            "pedidos": cantidad,
            "divisiones": 0,
            "clientes": 0,
            "total": round(float(total or 0), 2),
        }
    for mesa_id, cantidad in divisiones:
        item = resumen.setdefault(
            mesa_id,
            {"pedidos": 0, "divisiones": 0, "clientes": 0, "total": 0.0},
        )
        item["divisiones"] = cantidad
    for mesa_id, cantidad, total in participantes:
        item = resumen.setdefault(
            mesa_id,
            {"pedidos": 0, "divisiones": 0, "clientes": 0, "total": 0.0},
        )
        item["clientes"] = cantidad
        item["total"] = round(item["total"] + float(total or 0), 2)
    return resumen


@router.post("/", response_model=MesaOut, status_code=201)
def crear_mesa(
    datos: MesaCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crear nueva mesa."""
    existente = db.query(Mesa).filter(Mesa.numero == datos.numero).first()
    if existente:
        raise HTTPException(status_code=400, detail="El número de mesa ya existe")

    nueva_mesa = Mesa(
        numero=datos.numero,
        capacidad=datos.capacidad,
        estado="disponible",
        tipo="mesa",
    )
    db.add(nueva_mesa)
    db.flush()
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="crear_mesa",
        entidad="mesa",
        entidad_id=nueva_mesa.id,
        despues={"numero": nueva_mesa.numero, "tipo": "mesa"},
    )
    db.commit()
    db.refresh(nueva_mesa)
    return nueva_mesa


@router.post("/individual", response_model=MesaOut, status_code=201)
def crear_cliente_individual(
    datos: ClienteIndividualCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crea un cliente individual: cuenta personal sin mesa ni barra física.

    Se reutiliza la tabla ``mesas`` con ``tipo="individual"`` y un número
    negativo único para no chocar con mesas ni barras. La tarjeta se elimina
    automáticamente al quedar saldada su cuenta.
    """
    exigir_turno_abierto(db)

    nombre = datos.nombre.strip()
    if not nombre:
        raise HTTPException(status_code=400, detail="El nombre es obligatorio")

    duplicado = (
        db.query(Mesa)
        .filter(
            Mesa.tipo == "individual",
            Mesa.estado != "cerrada",
            func.lower(Mesa.nombre) == nombre.lower(),
        )
        .first()
    )
    if duplicado:
        raise HTTPException(
            status_code=400,
            detail=f"Ya existe un cliente individual activo llamado '{nombre}'.",
        )

    # Números negativos: las mesas y barras usan números positivos.
    minimo = db.query(func.min(Mesa.numero)).scalar()
    numero = min(0, int(minimo or 0)) - 1

    cliente = Mesa(
        numero=numero,
        capacidad=1,
        estado="ocupada",
        tipo="individual",
        nombre=nombre,
        posicion=1,
        fecha_ocupacion=ahora_local(),
    )
    db.add(cliente)
    db.flush()
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="crear_cliente_individual",
        entidad="mesa",
        entidad_id=cliente.id,
        despues={"numero": cliente.numero, "nombre": cliente.nombre},
    )
    db.commit()
    db.refresh(cliente)
    return cliente


@router.post("/barra", response_model=List[MesaOut], status_code=201)
def crear_barra(
    datos: BarraCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crea una barra con una cuenta por cada posicion (cliente).

    Ej: Barra 2 con capacidad 3 genera 3 cuentas del grupo "Barra 2",
    cada una con su propia cuenta, igual que las mesas.
    """
    # Por defecto, una posicion (cuenta) por cada plaza de la barra
    cuentas = datos.cuentas if datos.cuentas else datos.capacidad
    cuentas = max(1, min(cuentas, 20))
    numero_base = datos.numero * 100  # evita chocar con mesas numeradas

    existentes = (
        db.query(Mesa)
        .filter(Mesa.grupo == f"Barra {datos.numero}")
        .all()
    )
    if existentes:
        raise HTTPException(
            status_code=400, detail=f"La Barra {datos.numero} ya existe"
        )

    grupo = f"Barra {datos.numero}"
    creadas = []
    for posicion in range(1, cuentas + 1):
        mesa = Mesa(
            numero=numero_base + posicion,
            capacidad=1,  # cada posicion es para un cliente
            estado="disponible",
            tipo="barra",
            grupo=grupo,
            posicion=posicion,
        )
        db.add(mesa)
        creadas.append(mesa)

    db.flush()
    for mesa in creadas:
        registrar_auditoria(
            db,
            usuario_id=solicitante_id,
            accion="crear_barra",
            entidad="mesa",
            entidad_id=mesa.id,
            despues={
                "numero": mesa.numero,
                "grupo": mesa.grupo,
                "posicion": mesa.posicion,
            },
        )
    db.commit()
    for mesa in creadas:
        db.refresh(mesa)
    return creadas


@router.get("/", response_model=List[MesaListadoOut])
def listar_mesas(db: Session = Depends(get_db)):
    """Lista mesas y barras.

    Las mesas se listan una por una. Las barras se agrupan en UNA tarjeta
    por barra (titulo "Barra N", N plazas, estado y total agregados),
    conservando internamente una posicion por cliente.
    """
    mesas = db.query(Mesa).order_by(Mesa.tipo, Mesa.grupo, Mesa.numero).all()
    resumen = _resumen_cuenta(db, mesas)
    boliranas = mapa_boliranas_activas(db)

    # --- Barras agrupadas (una tarjeta por barra) ---
    grupos: dict = {}
    for mesa in mesas:
        if (mesa.tipo or "mesa") != "barra" or not mesa.grupo:
            continue
        g = grupos.setdefault(mesa.grupo, [])
        g.append(mesa)

    resultado_barras = []
    for grupo, posiciones in grupos.items():
        posiciones.sort(key=lambda m: m.posicion or 0)
        info_pos = [
            resumen.get(
                m.id,
                {"pedidos": 0, "divisiones": 0, "clientes": 0, "total": 0.0},
            )
            for m in posiciones
        ]
        total = round(sum(i["total"] for i in info_pos), 2)
        ocupada = any(m.estado == "ocupada" for m in posiciones)
        tiene = any(i["pedidos"] or i["divisiones"] or i["clientes"] for i in info_pos)

        # posicion activa: la primera ocupada, si no la primera libre
        activa = next((m for m in posiciones if m.estado == "ocupada"), posiciones[0])
        numero_barra = posiciones[0].numero // 100
        bolirana_barra = boliranas["barra"].get(numero_barra)
        if not bolirana_barra:
            # La barra también puede participar mediante una de sus plazas.
            for plaza in posiciones:
                bolirana_barra = boliranas["mesa"].get(plaza.id)
                if bolirana_barra:
                    break

        resultado_barras.append(
            MesaListadoOut(
                id=activa.id,
                numero=numero_barra,
                capacidad=len(posiciones),
                estado="ocupada" if ocupada else "disponible",
                tipo="barra",
                grupo=grupo,
                posicion=activa.posicion or 1,
                total_cuenta=total,
                tiene_cuenta_pendiente=tiene,
                detalle_pendiente="",
                en_bolirana=bolirana_barra is not None,
                bolirana_nombre=bolirana_barra,
                posiciones=[
                    PosicionBarra(
                        id=m.id,
                        posicion=m.posicion or 1,
                        estado=m.estado,
                        total_cuenta=resumen.get(m.id, {}).get("total", 0.0),
                    )
                    for m in posiciones
                ],
            )
        )

    # --- Mesas normales ---
    resultado = []
    for mesa in mesas:
        if (mesa.tipo or "mesa") == "barra":
            continue
        # Los clientes individuales cobrados/archivados ya no se muestran.
        if (mesa.tipo or "mesa") == "individual" and mesa.estado == "cerrada":
            continue
        info = resumen.get(
            mesa.id,
            {"pedidos": 0, "divisiones": 0, "clientes": 0, "total": 0.0},
        )
        bolirana_mesa = boliranas["mesa"].get(mesa.id)
        resultado.append(
            MesaListadoOut(
                id=mesa.id,
                numero=mesa.numero,
                capacidad=mesa.capacidad,
                estado=mesa.estado,
                tipo=mesa.tipo or "mesa",
                grupo=mesa.grupo,
                posicion=mesa.posicion or 1,
                nombre=mesa.nombre,
                total_cuenta=info["total"],
                tiene_cuenta_pendiente=bool(
                    info["pedidos"] or info["divisiones"] or info["clientes"]
                ),
                detalle_pendiente="",
                en_bolirana=bolirana_mesa is not None,
                bolirana_nombre=bolirana_mesa,
            )
        )
    return resultado + resultado_barras


@router.post("/{mesa_id}/ocupar", response_model=OcuparMesaOut)
def ocupar_mesa(mesa_id: int, db: Session = Depends(get_db)):
    """Asigna un cliente a una mesa o a un puesto libre de una barra."""
    exigir_turno_abierto(db)

    mesa = db.query(Mesa).filter(Mesa.id == mesa_id).first()
    if not mesa:
        raise HTTPException(status_code=404, detail="Mesa no encontrada")

    if (mesa.tipo or "mesa") == "barra" and mesa.grupo:
        # primera posicion libre de la barra
        posiciones = (
            db.query(Mesa)
            .filter(Mesa.grupo == mesa.grupo)
            .order_by(Mesa.posicion)
            .all()
        )
        libre = next((m for m in posiciones if m.estado != "ocupada"), None)
        if not libre:
            raise HTTPException(
                status_code=400, detail="No hay puestos libres en esta barra"
            )
        libre.estado = "ocupada"
        libre.fecha_ocupacion = ahora_local()
        db.commit()
        db.refresh(libre)
        return OcuparMesaOut(
            mesa_id=libre.id,
            mesa_numero=libre.numero // 100,
            tipo="barra",
            mensaje=f"Cliente asignado en {libre.grupo}",
            nueva=True,
        )

    mesa.estado = "ocupada"
    if not mesa.fecha_ocupacion:
        mesa.fecha_ocupacion = ahora_local()
    db.commit()
    db.refresh(mesa)
    return OcuparMesaOut(
        mesa_id=mesa.id,
        mesa_numero=mesa.numero,
        tipo="mesa",
        mensaje=f"Mesa {mesa.numero} ocupada",
    )


@router.put("/{mesa_id}/estado", response_model=MesaOut)
def actualizar_estado_mesa(
    mesa_id: int, datos: EstadoUpdate, db: Session = Depends(get_db)
):
    """Actualizar el estado de una mesa."""
    mesa = db.query(Mesa).filter(Mesa.id == mesa_id).first()
    if not mesa:
        raise HTTPException(status_code=404, detail="Mesa no encontrada")

    if datos.nuevo_estado not in ESTADOS_PERMITIDOS:
        raise HTTPException(
            status_code=400,
            detail=f"Estado inválido. Use: {', '.join(ESTADOS_PERMITIDOS)}",
        )

    # Ocupar una mesa es una operación de atención: exige turno abierto.
    if datos.nuevo_estado == "ocupada":
        exigir_turno_abierto(db)

    # No se puede marcar como disponible una mesa con cuentas pendientes
    if datos.nuevo_estado == "disponible":
        exigir_mesa_sin_bolirana(db, mesa)
        db.flush()
        pedidos_abiertos = (
            db.query(func.count(Pedido.id))
            .filter(Pedido.mesa_id == mesa.id, Pedido.estado == "abierto")
            .scalar()
            or 0
        )
        divisiones_pendientes = (
            db.query(func.count(Division.id))
            .filter(Division.mesa_id == mesa.id, Division.estado == "pendiente")
            .scalar()
            or 0
        )
        if pedidos_abiertos:
            raise HTTPException(
                status_code=400, detail="La mesa aún tiene un pedido abierto."
            )
        if divisiones_pendientes:
            raise HTTPException(
                status_code=400,
                detail="La mesa aún tiene una división de cuenta pendiente.",
            )

    mesa.estado = datos.nuevo_estado
    if datos.nuevo_estado == "disponible":
        mesa.fecha_ocupacion = None
    elif datos.nuevo_estado == "ocupada" and not mesa.fecha_ocupacion:
        mesa.fecha_ocupacion = ahora_local()
    db.commit()
    db.refresh(mesa)
    return mesa


@router.post("/{mesa_id}/liberar", response_model=MesaOut)
def liberar_mesa(mesa_id: int, db: Session = Depends(get_db)):
    """Libera una mesa o una barra completa si no tiene cuentas pendientes."""
    mesa = db.query(Mesa).filter(Mesa.id == mesa_id).first()
    if not mesa:
        raise HTTPException(status_code=404, detail="Mesa no encontrada")

    es_barra = (mesa.tipo or "mesa") == "barra" and bool(mesa.grupo)
    exigir_mesa_sin_bolirana(db, mesa)
    mesas = (
        db.query(Mesa).filter(Mesa.grupo == mesa.grupo).all()
        if es_barra
        else [mesa]
    )
    ids = [m.id for m in mesas]

    db.flush()
    pedidos_abiertos = (
        db.query(func.count(Pedido.id))
        .filter(Pedido.mesa_id.in_(ids), Pedido.estado == "abierto")
        .scalar()
        or 0
    )
    divisiones_pendientes = (
        db.query(func.count(Division.id))
        .filter(Division.mesa_id.in_(ids), Division.estado == "pendiente")
        .scalar()
        or 0
    )

    if pedidos_abiertos:
        raise HTTPException(
            status_code=400,
            detail=(
                "La barra aún tiene un pedido abierto."
                if es_barra
                else "La mesa aún tiene un pedido abierto."
            ),
        )
    if divisiones_pendientes:
        raise HTTPException(
            status_code=400,
            detail=(
                "La barra aún tiene una división de cuenta pendiente."
                if es_barra
                else "La mesa aún tiene una división de cuenta pendiente."
            ),
        )

    for m in mesas:
        m.estado = "disponible"
        m.fecha_ocupacion = None
    db.commit()
    db.refresh(mesa)
    return mesa


@router.delete("/{mesa_id}")
def eliminar_mesa(
    mesa_id: int,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Elimina una mesa completa o una barra completa.

    La tarjeta de una barra representa el grupo entero: al eliminarla se
    borran todas sus plazas, igual que una mesa se elimina sin importar su
    capacidad. Solo se conserva el historial de pedidos cerrados.
    """
    mesa = db.query(Mesa).filter(Mesa.id == mesa_id).first()
    if not mesa:
        raise HTTPException(status_code=404, detail="Mesa no encontrada")

    es_barra = (mesa.tipo or "mesa") == "barra" and bool(mesa.grupo)

    # Regla operativa: solo se elimina la mesa o barra con la numeración más
    # alta. Así se evitan huecos y eliminaciones accidentales de posiciones
    # intermedias. Los clientes individuales se archivan y no aplican.
    tipo = mesa.tipo or "mesa"
    if tipo in ("mesa", "barra"):
        ultimo_numero = (
            db.query(func.max(Mesa.numero))
            .filter(func.coalesce(Mesa.tipo, "mesa") == tipo)
            .scalar()
        )
        numero_actual = mesa.numero // 100 if tipo == "barra" else mesa.numero
        ultimo = int(ultimo_numero or 0)
        if tipo == "barra":
            ultimo //= 100
        if numero_actual < ultimo:
            raise HTTPException(
                status_code=400, detail=MENSAJE_ELIMINACION_ORDENADA
            )

    exigir_mesa_sin_bolirana(db, mesa)
    mesas = (
        db.query(Mesa).filter(Mesa.grupo == mesa.grupo).all()
        if es_barra
        else [mesa]
    )
    ids = [m.id for m in mesas]

    db.flush()
    pedidos_abiertos = (
        db.query(func.count(Pedido.id))
        .filter(Pedido.mesa_id.in_(ids), Pedido.estado == "abierto")
        .scalar()
        or 0
    )
    divisiones_pendientes = (
        db.query(func.count(Division.id))
        .filter(Division.mesa_id.in_(ids), Division.estado == "pendiente")
        .scalar()
        or 0
    )
    if pedidos_abiertos or divisiones_pendientes:
        detalle = (
            "la barra tiene cuentas pendientes"
            if es_barra
            else "la mesa tiene una cuenta pendiente"
        )
        raise HTTPException(
            status_code=400,
            detail=f"No se puede eliminar: {detalle}.",
        )

    # Un cliente individual saldado se archiva en lugar de borrarse: sus
    # pedidos y divisiones históricas conservan la referencia para que
    # Historial, Corte y Reportes sigan mostrando "Individual" y el nombre.
    if (mesa.tipo or "mesa") == "individual":
        nombre = mesa.nombre
        archivar_cliente_individual(db, mesa)
        registrar_auditoria(
            db,
            usuario_id=solicitante_id,
            accion="archivar_cliente_individual",
            entidad="mesa",
            entidad_id=mesa.id,
            antes={"numero": mesa.numero, "nombre": nombre},
        )
        db.commit()
        return {
            "message": f"Cliente individual '{nombre}' eliminado",
            "mesa": mesa.numero,
        }

    # Historial: cada pedido y división conserva el numero y la etiqueta del
    # puesto antes de perder la referencia. Así los tickets de divisiones y el
    # historial de Bolirana siguen mostrando "Mesa N" o "Barra N".
    numeros = {m.id: m.numero for m in mesas}
    etiquetas = {m.id: m.etiqueta_historial() for m in mesas}
    pedidos = db.query(Pedido).filter(Pedido.mesa_id.in_(ids)).all()
    for pedido in pedidos:
        pedido.mesa_numero_historico = numeros.get(pedido.mesa_id)
        pedido.mesa_etiqueta_historica = etiquetas.get(pedido.mesa_id)
        pedido.mesa_id = None

    divisiones = db.query(Division).filter(Division.mesa_id.in_(ids)).all()
    for division in divisiones:
        if division.mesa_id in numeros:
            division.mesa_numero_historico = numeros[division.mesa_id]
            division.mesa_etiqueta_historica = etiquetas[division.mesa_id]
            division.mesa_id = None

    participantes_bolirana = (
        db.query(ParticipanteBolirana)
        .filter(
            or_(
                ParticipanteBolirana.mesa_id.in_(ids),
                ParticipanteBolirana.origen_mesa_id.in_(ids),
            )
        )
        .all()
    )
    for participante in participantes_bolirana:
        if participante.mesa_id in numeros:
            participante.mesa_numero_historico = numeros[participante.mesa_id]
            participante.mesa_etiqueta_historica = etiquetas[participante.mesa_id]
            participante.mesa_id = None
        if participante.origen_mesa_id in numeros:
            participante.origen_mesa_numero_historico = numeros[
                participante.origen_mesa_id
            ]
            participante.origen_etiqueta_historica = etiquetas[
                participante.origen_mesa_id
            ]
            participante.origen_mesa_id = None

    # Las referencias deben quedar en NULL antes del DELETE para que las
    # claves foráneas de SQLite/PostgreSQL no rechacen el borrado.
    db.flush()

    if es_barra:
        numero_barra = mesas[0].numero // 100
        grupo = mesa.grupo
        registrar_auditoria(
            db,
            usuario_id=solicitante_id,
            accion="eliminar_barra",
            entidad="barra",
            entidad_id=numero_barra,
            antes={"grupo": grupo, "plazas": len(mesas)},
        )
        db.query(Mesa).filter(Mesa.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
        return {"message": f"Barra '{grupo}' eliminada", "mesa": numero_barra}

    numero = mesa.numero
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="eliminar_mesa",
        entidad="mesa",
        entidad_id=mesa.id,
        antes={"numero": numero, "tipo": mesa.tipo or "mesa"},
    )
    db.delete(mesa)
    db.commit()
    return {"message": f"Mesa {numero} eliminada", "mesa": numero}
