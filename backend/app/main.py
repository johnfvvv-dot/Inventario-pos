"""Punto de entrada principal de la aplicación FastAPI."""

import os
import socket
import sys
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.database import (
    Base,
    SessionLocal,
    engine,
    _data_dir,
    huella_database,
    tipo_database,
)
from app.models import (
    Division,
    Mesa,
    MigracionSistema,
    ParticipanteBolirana,
    Pedido,
    Producto,
    TurnoCaja,
    Usuario,
    etiqueta_desde_numero_historico,
)
from app.routes.boliranas import router as boliranas_router
from app.routes.caja import router as caja_router
from app.routes.categorias import router as categorias_router
from app.routes.configuracion import router as configuracion_router
from app.routes.cuentas import router as cuentas_router
from app.routes.inventario import router as inventario_router
from app.routes.mesas import router as mesas_router
from app.routes.pedidos import router as pedidos_router
from app.routes.usuarios import router as usuarios_router
from app.schemas import CLAVE_INICIAL
from app.seguridad import hash_password
from app.sesiones_servicio import (
    extraer_bearer,
    identidad_de_usuario,
    resolver_sesion,
)
from app.tiempo import ahora_local, utc_a_local

VERSION = "1.7.0"

CLAVE_MIGRACION_FECHAS = "fechas_locales_v1"

app = FastAPI(
    title="Sistema Inventario y Punto de Venta",
    description="Aplicación multiplataforma para gestión de inventario, mesas y ventas",
    version=VERSION,
)

def _cors_origins() -> list[str]:
    """Orígenes permitidos, configurables en el despliegue público.

    Sin ``CORS_ORIGINS`` solo se habilita el entorno local. El comodín ``*``
    se ignora a propósito: un despliegue nuevo no debe quedar abierto por
    accidente. En producción se define una lista separada por comas con la URL
    del frontend, por ejemplo:
    ``CORS_ORIGINS=https://inventario-pos.pages.dev``.
    """
    origenes = [
        origen.strip().rstrip("/")
        for origen in os.getenv("CORS_ORIGINS", "").split(",")
        if origen.strip() and origen.strip() != "*"
    ]
    if origenes:
        return origenes
    return [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost",
        "capacitor://localhost",
    ]


# Cloudflare Pages crea una URL inmutable por despliegue
# (``<hash>.inventario-pos-bfw.pages.dev``). El dominio de producción se
# configura en ``CORS_ORIGINS``; este patrón habilita únicamente los previews
# del proyecto y evita abrir CORS a otros sitios.
REGEX_PREVIEW_PAGES = (
    r"^https://[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    r"\.inventario-pos-bfw\.pages\.dev$"
)


def _cors_origin_regex() -> Optional[str]:
    """Acepta el entorno local y los previews de Cloudflare Pages.

    Cubre el frontend local, la IP LAN que usa la APK y los previews servidos
    desde la misma red. Los previews del proyecto se aceptan también cuando
    ``CORS_ORIGINS`` está definido, porque su URL cambia en cada despliegue.
    """
    origenes = [
        origen
        for origen in os.getenv("CORS_ORIGINS", "").split(",")
        if origen.strip() and origen.strip() != "*"
    ]
    if origenes:
        return REGEX_PREVIEW_PAGES
    return (
        r"^https?://(?:localhost|127\.0\.0\.1|\[::1\]|"
        r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
        r"192\.168\.\d{1,3}\.\d{1,3}|"
        r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})"
        r"(?::\d+)?$"
        r"|" + REGEX_PREVIEW_PAGES
    )


RUTAS_API_PUBLICAS = {"/api/usuarios/login"}

# Un usuario con la clave inicial solo puede cambiar su clave o cerrar sesión.
MENSAJE_CAMBIO_CLAVE_OBLIGATORIO = (
    "Debes cambiar la clave inicial antes de continuar."
)


def _puede_cambiar_clave_obligatoria(
    request: Request, usuario_id: int
) -> bool:
    """Rutas permitidas mientras la cuenta conserva la clave inicial."""
    ruta = request.url.path.rstrip("/") or "/"
    if request.method == "POST" and ruta == "/api/usuarios/logout":
        return True
    partes = ruta.strip("/").split("/")
    return (
        request.method == "PUT"
        and len(partes) == 4
        and partes[0] == "api"
        and partes[1] == "usuarios"
        and partes[3] == "clave"
        and partes[2] == str(usuario_id)
    )


@app.middleware("http")
async def autenticar_api(request: Request, call_next):
    """Exige una sesión válida para toda la API salvo el login.

    La identidad se resuelve contra la base y queda en ``request.state`` para
    que las rutas autoricen con ella, sin confiar en ids del cliente. El
    middleware se registra antes que CORS para que CORS quede por fuera y
    agregue sus cabeceras también a las respuestas 401/403.
    """
    ruta = request.url.path.rstrip("/") or "/"
    if (
        request.method == "OPTIONS"
        or not request.url.path.startswith("/api/")
        or ruta in RUTAS_API_PUBLICAS
    ):
        return await call_next(request)

    token = extraer_bearer(request.headers.get("Authorization"))
    if not token:
        return JSONResponse(
            status_code=401,
            content={"detail": "Sesión requerida. Inicia sesión de nuevo."},
        )

    db = SessionLocal()
    try:
        sesion, usuario = resolver_sesion(db, token)
        if not sesion or not usuario:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "La sesión expiró. Inicia sesión de nuevo."
                },
            )
        if not usuario.activo:
            return JSONResponse(
                status_code=403,
                content={"detail": "El usuario está desactivado."},
            )

        identidad = identidad_de_usuario(usuario)
        if identidad.debe_cambiar_clave and not (
            _puede_cambiar_clave_obligatoria(request, identidad.id)
        ):
            return JSONResponse(
                status_code=403,
                content={"detail": MENSAJE_CAMBIO_CLAVE_OBLIGATORIO},
            )

        request.state.identidad = identidad
        request.state.sesion_id = sesion.id
        request.state.sesion_token_hash = sesion.token_hash
    finally:
        db.close()

    return await call_next(request)


# CORS: permite que el frontend React (localhost:3000, IP de la red o el
# dominio público de Cloudflare Pages) consuma la API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_origin_regex=_cors_origin_regex(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    allow_private_network=True,
)


@app.middleware("http")
async def permitir_red_privada(request: Request, call_next):
    """Permite que el frontend público (HTTPS) consulte el backend local.

    Chrome exige la cabecera ``Access-Control-Allow-Private-Network`` en las
    peticiones desde un origen público hacia ``localhost`` o una IP LAN. Sin
    ella, la detección automática del servidor local fallaría solo en Chrome.
    """
    respuesta = await call_next(request)
    respuesta.headers["Access-Control-Allow-Private-Network"] = "true"
    return respuesta

# Routers
app.include_router(usuarios_router, prefix="/api/usuarios", tags=["usuarios"])
app.include_router(mesas_router, prefix="/api/mesas", tags=["mesas"])
app.include_router(inventario_router, prefix="/api/inventario", tags=["inventario"])
app.include_router(pedidos_router, prefix="/api/pedidos", tags=["pedidos"])
app.include_router(cuentas_router, prefix="/api/cuentas", tags=["cuentas"])
app.include_router(caja_router, prefix="/api/caja", tags=["caja"])
app.include_router(categorias_router, prefix="/api/categorias", tags=["categorias"])
app.include_router(
    configuracion_router, prefix="/api/configuracion", tags=["configuracion"]
)
app.include_router(
    boliranas_router, prefix="/api/boliranas", tags=["boliranas"]
)


# ------------------------------------------------------------------
# Rutas portables (funcionan en desarrollo y en el .exe compilado)
# ------------------------------------------------------------------

def _build_dir() -> Path:
    """Carpeta con el build de producción del frontend."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base = Path(__file__).resolve().parents[2]
    return base / "frontend" / "build"


def _ip_local() -> str:
    """IP local de la PC (para que el móvil/la APK la descubran)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _en_render() -> bool:
    """True cuando el backend corre en Render (no en el PC del negocio)."""
    return bool(
        os.getenv("RENDER")
        or os.getenv("RENDER_SERVICE_ID")
        or os.getenv("RENDER_EXTERNAL_HOSTNAME")
    )


def _modo_ejecucion() -> str:
    if getattr(sys, "frozen", False):
        return "ejecutable"
    if _en_render():
        return "nube"
    return "desarrollo"


def _migrar_columnas_faltantes() -> None:
    """Añade columnas nuevas a tablas existentes (migración ligera para SQLite).

    create_all() solo crea tablas nuevas, no columnas nuevas en tablas que ya
    existen. Aquí se detectan y agregan las que falten.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    tablas_existentes = set(inspector.get_table_names())

    for tabla in Base.metadata.sorted_tables:
        if tabla.name not in tablas_existentes:
            continue
        columnas_existentes = {c["name"] for c in inspector.get_columns(tabla.name)}
        for columna in tabla.columns:
            if columna.name in columnas_existentes:
                continue
            tipo = columna.type.compile(engine.dialect)
            default = ""
            if columna.default is not None and getattr(columna.default, "is_scalar", False):
                default = f" DEFAULT {columna.default.arg!r}"
            elif not columna.nullable and columna.default is None:
                default = " DEFAULT ''"
            sql = (
                f'ALTER TABLE {tabla.name} ADD COLUMN "{columna.name}" {tipo}{default}'
            )
            with engine.begin() as conexion:
                conexion.execute(text(sql))
            print(f"[migracion] columna {tabla.name}.{columna.name} agregada")


def _migrar_divisiones_mesa_nullable() -> None:
    """Permite que una división pagada sobreviva al borrado de su mesa.

    PostgreSQL solo necesita quitar el NOT NULL. SQLite no implementa
    ``ALTER COLUMN``, así que se reconstruye la tabla conservando columnas,
    datos, claves foráneas e índices. La migración es idempotente.
    """
    import re

    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "divisiones" not in inspector.get_table_names():
        return

    columnas = {c["name"]: c for c in inspector.get_columns("divisiones")}
    columna_mesa = columnas.get("mesa_id")
    if not columna_mesa or columna_mesa.get("nullable"):
        return

    if tipo_database() == "postgresql":
        with engine.begin() as conexion:
            conexion.execute(
                text(
                    "ALTER TABLE divisiones "
                    "ALTER COLUMN mesa_id DROP NOT NULL"
                )
            )
        print("[migracion] divisiones.mesa_id ahora admite NULL")
        return

    with engine.connect() as conexion:
        fila = conexion.execute(
            text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'table' AND name = 'divisiones'"
            )
        ).first()
        indices = [
            fila_indice[0]
            for fila_indice in conexion.execute(
                text(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type = 'index' AND tbl_name = 'divisiones' "
                    "AND sql IS NOT NULL"
                )
            ).all()
        ]
    if not fila or not fila[0]:
        return

    original = fila[0]
    nueva = re.sub(
        r'^(\s*CREATE\s+TABLE\s+)(?:"?divisiones"?)(\s*\()',
        r'\1"divisiones_nueva"\2',
        original,
        count=1,
        flags=re.IGNORECASE,
    )
    nueva, cambios = re.subn(
        r'("?mesa_id"?\s+INTEGER)\s+NOT NULL',
        r"\1",
        nueva,
        count=1,
        flags=re.IGNORECASE,
    )
    if nueva == original or cambios != 1:
        raise RuntimeError(
            "No se pudo reconstruir divisiones: esquema inesperado"
        )

    nombres = ", ".join(f'"{nombre}"' for nombre in columnas)
    # AUTOCOMMIT permite alternar foreign_keys y controlar la transacción de
    # reconstrucción desde SQLite.
    with engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as conexion:
        conexion.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            conexion.exec_driver_sql("BEGIN")
            conexion.exec_driver_sql(
                'DROP TABLE IF EXISTS "divisiones_nueva"'
            )
            conexion.exec_driver_sql(nueva)
            conexion.exec_driver_sql(
                f'INSERT INTO "divisiones_nueva" ({nombres}) '
                f'SELECT {nombres} FROM "divisiones"'
            )
            conexion.exec_driver_sql('DROP TABLE "divisiones"')
            conexion.exec_driver_sql(
                'ALTER TABLE "divisiones_nueva" RENAME TO "divisiones"'
            )
            for sql_indice in indices:
                conexion.exec_driver_sql(sql_indice)
            conexion.exec_driver_sql("COMMIT")
        except Exception:
            conexion.exec_driver_sql("ROLLBACK")
            raise
        finally:
            conexion.exec_driver_sql("PRAGMA foreign_keys=ON")
    print("[migracion] divisiones.mesa_id ahora admite NULL (SQLite)")


def _migrar_indices_cuentas() -> None:
    """Crea los índices de las columnas nuevas de cuentas divididas.

    ``_migrar_columnas_faltantes`` agrega las columnas, pero no sus índices.
    Se usa ``IF NOT EXISTS`` para que la migración sea repetible en SQLite y
    PostgreSQL.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    tablas = set(inspector.get_table_names())
    indices = [
        ("pedidos", "ix_pedidos_participante_id", "participante_id"),
        ("pedidos", "ix_pedidos_es_pago_division", "es_pago_division"),
        ("pedidos", "ix_pedidos_usuario_cierre_id", "usuario_cierre_id"),
        ("participante_items", "ix_participante_items_pedido_id", "pedido_id"),
        ("participante_items", "ix_participante_items_pedido_item_id", "pedido_item_id"),
        ("participantes", "ix_participantes_pedido_pago_id", "pedido_pago_id"),
        ("pedidos", "ix_pedidos_bolirana_partida_id", "bolirana_partida_id"),
        ("partidas_bolirana", "ix_partidas_bolirana_bolirana_id", "bolirana_id"),
        ("participantes_bolirana", "ix_participantes_bolirana_partida_id", "partida_id"),
        ("participantes_bolirana", "ix_participantes_bolirana_mesa_id", "mesa_id"),
        (
            "participantes_bolirana",
            "ix_participantes_bolirana_origen_mesa_id",
            "origen_mesa_id",
        ),
        ("participantes_bolirana", "ix_participantes_bolirana_pedido_cobro_id", "pedido_cobro_id"),
    ]
    for tabla, nombre, columna in indices:
        if tabla not in tablas:
            continue
        columnas = {c["name"] for c in inspector.get_columns(tabla)}
        if columna not in columnas:
            continue
        with engine.begin() as conexion:
            conexion.execute(
                text(
                    f'CREATE INDEX IF NOT EXISTS {nombre} '
                    f'ON {tabla} ("{columna}")'
                )
            )


def _migrar_indices_pedidos() -> None:
    """Crea los índices compuestos usados por Historial y Reportes.

    ``create_all`` los crea en bases nuevas, pero no agrega índices a tablas
    que ya existen. ``IF NOT EXISTS`` mantiene la migración repetible.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "pedidos" not in inspector.get_table_names():
        return

    columnas = {c["name"] for c in inspector.get_columns("pedidos")}
    indices = [
        ("ix_pedidos_fecha_estado", ("fecha", "estado")),
        ("ix_pedidos_mesa_fecha", ("mesa_id", "fecha")),
    ]
    for nombre, columnas_indice in indices:
        if not set(columnas_indice).issubset(columnas):
            continue
        lista = ", ".join(f'"{columna}"' for columna in columnas_indice)
        with engine.begin() as conexion:
            conexion.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {nombre} "
                    f"ON pedidos ({lista})"
                )
            )


def _migrar_alias_usuarios() -> None:
    """En bases antiguas el identificador era 'email'; ahora es 'alias'."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "usuarios" not in inspector.get_table_names():
        return
    columnas = {c["name"] for c in inspector.get_columns("usuarios")}
    if "alias" not in columnas:
        return

    with engine.begin() as conexion:
        # Detecta si la base es "legacy" (aún tiene la columna email con datos)
        legacy = 0
        if "email" in columnas:
            legacy = (
                conexion.execute(
                    text(
                        "SELECT COUNT(*) FROM usuarios "
                        "WHERE email IS NOT NULL AND email != ''"
                    )
                ).scalar()
                or 0
            )

        if "email" in columnas:
            conexion.execute(
                text(
                    "UPDATE usuarios SET alias = email "
                    "WHERE (alias IS NULL OR alias = '') AND email IS NOT NULL"
                )
            )
        conexion.execute(
            text("UPDATE usuarios SET alias = 'Admin' WHERE alias IS NULL OR alias = ''")
        )
        # El rol antiguo era 'mesero', ahora es 'bartender'
        conexion.execute(
            text("UPDATE usuarios SET rol = 'bartender' WHERE rol = 'mesero'")
        )

        if legacy:
            # El admin migrado usa la clave inicial
            conexion.execute(
                text(
                    "UPDATE usuarios SET password_hash = :hash "
                    "WHERE rol = 'admin' AND (alias = 'Admin' OR alias LIKE '%@%')"
                ),
                {"hash": hash_password(CLAVE_INICIAL)},
            )
            # Solo se conserva el admin (el primero)
            conexion.execute(
                text(
                    "UPDATE usuarios SET alias = 'Admin' "
                    "WHERE alias LIKE '%@%' AND rol = 'admin' "
                    "AND NOT EXISTS (SELECT 1 FROM usuarios u2 WHERE u2.alias = 'Admin')"
                )
            )
            # Los bartenders de prueba quedan desactivados
            conexion.execute(
                text(
                    "UPDATE usuarios SET activo = 0 "
                    "WHERE alias LIKE '%@%' AND rol = 'bartender'"
                )
            )

        # Pedidos Antiguos: guardar el numero de mesa historico
        try:
            conexion.execute(
                text(
                    "UPDATE pedidos SET mesa_numero_historico = "
                    "(SELECT numero FROM mesas WHERE mesas.id = pedidos.mesa_id) "
                    "WHERE mesa_id IS NOT NULL AND mesa_numero_historico IS NULL"
                )
            )
        except Exception:
            pass

        # Mesas antiguas: completar tipo/grupo/posicion
        try:
            conexion.execute(
                text("UPDATE mesas SET tipo = 'mesa' WHERE tipo IS NULL OR tipo = ''")
            )
            conexion.execute(
                text("UPDATE mesas SET posicion = 1 WHERE posicion IS NULL")
            )
        except Exception:
            pass

        # Usuarios antiguos sin fecha de creacion
        try:
            if engine.dialect.name == "sqlite":
                conexion.execute(
                    text(
                        "UPDATE usuarios SET creado_en = datetime('now', 'localtime') "
                        "WHERE creado_en IS NULL"
                    )
                )
            else:
                conexion.execute(
                    text(
                        "UPDATE usuarios SET creado_en = :ahora "
                        "WHERE creado_en IS NULL"
                    ),
                    {"ahora": ahora_local()},
                )
        except Exception:
            pass

        # La columna 'email' ya no se usa: se elimina (SQLite 3.35+)
        if "email" in columnas:
            try:
                conexion.execute(text("DROP INDEX IF EXISTS ix_usuarios_email"))
                conexion.execute(text("ALTER TABLE usuarios DROP COLUMN email"))
            except Exception as exc:  # pragma: no cover
                print(f"[migracion] no se pudo eliminar usuarios.email: {exc}")


def _migrar_fechas_a_hora_local() -> None:
    """Convierte a hora local las fechas que versiones anteriores guardaron en UTC.

    Se ejecuta una sola vez por base de datos. El marcador en
    ``migraciones_sistema`` evita desplazar de nuevo fechas ya convertidas.
    """
    db = SessionLocal()
    try:
        aplicada = (
            db.query(MigracionSistema)
            .filter(MigracionSistema.clave == CLAVE_MIGRACION_FECHAS)
            .first()
        )
        if aplicada:
            return

        cambios = 0

        for usuario in db.query(Usuario).all():
            if usuario.creado_en is not None:
                usuario.creado_en = utc_a_local(usuario.creado_en)
                cambios += 1

        for pedido in db.query(Pedido).all():
            if pedido.fecha is not None:
                pedido.fecha = utc_a_local(pedido.fecha)
                cambios += 1
            if pedido.fecha_cierre is not None:
                pedido.fecha_cierre = utc_a_local(pedido.fecha_cierre)
                cambios += 1

        for division in db.query(Division).all():
            if division.fecha is not None:
                division.fecha = utc_a_local(division.fecha)
                cambios += 1

        for turno in db.query(TurnoCaja).all():
            if turno.fecha_apertura is not None:
                turno.fecha_apertura = utc_a_local(turno.fecha_apertura)
                cambios += 1
            if turno.fecha_cierre is not None:
                turno.fecha_cierre = utc_a_local(turno.fecha_cierre)
                cambios += 1

        db.add(MigracionSistema(clave=CLAVE_MIGRACION_FECHAS))
        db.commit()
        print(f"[migracion] {cambios} fechas convertidas de UTC a hora local")
    finally:
        db.close()


def _migrar_etiquetas_historial() -> None:
    """Completa el origen histórico (número y etiqueta) de registros anteriores.

    - Pedidos y divisiones toman los datos actuales de su mesa/plaza.
    - Participantes de Bolirana conservan la etiqueta de su cuenta y de su
      origen, para que una partida finalizada siga siendo legible aunque la
      mesa se elimine después.
    - Si la mesa ya fue eliminada, se reconstruye la etiqueta desde el número
      histórico ("Mesa N" o "Barra N").
    """
    db = SessionLocal()
    try:
        mesas = {m.id: m for m in db.query(Mesa).all()}
        cambiados = 0

        for pedido in db.query(Pedido).all():
            numero_antes = pedido.mesa_numero_historico
            etiqueta_antes = pedido.mesa_etiqueta_historica
            if pedido.mesa_id and pedido.mesa_id in mesas:
                mesa = mesas[pedido.mesa_id]
                pedido.mesa_numero_historico = mesa.numero
                pedido.mesa_etiqueta_historica = mesa.etiqueta_historial()
            elif (
                pedido.mesa_numero_historico is not None
                and not pedido.mesa_etiqueta_historica
            ):
                pedido.mesa_etiqueta_historica = etiqueta_desde_numero_historico(
                    pedido.mesa_numero_historico
                )
            if (
                pedido.mesa_numero_historico != numero_antes
                or pedido.mesa_etiqueta_historica != etiqueta_antes
            ):
                cambiados += 1

        for division in db.query(Division).all():
            numero_antes = division.mesa_numero_historico
            etiqueta_antes = division.mesa_etiqueta_historica
            if division.mesa_id and division.mesa_id in mesas:
                mesa = mesas[division.mesa_id]
                division.mesa_numero_historico = mesa.numero
                division.mesa_etiqueta_historica = mesa.etiqueta_historial()
            elif (
                division.mesa_numero_historico is not None
                and not division.mesa_etiqueta_historica
            ):
                division.mesa_etiqueta_historica = etiqueta_desde_numero_historico(
                    division.mesa_numero_historico
                )
            if (
                division.mesa_numero_historico != numero_antes
                or division.mesa_etiqueta_historica != etiqueta_antes
            ):
                cambiados += 1

        for participante in db.query(ParticipanteBolirana).all():
            antes = (
                participante.mesa_numero_historico,
                participante.mesa_etiqueta_historica,
                participante.origen_mesa_numero_historico,
                participante.origen_etiqueta_historica,
            )
            if participante.mesa_id and participante.mesa_id in mesas:
                mesa = mesas[participante.mesa_id]
                participante.mesa_numero_historico = mesa.numero
                participante.mesa_etiqueta_historica = mesa.etiqueta_historial()
            elif (
                participante.mesa_numero_historico is not None
                and not participante.mesa_etiqueta_historica
            ):
                participante.mesa_etiqueta_historica = (
                    etiqueta_desde_numero_historico(
                        participante.mesa_numero_historico
                    )
                )

            if (
                participante.origen_mesa_id
                and participante.origen_mesa_id in mesas
            ):
                origen = mesas[participante.origen_mesa_id]
                participante.origen_mesa_numero_historico = origen.numero
                if participante.origen_tipo == "individual":
                    participante.origen_etiqueta_historica = (
                        f"Individual — {origen.nombre or 'Cliente'}"
                    )
                else:
                    participante.origen_etiqueta_historica = (
                        origen.etiqueta_historial()
                    )
            elif (
                participante.origen_mesa_numero_historico is not None
                and not participante.origen_etiqueta_historica
            ):
                participante.origen_etiqueta_historica = (
                    etiqueta_desde_numero_historico(
                        participante.origen_mesa_numero_historico
                    )
                )

            despues = (
                participante.mesa_numero_historico,
                participante.mesa_etiqueta_historica,
                participante.origen_mesa_numero_historico,
                participante.origen_etiqueta_historica,
            )
            if despues != antes:
                cambiados += 1

        if cambiados:
            db.commit()
            print(f"[migracion] {cambiados} orígenes históricos actualizados")
    finally:
        db.close()


def crear_datos_iniciales() -> None:
    """Crea tablas y siembra usuarios, productos y mesas de ejemplo."""
    Base.metadata.create_all(bind=engine)
    _migrar_columnas_faltantes()
    _migrar_divisiones_mesa_nullable()
    _migrar_indices_cuentas()
    _migrar_indices_pedidos()
    # Antes de completar fechas nulas: así las que se rellenen ya quedan locales.
    _migrar_fechas_a_hora_local()
    _migrar_alias_usuarios()
    _migrar_etiquetas_historial()

    db = SessionLocal()
    try:
        if db.query(Usuario).count() == 0:
            # Unico usuario inicial: alias "Admin" con la clave inicial.
            # ADMIN_PASSWORD permite sembrar una clave fuerte en instalaciones
            # nuevas; si no, se exige cambiarla en el primer ingreso.
            clave_admin = os.getenv("ADMIN_PASSWORD") or CLAVE_INICIAL
            db.add(
                Usuario(
                    alias="Admin",
                    nombre="Administrador",
                    rol="admin",
                    password_hash=hash_password(clave_admin),
                    activo=1,
                    debe_cambiar_clave=1 if clave_admin == CLAVE_INICIAL else 0,
                )
            )

        if db.query(Producto).count() == 0:
            db.add_all(
                [
                    Producto(nombre="Hamburguesa", descripcion="Con papas", precio=9.00, stock=50),
                    Producto(nombre="Papas fritas", descripcion="Porcion grande", precio=3.00, stock=50),
                    Producto(nombre="Refresco", descripcion="Botella 500 ml", precio=2.00, stock=100),
                    Producto(nombre="Cafe", descripcion="Taza caliente", precio=1.50, stock=100),
                ]
            )

        if db.query(Mesa).count() == 0:
            db.add_all([Mesa(numero=n, capacidad=4, estado="disponible") for n in range(1, 7)])

        db.commit()
    finally:
        db.close()


@app.on_event("startup")
def on_startup() -> None:
    crear_datos_iniciales()


@app.get("/")
def read_root():
    build = _build_dir()
    if (build / "index.html").exists():
        return FileResponse(build / "index.html")
    return {"message": "Sistema Inventario y Punto de Venta API", "docs": "/docs"}


@app.get("/health")
def health_check():
    """Sonda usada por el frontend para elegir backend local o Render."""
    return {
        "status": "healthy",
        "version": VERSION,
        "database": tipo_database(),
        "modo": _modo_ejecucion(),
    }


@app.get("/api/config")
def config():
    """Información de la instalación (la usan el móvil y la APK)."""
    build = _build_dir()
    puerto = int(os.getenv("PUERTO", os.getenv("PORT", "8000")))
    ip = "" if _en_render() else _ip_local()
    return {
        "version": VERSION,
        "ip": ip,
        "puerto": puerto,
        "modo": _modo_ejecucion(),
        "frontend_incorporado": (build / "index.html").exists(),
        "datos": str(_data_dir()),
        "base_datos": tipo_database(),
        "base_datos_id": huella_database(),
        "api_local": f"http://{ip}:{puerto}/api" if ip else "",
        "api_nube": os.getenv(
            "CLOUD_API_URL", "https://inventario-pos-api-pqju.onrender.com/api"
        ),
    }


# ------------------------------------------------------------------
# Frontend compilado (SPA). Se registra al final para no tapar la API.
# ------------------------------------------------------------------

BUILD = _build_dir()


@app.api_route(
    "/api/{ruta:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def api_no_encontrada(ruta: str):
    """Responde 404 claro para una ruta de API inexistente.

    Sin esta ruta, un POST a una dirección no registrada cae en el fallback
    del frontend (que solo acepta GET) y el cliente recibe un confuso
    "Method Not Allowed" en lugar de un 404 con el detalle.
    """
    raise HTTPException(
        status_code=404,
        detail=f"Ruta de API no encontrada: /api/{ruta}",
    )


@app.get("/{ruta:path}", include_in_schema=False)
def spa(ruta: str):
    """Sirve el build de React con fallback a index.html (enrutado SPA)."""
    if ruta.startswith("api/") or ruta in ("docs", "redoc", "openapi.json"):
        raise HTTPException(status_code=404, detail="Recurso no encontrado")

    if not (BUILD / "index.html").exists():
        raise HTTPException(
            status_code=404,
            detail="Frontend no compilado. Ejecuta 'npm run build' en frontend/ o usa npm start.",
        )

    candidato = (BUILD / ruta).resolve()
    try:
        dentro = str(candidato).startswith(str(BUILD.resolve()))
    except Exception:
        dentro = False
    if dentro and candidato.is_file():
        return FileResponse(candidato)

    return FileResponse(BUILD / "index.html")
