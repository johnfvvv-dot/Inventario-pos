"""Pruebas del Bloque 3: sesión firmada, auditoría y bloqueo de login.

Cubren:
- Toda la API exige ``Authorization: Bearer`` salvo el login.
- Logout invalida el token y el token no se guarda en claro.
- La identidad/rol se toma de la sesión, no de cabeceras ni ids del cuerpo.
- El login bloquea tras 5 intentos fallidos y muestra ``Retry-After``.
- Las acciones sensibles generan filas de auditoría.
- Desactivar un usuario o cambiar su clave invalida sus sesiones.
"""

import unittest

# La configuración de la base debe existir antes de importar app.database.
from tests import _entorno  # noqa: F401,E402

from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Auditoria, Pedido, Producto, Sesion, Usuario  # noqa: E402
from app.sesiones_servicio import hash_token  # noqa: E402
from tests._sesion import CLAVE_PRUEBAS, autenticar, iniciar_sesion  # noqa: E402

CLAVE = CLAVE_PRUEBAS


class Bloque3SesionAuditoriaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_ctx = TestClient(app)
        cls.client = cls.client_ctx.__enter__()
        autenticar(cls.client)
        # Asegura un turno abierto para las operaciones que lo exigen.
        turno = cls.client.get("/api/caja/turno-actual")
        if not (turno.status_code == 200 and turno.json()):
            respuesta = cls.client.post(
                "/api/caja/abrir-turno",
                json={"usuario_id": 1, "fondo_inicial": 0},
            )
            assert respuesta.status_code == 200, respuesta.text

    @classmethod
    def tearDownClass(cls):
        cls.client_ctx.__exit__(None, None, None)

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def crear_usuario(self, alias: str, rol: str = "bartender") -> dict:
        respuesta = self.client.post(
            "/api/usuarios/",
            json={"alias": alias, "rol": rol, "password": CLAVE},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def login(self, usuario: str, clave: str = CLAVE) -> dict:
        respuesta = self.client.post(
            "/api/usuarios/login",
            json={"usuario": usuario, "password": clave},
        )
        return respuesta

    # ------------------------------------------------------------------
    # Sesión
    # ------------------------------------------------------------------
    def test_01_api_sin_token_responde_401(self):
        token = self.client.headers.pop("Authorization")
        try:
            respuesta = self.client.get("/api/mesas/")
        finally:
            self.client.headers["Authorization"] = token
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

    def test_02_login_logout_y_hash_del_token(self):
        usuario = self.crear_usuario("Sesion Logout")
        respuesta = self.login(usuario["alias"])
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        datos = respuesta.json()
        self.assertTrue(datos["access_token"])
        self.assertEqual(datos["token_type"], "bearer")
        self.assertTrue(datos["expira_en"])

        token = datos["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(
            self.client.get("/api/mesas/", headers=headers).status_code, 200
        )

        # La base guarda solo el hash SHA-256, nunca el token en claro.
        db = SessionLocal()
        try:
            self.assertIsNotNone(
                db.query(Sesion)
                .filter(Sesion.token_hash == hash_token(token))
                .first()
            )
            self.assertIsNone(
                db.query(Sesion).filter(Sesion.token_hash == token).first()
            )
        finally:
            db.close()

        respuesta = self.client.post("/api/usuarios/logout", headers=headers)
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        respuesta = self.client.get("/api/mesas/", headers=headers)
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

        # La acción de logout queda auditada.
        db = SessionLocal()
        try:
            self.assertIsNotNone(
                db.query(Auditoria)
                .filter(
                    Auditoria.accion == "logout",
                    Auditoria.usuario_id == usuario["id"],
                )
                .first()
            )
        finally:
            db.close()

    def test_03_suplantacion_por_cabecera_o_cuerpo_es_ignorada(self):
        bartender = self.crear_usuario("Bartender Suplantacion")
        headers = iniciar_sesion(self.client, bartender["alias"])

        # Aunque envíe el id del Administrador, sigue siendo Bartender.
        respuesta = self.client.put(
            "/api/configuracion/modulos",
            headers={**headers, "X-Usuario-Id": "1"},
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        resumen = self.client.get(
            "/api/caja/resumen?dias=1",
            headers={**headers, "X-Usuario-Id": "1"},
        )
        self.assertEqual(resumen.status_code, 200, resumen.text)
        self.assertIsNone(resumen.json()["ganancia"])

        # El cuerpo con usuario_id=1 tampoco se usa para atribuir la venta.
        productos = self.client.get("/api/inventario/?limite=500").json()["items"]
        producto = next(p for p in productos if p["nombre"] == "Refresco")
        respuesta = self.client.post(
            "/api/pedidos/para-llevar",
            headers=headers,
            json={
                "usuario_id": 1,
                "items": [{"producto_id": producto["id"], "cantidad": 1}],
                "pagos": [
                    {"forma_pago": "efectivo", "monto": producto["precio"]}
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        pedido_id = respuesta.json()["id"]

        db = SessionLocal()
        try:
            pedido = db.query(Pedido).filter(Pedido.id == pedido_id).first()
            self.assertEqual(pedido.usuario_id, bartender["id"])
            self.assertEqual(pedido.usuario_cierre_id, bartender["id"])
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Bloqueo de login
    # ------------------------------------------------------------------
    def test_04_bloqueo_tras_cinco_intentos_fallidos(self):
        usuario = self.crear_usuario("Login Bloqueo")

        for intento in range(5):
            respuesta = self.login(usuario["alias"], "clave-mala")
            self.assertEqual(
                respuesta.status_code,
                401,
                f"intento {intento + 1}: {respuesta.text}",
            )

        # El sexto intento, incluso con la clave correcta, queda bloqueado.
        respuesta = self.login(usuario["alias"], CLAVE)
        self.assertEqual(respuesta.status_code, 429, respuesta.text)
        self.assertIn("Retry-After", respuesta.headers)
        self.assertGreater(int(respuesta.headers["Retry-After"]), 0)

        db = SessionLocal()
        try:
            usuario_db = db.query(Usuario).filter(Usuario.id == usuario["id"]).first()
            self.assertIsNotNone(usuario_db.bloqueado_hasta)
            self.assertEqual(usuario_db.intentos_fallidos, 0)
            fallidos = (
                db.query(Auditoria)
                .filter(
                    Auditoria.accion == "login_fallido",
                    Auditoria.usuario_id == usuario["id"],
                )
                .count()
            )
            self.assertEqual(fallidos, 5)

            # Se limpia el bloqueo para no interferir con otras pruebas.
            usuario_db.bloqueado_hasta = None
            usuario_db.intentos_fallidos = 0
            db.commit()
        finally:
            db.close()

        respuesta = self.login(usuario["alias"], CLAVE)
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    # ------------------------------------------------------------------
    # Auditoría
    # ------------------------------------------------------------------
    def test_05_auditoria_de_acciones_sensibles(self):
        respuesta = self.client.post(
            "/api/inventario/",
            json={
                "nombre": "Producto Auditoría Bloque 3",
                "precio": 10,
                "precio_compra": 5,
                "stock": 2,
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        producto = respuesta.json()

        respuesta = self.client.post(
            f"/api/inventario/{producto['id']}/stock/ajuste",
            json={"delta": 1},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        respuesta = self.client.delete(f"/api/inventario/{producto['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        db = SessionLocal()
        try:
            acciones = {
                fila.accion
                for fila in db.query(Auditoria)
                .filter(
                    Auditoria.entidad == "producto",
                    Auditoria.entidad_id == producto["id"],
                )
                .all()
            }
            self.assertEqual(
                acciones,
                {
                    "crear_producto",
                    "ajustar_stock",
                    "eliminar_producto",
                },
            )
            self.assertIsNone(db.query(Producto).filter(Producto.id == producto["id"]).first())
            registro = (
                db.query(Auditoria)
                .filter(
                    Auditoria.accion == "crear_producto",
                    Auditoria.entidad_id == producto["id"],
                )
                .first()
            )
            self.assertEqual(registro.usuario_id, 1)
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Invalidación de sesiones
    # ------------------------------------------------------------------
    def test_06_desactivar_usuario_invalida_su_sesion(self):
        usuario = self.crear_usuario("Sesion Desactivada")
        headers = iniciar_sesion(self.client, usuario["alias"])

        respuesta = self.client.put(
            f"/api/usuarios/{usuario['id']}", json={"activo": False}
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        respuesta = self.client.get("/api/mesas/", headers=headers)
        self.assertEqual(respuesta.status_code, 401, respuesta.text)
        self.assertEqual(
            respuesta.json()["detail"],
            "La sesión expiró. Inicia sesión de nuevo.",
        )

        # Al reactivarlo, el token anterior sigue invalidado, no revive.
        respuesta = self.client.put(
            f"/api/usuarios/{usuario['id']}", json={"activo": True}
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        respuesta = self.client.get("/api/mesas/", headers=headers)
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

    def test_07_cambiar_clave_invalida_sesiones_y_permite_login_nuevo(self):
        usuario = self.crear_usuario("Sesion Clave")
        headers = iniciar_sesion(self.client, usuario["alias"])

        respuesta = self.client.put(
            f"/api/usuarios/{usuario['id']}/clave",
            json={"password": "nueva-clave-99"},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        respuesta = self.client.get("/api/mesas/", headers=headers)
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

        respuesta = self.login(usuario["alias"], "nueva-clave-99")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def test_08_clave_inicial_obliga_cambio_antes_de_operar(self):
        # Sin clave explícita, el usuario nace con la clave inicial "1234".
        respuesta = self.client.post(
            "/api/usuarios/",
            json={"alias": "Clave Inicial", "rol": "bartender"},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        usuario = respuesta.json()

        respuesta = self.client.post(
            "/api/usuarios/login",
            json={"usuario": usuario["alias"], "password": "1234"},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        sesion = respuesta.json()
        self.assertTrue(sesion["debe_cambiar_clave"])
        headers = {"Authorization": f"Bearer {sesion['access_token']}"}

        # El backend bloquea toda operación salvo el cambio de clave propio.
        respuesta = self.client.get("/api/mesas/", headers=headers)
        self.assertEqual(respuesta.status_code, 403, respuesta.text)
        self.assertEqual(
            respuesta.json()["detail"],
            "Debes cambiar la clave inicial antes de continuar.",
        )

        # No puede "cambiar" a la misma clave inicial.
        respuesta = self.client.put(
            f"/api/usuarios/{usuario['id']}/clave",
            headers=headers,
            json={"password": "1234"},
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.text)

        respuesta = self.client.put(
            f"/api/usuarios/{usuario['id']}/clave",
            headers=headers,
            json={"password": "clave-forzada-88"},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        # Cambiar la clave invalida la sesión usada para el cambio.
        respuesta = self.client.get("/api/mesas/", headers=headers)
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

        # La clave inicial ya no sirve; la nueva entra sin la marca.
        respuesta = self.client.post(
            "/api/usuarios/login",
            json={"usuario": usuario["alias"], "password": "1234"},
        )
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

        respuesta = self.client.post(
            "/api/usuarios/login",
            json={"usuario": usuario["alias"], "password": "clave-forzada-88"},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertFalse(respuesta.json()["debe_cambiar_clave"])
        headers = {
            "Authorization": f"Bearer {respuesta.json()['access_token']}"
        }
        self.assertEqual(
            self.client.get("/api/mesas/", headers=headers).status_code, 200
        )


if __name__ == "__main__":
    unittest.main()
