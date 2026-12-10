"""Endpoints de usuarios: login por usuario, gestión de usuarios y roles."""

from datetime import timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auditoria_servicio import registrar_auditoria
from app.database import get_db
from app.models import Division, PartidaBolirana, Pedido, TurnoCaja, Usuario
from app.permisos import exigir_admin, id_solicitante
from app.schemas import (
    CLAVE_INICIAL,
    ROLES,
    CambiarClaveIn,
    SesionOut,
    UsuarioCreate,
    UsuarioLogin,
    UsuarioOut,
    UsuarioUpdate,
)
from app.seguridad import hash_password, necesita_rehash, verificar_password
from app.sesiones_servicio import (
    BLOQUEO_MINUTOS,
    MAX_INTENTOS_LOGIN,
    cerrar_sesion,
    cerrar_sesiones_usuario,
    crear_sesion,
    segundos_para_desbloqueo,
)
from app.tiempo import ahora_local

router = APIRouter(tags=["usuarios"])

# Se usa para que un alias inexistente también consuma el tiempo de PBKDF2 y
# no permita distinguir usuarios por la velocidad de respuesta.
_HASH_FICTICIO = hash_password("sesion-invalida")


def _ip(request: Optional[Request]) -> Optional[str]:
    if request is None or request.client is None:
        return None
    return request.client.host


def _a_usuario_out(usuario: Usuario) -> UsuarioOut:
    return UsuarioOut(
        id=usuario.id,
        alias=usuario.alias,
        nombre=usuario.nombre,
        rol=usuario.rol,
        activo=bool(usuario.activo),
        ingreso_stock=bool(usuario.ingreso_stock),
        editar_cantidades=bool(usuario.editar_cantidades),
        mostrar_ganancias=bool(usuario.mostrar_ganancias),
        debe_cambiar_clave=bool(usuario.debe_cambiar_clave),
        creado_en=usuario.creado_en or ahora_local(),
    )


@router.post("/login", response_model=SesionOut)
def login(
    datos: UsuarioLogin,
    request: Request,
    db: Session = Depends(get_db),
):
    """Autentica y emite un token de sesión (H-01/H-09)."""
    nombre_usuario = (datos.usuario or "").strip()
    usuario = db.query(Usuario).filter(Usuario.alias == nombre_usuario).first()
    ip = _ip(request)

    if usuario and segundos_para_desbloqueo(usuario) > 0:
        registrar_auditoria(
            db,
            usuario_id=usuario.id,
            accion="login_bloqueado",
            entidad="usuario",
            entidad_id=usuario.id,
            despues={"alias": usuario.alias},
            ip=ip,
        )
        db.commit()
        raise HTTPException(
            status_code=429,
            detail=(
                "Demasiados intentos fallidos. Espera unos minutos antes "
                "de volver a intentarlo."
            ),
            headers={"Retry-After": str(segundos_para_desbloqueo(usuario))},
        )

    hash_guardado = usuario.password_hash if usuario else _HASH_FICTICIO
    valido = verificar_password(datos.password, hash_guardado)

    if not usuario or not valido:
        if usuario:
            usuario.intentos_fallidos = (usuario.intentos_fallidos or 0) + 1
            if usuario.intentos_fallidos >= MAX_INTENTOS_LOGIN:
                usuario.bloqueado_hasta = ahora_local() + timedelta(
                    minutes=BLOQUEO_MINUTOS
                )
                usuario.intentos_fallidos = 0
            registrar_auditoria(
                db,
                usuario_id=usuario.id,
                accion="login_fallido",
                entidad="usuario",
                entidad_id=usuario.id,
                despues={
                    "alias": usuario.alias,
                    "intentos_fallidos": usuario.intentos_fallidos,
                },
                ip=ip,
            )
        else:
            registrar_auditoria(
                db,
                usuario_id=None,
                accion="login_fallido",
                entidad="usuario",
                despues={"alias": nombre_usuario},
                ip=ip,
            )
        db.commit()
        raise HTTPException(status_code=401, detail="Usuario o clave incorrectos")

    if not usuario.activo:
        registrar_auditoria(
            db,
            usuario_id=usuario.id,
            accion="login_inactivo",
            entidad="usuario",
            entidad_id=usuario.id,
            despues={"alias": usuario.alias},
            ip=ip,
        )
        db.commit()
        raise HTTPException(status_code=403, detail="El usuario está desactivado")

    usuario.intentos_fallidos = 0
    usuario.bloqueado_hasta = None
    # Si aún usa la clave inicial, la cuenta queda marcada hasta cambiarla.
    if datos.password == CLAVE_INICIAL:
        usuario.debe_cambiar_clave = 1

    # Los hashes SHA-256 antiguos se actualizan a PBKDF2 al iniciar sesión.
    if necesita_rehash(usuario.password_hash):
        usuario.password_hash = hash_password(datos.password)

    token, sesion = crear_sesion(
        db,
        usuario,
        ip=ip,
        user_agent=request.headers.get("User-Agent"),
    )
    registrar_auditoria(
        db,
        usuario_id=usuario.id,
        accion="login",
        entidad="usuario",
        entidad_id=usuario.id,
        despues={"alias": usuario.alias, "rol": usuario.rol},
        ip=ip,
    )
    db.commit()
    db.refresh(usuario)

    datos_usuario = _a_usuario_out(usuario).model_dump()
    return SesionOut(
        **datos_usuario,
        access_token=token,
        expira_en=sesion.expira_en,
    )


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    """Invalida la sesión actual."""
    token_hash = getattr(request.state, "sesion_token_hash", None)
    identidad = getattr(request.state, "identidad", None)
    if token_hash:
        cerrar_sesion(db, token_hash)
        registrar_auditoria(
            db,
            usuario_id=identidad.id if identidad else None,
            accion="logout",
            entidad="sesion",
            entidad_id=getattr(request.state, "sesion_id", None),
            ip=_ip(request),
        )
        db.commit()
    return {"message": "Sesión cerrada"}


@router.get("/", response_model=List[UsuarioOut])
def listar_usuarios(
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Listar todos los usuarios (solo Administrador)."""
    exigir_admin(db, solicitante_id)
    usuarios = db.query(Usuario).order_by(Usuario.alias).all()
    return [_a_usuario_out(u) for u in usuarios]


@router.get("/{usuario_id}", response_model=UsuarioOut)
def obtener_usuario(
    usuario_id: int,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Devuelve un usuario.

    El Bartender solo puede consultar su propia ficha, que usa para refrescar
    sus permisos; el Administrador puede consultar cualquiera.
    """
    solicitante = (
        db.query(Usuario).filter(Usuario.id == solicitante_id).first()
        if solicitante_id
        else None
    )
    if not solicitante or not solicitante.activo:
        raise HTTPException(status_code=403, detail="Sesión no válida.")

    if solicitante.rol != "admin" and solicitante.id != usuario_id:
        raise HTTPException(
            status_code=403,
            detail="Solo puedes consultar tu propio usuario.",
        )

    usuario = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return _a_usuario_out(usuario)


@router.post("/", response_model=UsuarioOut, status_code=201)
def crear_usuario(
    datos: UsuarioCreate,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Crea un usuario. Si no se envía clave, se usa la clave inicial (1234)."""
    exigir_admin(db, solicitante_id)
    alias = datos.alias.strip()

    if datos.rol not in ROLES:
        raise HTTPException(
            status_code=400, detail=f"Rol inválido. Use: {', '.join(ROLES)}"
        )

    if not alias:
        raise HTTPException(status_code=400, detail="El alias no puede estar vacío")

    existente = db.query(Usuario).filter(Usuario.alias == alias).first()
    if existente:
        raise HTTPException(status_code=400, detail="El alias ya está en uso")

    clave = datos.password or CLAVE_INICIAL
    usuario = Usuario(
        alias=alias,
        nombre=(datos.nombre or alias).strip(),
        rol=datos.rol,
        password_hash=hash_password(clave),
        activo=1,
        debe_cambiar_clave=1 if clave == CLAVE_INICIAL else 0,
    )
    db.add(usuario)
    db.flush()
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="crear_usuario",
        entidad="usuario",
        entidad_id=usuario.id,
        despues={
            "alias": usuario.alias,
            "rol": usuario.rol,
            "activo": bool(usuario.activo),
        },
    )
    db.commit()
    db.refresh(usuario)
    return _a_usuario_out(usuario)


@router.put("/{usuario_id}", response_model=UsuarioOut)
def actualizar_usuario(
    usuario_id: int,
    datos: UsuarioUpdate,
    request: Request,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Actualiza alias, nombre, rol, estado activo o permisos."""
    exigir_admin(db, solicitante_id)
    usuario = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    antes = {
        "alias": usuario.alias,
        "nombre": usuario.nombre,
        "rol": usuario.rol,
        "activo": bool(usuario.activo),
        "ingreso_stock": bool(usuario.ingreso_stock),
        "editar_cantidades": bool(usuario.editar_cantidades),
        "mostrar_ganancias": bool(usuario.mostrar_ganancias),
    }

    if datos.alias is not None:
        alias = datos.alias.strip()
        if not alias:
            raise HTTPException(
                status_code=400, detail="El alias no puede estar vacío"
            )
        repetido = (
            db.query(Usuario)
            .filter(Usuario.alias == alias, Usuario.id != usuario_id)
            .first()
        )
        if repetido:
            raise HTTPException(status_code=400, detail="El alias ya está en uso")
        usuario.alias = alias

    if datos.nombre is not None:
        usuario.nombre = datos.nombre.strip()

    # Un administrador activo no puede degradarse ni desactivarse si es el
    # único que queda: la aplicación se quedaría sin acceso al panel.
    pierde_admin = (
        usuario.rol == "admin"
        and usuario.activo
        and (
            (datos.rol is not None and datos.rol != "admin")
            or datos.activo is False
        )
    )
    if pierde_admin:
        otros_admins = (
            db.query(Usuario)
            .filter(
                Usuario.rol == "admin",
                Usuario.id != usuario_id,
                Usuario.activo == 1,
            )
            .count()
        )
        if otros_admins == 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    "No se puede quitar el último administrador activo. "
                    "Crea o activa otro administrador primero."
                ),
            )

    if datos.rol is not None:
        if datos.rol not in ROLES:
            raise HTTPException(
                status_code=400, detail=f"Rol inválido. Use: {', '.join(ROLES)}"
            )
        usuario.rol = datos.rol
    if datos.activo is not None:
        usuario.activo = 1 if datos.activo else 0
    if datos.ingreso_stock is not None:
        usuario.ingreso_stock = 1 if datos.ingreso_stock else 0
    if datos.editar_cantidades is not None:
        usuario.editar_cantidades = 1 if datos.editar_cantidades else 0
    if datos.mostrar_ganancias is not None:
        usuario.mostrar_ganancias = 1 if datos.mostrar_ganancias else 0

    # Desactivar invalida las sesiones abiertas: si luego se reactiva la
    # cuenta, los tokens anteriores no vuelven a servir.
    if datos.activo is False:
        cerrar_sesiones_usuario(db, usuario.id)

    despues = {
        "alias": usuario.alias,
        "nombre": usuario.nombre,
        "rol": usuario.rol,
        "activo": bool(usuario.activo),
        "ingreso_stock": bool(usuario.ingreso_stock),
        "editar_cantidades": bool(usuario.editar_cantidades),
        "mostrar_ganancias": bool(usuario.mostrar_ganancias),
    }
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="actualizar_usuario",
        entidad="usuario",
        entidad_id=usuario.id,
        antes=antes,
        despues=despues,
    )

    db.commit()
    db.refresh(usuario)
    return _a_usuario_out(usuario)


@router.put("/{usuario_id}/clave", response_model=UsuarioOut)
def cambiar_clave(
    usuario_id: int,
    datos: CambiarClaveIn,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Cambia una clave.

    El Administrador puede cambiar la de cualquier usuario; cada usuario
    puede cambiar la propia (necesario para salir de la clave inicial).
    """
    es_propia = usuario_id == solicitante_id
    if not es_propia:
        exigir_admin(db, solicitante_id)
    usuario = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    if es_propia and datos.password == CLAVE_INICIAL:
        raise HTTPException(
            status_code=400,
            detail="La nueva clave no puede ser la clave inicial.",
        )

    usuario.password_hash = hash_password(datos.password)
    usuario.debe_cambiar_clave = 1 if datos.password == CLAVE_INICIAL else 0
    # Un cambio de clave invalida todas las sesiones abiertas de ese usuario.
    cerrar_sesiones_usuario(db, usuario.id)
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="cambiar_clave",
        entidad="usuario",
        entidad_id=usuario.id,
        despues={
            "alias": usuario.alias,
            "debe_cambiar_clave": bool(usuario.debe_cambiar_clave),
        },
    )
    db.commit()
    db.refresh(usuario)
    return _a_usuario_out(usuario)


@router.delete("/{usuario_id}")
def eliminar_usuario(
    usuario_id: int,
    solicitante_id: Optional[int] = Depends(id_solicitante),
    db: Session = Depends(get_db),
):
    """Elimina un usuario (no se permite borrar el último administrador)."""
    exigir_admin(db, solicitante_id)
    usuario = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    if usuario.rol == "admin":
        otros_admins = (
            db.query(Usuario)
            .filter(Usuario.rol == "admin", Usuario.id != usuario_id, Usuario.activo == 1)
            .count()
        )
        if otros_admins == 0:
            raise HTTPException(
                status_code=400,
                detail="No se puede eliminar el último administrador",
            )

    # El historial guarda el usuario de cada venta, turno, división y partida.
    # Borrar la cuenta dejaría esos registros sin responsable, así que se
    # conserva desactivada.
    tiene_historial = (
        db.query(Pedido).filter(Pedido.usuario_id == usuario_id).first()
        or db.query(TurnoCaja).filter(TurnoCaja.usuario_id == usuario_id).first()
        or db.query(Division).filter(Division.usuario_id == usuario_id).first()
        or db.query(PartidaBolirana)
        .filter(PartidaBolirana.usuario_id == usuario_id)
        .first()
    )
    if tiene_historial:
        raise HTTPException(
            status_code=400,
            detail=(
                "No se puede eliminar: el usuario tiene ventas, turnos, "
                "divisiones o partidas registradas. Desactívalo para "
                "conservar el historial."
            ),
        )

    alias = usuario.alias
    cerrar_sesiones_usuario(db, usuario.id)
    registrar_auditoria(
        db,
        usuario_id=solicitante_id,
        accion="eliminar_usuario",
        entidad="usuario",
        entidad_id=usuario.id,
        antes={"alias": alias, "rol": usuario.rol},
    )
    db.delete(usuario)
    db.commit()
    return {"message": f"Usuario '{alias}' eliminado"}
