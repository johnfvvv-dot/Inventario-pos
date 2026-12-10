"""Utilidades de autenticación para las pruebas.

El backend exige una sesión válida (``Authorization: Bearer``) en toda la
API salvo el login. Las pruebas inician sesión con los usuarios sembrados y
reutilizan el token; los usuarios creados durante las pruebas usan la clave
inicial ``1234``.
"""

from fastapi.testclient import TestClient

from tests._entorno import CLAVE_PRUEBAS


def iniciar_sesion(
    client: TestClient, usuario: str = "Admin", clave: str = CLAVE_PRUEBAS
) -> dict:
    """Devuelve la cabecera Authorization del usuario indicado."""
    respuesta = client.post(
        "/api/usuarios/login",
        json={"usuario": usuario, "password": clave},
    )
    assert respuesta.status_code == 200, respuesta.text
    token = respuesta.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def autenticar(client: TestClient, usuario: str = "Admin") -> dict:
    """Inicia sesión y deja la cabecera como predeterminada del cliente."""
    headers = iniciar_sesion(client, usuario)
    client.headers.update(headers)
    return headers


def cabecera_usuario(client: TestClient, usuario_id: int) -> dict:
    """Inicia sesión como el usuario con ese id (alias) y devuelve su cabecera."""
    from app.database import SessionLocal
    from app.models import Usuario

    db = SessionLocal()
    try:
        usuario = db.query(Usuario).filter(Usuario.id == usuario_id).first()
        assert usuario is not None, f"Usuario {usuario_id} no encontrado"
        alias = usuario.alias
    finally:
        db.close()
    return iniciar_sesion(client, alias)
