"""Pruebas de las reglas de eliminación ordenada y permisos financieros.

Cubren:
- Solo se elimina la mesa/barra con la numeración más alta.
- El Bartender no recibe ganancias ni precios de compra sin permiso.
- El permiso ``mostrar_ganancias`` habilita la información financiera.
- Las mutaciones administrativas rechazan a un Bartender.
"""

import unittest

# La configuración de la base debe existir antes de importar app.database.
from tests import _entorno  # noqa: F401,E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import or_  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Mesa  # noqa: E402
from app.routes.mesas import MENSAJE_ELIMINACION_ORDENADA  # noqa: E402


class PermisosOperativosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_ctx = TestClient(app)
        cls.client = cls.client_ctx.__enter__()
        # Las pruebas actúan como Administrador salvo que envíen otra cabecera.
        cls.client.headers.update({"X-Usuario-Id": "1"})
        turno = cls.client.get("/api/caja/turno-actual")
        if not (turno.status_code == 200 and turno.json()):
            respuesta = cls.client.post(
                "/api/caja/abrir-turno",
                json={"usuario_id": 1, "fondo_inicial": 0},
            )
            assert respuesta.status_code == 200, respuesta.text
        productos = cls.client.get("/api/inventario/?limite=500").json()["items"]
        cls.productos = {p["nombre"]: p for p in productos}

    @classmethod
    def tearDownClass(cls):
        cls.client_ctx.__exit__(None, None, None)

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def numeros_ocupados(self) -> set:
        db = SessionLocal()
        try:
            return {m.numero for m in db.query(Mesa).all()}
        finally:
            db.close()

    def siguiente_numero_mesa(self) -> int:
        """Primer número libre por encima de la mesa más alta existente."""
        db = SessionLocal()
        try:
            numeros = [
                m.numero
                for m in db.query(Mesa)
                .filter(or_(Mesa.tipo == "mesa", Mesa.tipo.is_(None)))
                .all()
            ]
        finally:
            db.close()
        ocupados = self.numeros_ocupados()
        numero = (max(numeros) if numeros else 0) + 1
        while numero in ocupados:
            numero += 1
        return numero

    def siguiente_numero_barra(self) -> int:
        """Primer grupo de barra libre por encima de la barra más alta."""
        db = SessionLocal()
        try:
            grupos = {
                m.numero // 100
                for m in db.query(Mesa).filter(Mesa.tipo == "barra").all()
            }
        finally:
            db.close()
        ocupados = self.numeros_ocupados()
        numero = (max(grupos) if grupos else 0) + 1
        while any(numero * 100 + pos in ocupados for pos in range(1, 21)):
            numero += 1
        return numero

    def crear_mesa(self, numero: int) -> dict:
        respuesta = self.client.post(
            "/api/mesas/",
            json={"numero": numero, "capacidad": 4, "estado": "disponible"},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def crear_barra(self, numero: int, capacidad: int = 2) -> list:
        respuesta = self.client.post(
            "/api/mesas/barra",
            json={"numero": numero, "capacidad": capacidad},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def crear_bartender(self, alias: str) -> dict:
        respuesta = self.client.post(
            "/api/usuarios/",
            json={
                "alias": alias,
                "nombre": alias,
                "rol": "bartender",
                "password": "1234",
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def cabecera(self, usuario_id: int) -> dict:
        return {"X-Usuario-Id": str(usuario_id)}

    # ------------------------------------------------------------------
    # Eliminación ordenada
    # ------------------------------------------------------------------
    def test_01_eliminacion_ordenada_mesas(self):
        m1 = self.crear_mesa(self.siguiente_numero_mesa())
        m2 = self.crear_mesa(self.siguiente_numero_mesa())
        m3 = self.crear_mesa(self.siguiente_numero_mesa())

        for mesa in (m1, m2):
            respuesta = self.client.delete(f"/api/mesas/{mesa['id']}")
            self.assertEqual(respuesta.status_code, 400, respuesta.text)
            self.assertEqual(
                respuesta.json()["detail"], MENSAJE_ELIMINACION_ORDENADA
            )

        respuesta = self.client.delete(f"/api/mesas/{m3['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        # Al desaparecer la última, la anterior pasa a ser la máxima.
        respuesta = self.client.delete(f"/api/mesas/{m2['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        respuesta = self.client.delete(f"/api/mesas/{m1['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def test_02_eliminacion_ordenada_barras(self):
        b1 = self.crear_barra(self.siguiente_numero_barra(), 2)
        b2 = self.crear_barra(self.siguiente_numero_barra(), 2)

        respuesta = self.client.delete(f"/api/mesas/{b1[0]['id']}")
        self.assertEqual(respuesta.status_code, 400, respuesta.text)
        self.assertEqual(
            respuesta.json()["detail"], MENSAJE_ELIMINACION_ORDENADA
        )

        respuesta = self.client.delete(f"/api/mesas/{b2[0]['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        respuesta = self.client.delete(f"/api/mesas/{b1[0]['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    # ------------------------------------------------------------------
    # Ganancias y costos
    # ------------------------------------------------------------------
    def test_03_bartender_no_ve_ganancias_por_defecto(self):
        bartender = self.crear_bartender("Bartender Ganancias Off")
        self.assertFalse(bartender["mostrar_ganancias"])
        headers = self.cabecera(bartender["id"])

        resumen = self.client.get("/api/caja/resumen?dias=1", headers=headers)
        self.assertEqual(resumen.status_code, 200, resumen.text)
        self.assertIsNone(resumen.json()["ganancia"])

        turno = self.client.get("/api/caja/turno-actual", headers=headers)
        self.assertEqual(turno.status_code, 200, turno.text)
        if turno.json():
            self.assertIsNone(turno.json()["ganancia"])

        turnos = self.client.get("/api/caja/turnos?limite=5", headers=headers)
        self.assertEqual(turnos.status_code, 200, turnos.text)
        self.assertTrue(all(t["ganancia"] is None for t in turnos.json()))

        serie = self.client.get(
            "/api/caja/ventas-por-dia?dias=1", headers=headers
        )
        self.assertEqual(serie.status_code, 200, serie.text)
        self.assertIsNone(serie.json()["total_ganancia"])
        self.assertTrue(
            all(d["ganancia"] is None for d in serie.json()["serie"])
        )

        # El Administrador sí recibe la información financiera.
        resumen_admin = self.client.get("/api/caja/resumen?dias=1")
        self.assertEqual(resumen_admin.status_code, 200, resumen_admin.text)
        self.assertIsNotNone(resumen_admin.json()["ganancia"])

    def test_04_permiso_mostrar_ganancias_habilita_informacion(self):
        bartender = self.crear_bartender("Bartender Ganancias On")
        respuesta = self.client.put(
            f"/api/usuarios/{bartender['id']}",
            json={"mostrar_ganancias": True},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertTrue(respuesta.json()["mostrar_ganancias"])

        headers = self.cabecera(bartender["id"])
        resumen = self.client.get("/api/caja/resumen?dias=1", headers=headers)
        self.assertEqual(resumen.status_code, 200, resumen.text)
        self.assertIsNotNone(resumen.json()["ganancia"])

        turno = self.client.get("/api/caja/turno-actual", headers=headers)
        self.assertEqual(turno.status_code, 200, turno.text)
        if turno.json():
            self.assertIsNotNone(turno.json()["ganancia"])

        turnos = self.client.get("/api/caja/turnos?limite=5", headers=headers)
        self.assertEqual(turnos.status_code, 200, turnos.text)
        self.assertTrue(all(t["ganancia"] is not None for t in turnos.json()))

        serie = self.client.get(
            "/api/caja/ventas-por-dia?dias=1", headers=headers
        )
        self.assertEqual(serie.status_code, 200, serie.text)
        self.assertIsNotNone(serie.json()["total_ganancia"])
        self.assertTrue(
            all(d["ganancia"] is not None for d in serie.json()["serie"])
        )

    def test_05_precio_compra_oculto_sin_permiso(self):
        bartender = self.crear_bartender("Bartender Costos")
        headers = self.cabecera(bartender["id"])

        inventario = self.client.get("/api/inventario/?limite=500", headers=headers)
        self.assertEqual(inventario.status_code, 200, inventario.text)
        self.assertTrue(
            all(p["precio_compra"] is None for p in inventario.json()["items"])
        )

        inventario_admin = self.client.get("/api/inventario/?limite=500")
        self.assertEqual(inventario_admin.status_code, 200, inventario_admin.text)
        self.assertTrue(
            all(
                p["precio_compra"] is not None
                for p in inventario_admin.json()["items"]
            )
        )

        respuesta = self.client.put(
            f"/api/usuarios/{bartender['id']}",
            json={"mostrar_ganancias": True},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        inventario_con_permiso = self.client.get(
            "/api/inventario/?limite=500", headers=headers
        )
        self.assertEqual(
            inventario_con_permiso.status_code,
            200,
            inventario_con_permiso.text,
        )
        self.assertTrue(
            all(
                p["precio_compra"] is not None
                for p in inventario_con_permiso.json()["items"]
            )
        )

    # ------------------------------------------------------------------
    # Mutaciones administrativas
    # ------------------------------------------------------------------
    def test_06_bartender_no_puede_mutar_inventario_usuarios_ni_config(self):
        bartender = self.crear_bartender("Bartender Sin Admin")
        headers = self.cabecera(bartender["id"])

        respuesta = self.client.post(
            "/api/usuarios/",
            headers=headers,
            json={"alias": "No Permitido", "rol": "bartender"},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        respuesta = self.client.post(
            "/api/inventario/",
            headers=headers,
            json={
                "nombre": "Producto No Permitido",
                "precio": 10,
                "precio_compra": 5,
                "stock": 1,
            },
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        respuesta = self.client.post(
            "/api/categorias/",
            headers=headers,
            json={"nombre": "Categoría No Permitida"},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        respuesta = self.client.put(
            "/api/configuracion/",
            headers=headers,
            json={"nombre_negocio": "No permitido"},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        producto = self.productos["Hamburguesa"]
        respuesta = self.client.post(
            f"/api/inventario/{producto['id']}/stock/ajuste",
            headers=headers,
            json={"delta": 1},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        # El Administrador habilita el ingreso de stock y el Bartender solo
        # puede sumar; descontar sigue estando prohibido.
        respuesta = self.client.put(
            f"/api/usuarios/{bartender['id']}",
            json={"ingreso_stock": True},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        respuesta = self.client.post(
            f"/api/inventario/{producto['id']}/stock/ajuste",
            headers=headers,
            json={"delta": 1},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertIsNone(respuesta.json()["precio_compra"])

        respuesta = self.client.post(
            f"/api/inventario/{producto['id']}/stock/ajuste",
            headers=headers,
            json={"delta": -1},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        # Restaura el stock usado por la prueba.
        respuesta = self.client.post(
            f"/api/inventario/{producto['id']}/stock/ajuste",
            json={"delta": -1},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)


if __name__ == "__main__":
    unittest.main()
