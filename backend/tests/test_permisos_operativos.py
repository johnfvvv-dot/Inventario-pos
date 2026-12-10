"""Pruebas de las reglas de eliminación ordenada y permisos financieros.

Cubren:
- Solo se elimina la mesa/barra con la numeración más alta.
- El Bartender no recibe ganancias ni precios de compra sin permiso.
- El permiso ``mostrar_ganancias`` habilita la información financiera.
- Las mutaciones administrativas rechazan a un Bartender.
"""

import os
import unittest
from unittest.mock import patch

# La configuración de la base debe existir antes de importar app.database.
from tests import _entorno  # noqa: F401,E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import or_, text  # noqa: E402

from app.database import SessionLocal, engine, tipo_database  # noqa: E402
from app.main import app, _cors_origin_regex, _cors_origins  # noqa: E402
from app.models import Mesa  # noqa: E402
from app.routes.mesas import MENSAJE_ELIMINACION_ORDENADA  # noqa: E402
from tests._sesion import (  # noqa: E402
    CLAVE_PRUEBAS,
    autenticar,
    cabecera_usuario,
)


class PermisosOperativosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_ctx = TestClient(app)
        cls.client = cls.client_ctx.__enter__()
        # Las pruebas actúan como Administrador salvo que usen otra sesión.
        autenticar(cls.client)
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
                "password": CLAVE_PRUEBAS,
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def cabecera(self, usuario_id: int) -> dict:
        return cabecera_usuario(self.client, usuario_id)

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

    # ------------------------------------------------------------------
    # Endurecimiento del Bloque 1
    # ------------------------------------------------------------------
    def test_07_usuario_inactivo_no_puede_crear_pedidos(self):
        bartender = self.crear_bartender("Bartender Inactivo")
        # La sesión se obtiene antes de desactivar: al desactivarlo, el
        # backend invalida sus sesiones y el token deja de servir (401).
        headers = self.cabecera(bartender["id"])
        respuesta = self.client.put(
            f"/api/usuarios/{bartender['id']}", json={"activo": False}
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        mesa = self.crear_mesa(self.siguiente_numero_mesa())
        producto = self.productos["Hamburguesa"]

        respuesta = self.client.post(
            "/api/pedidos/",
            headers=headers,
            json={
                "mesa_id": mesa["id"],
                "usuario_id": bartender["id"],
                "items": [{"producto_id": producto["id"], "cantidad": 1}],
            },
        )
        self.assertEqual(respuesta.status_code, 401, respuesta.text)
        self.assertEqual(
            respuesta.json()["detail"],
            "La sesión expiró. Inicia sesión de nuevo.",
        )

        respuesta = self.client.post(
            "/api/pedidos/para-llevar",
            headers=headers,
            json={
                "usuario_id": bartender["id"],
                "items": [{"producto_id": producto["id"], "cantidad": 1}],
                "pagos": [{"forma_pago": "efectivo", "monto": 1}],
            },
        )
        self.assertEqual(respuesta.status_code, 401, respuesta.text)
        self.assertEqual(
            respuesta.json()["detail"],
            "La sesión expiró. Inicia sesión de nuevo.",
        )

    def test_08_bartender_solo_consulta_su_propio_usuario(self):
        propio = self.crear_bartender("Bartender Propio")
        ajeno = self.crear_bartender("Bartender Ajeno")
        headers = self.cabecera(propio["id"])

        respuesta = self.client.get(
            f"/api/usuarios/{propio['id']}", headers=headers
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        respuesta = self.client.get(
            f"/api/usuarios/{ajeno['id']}", headers=headers
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        # El Administrador sí puede consultar cualquier ficha.
        respuesta = self.client.get(f"/api/usuarios/{ajeno['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def test_09_categoria_duplicada_responde_409(self):
        nombre = "Categoría Bloque 1"
        respuesta = self.client.post("/api/categorias/", json={"nombre": nombre})
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        primera = respuesta.json()

        respuesta = self.client.post("/api/categorias/", json={"nombre": nombre})
        self.assertEqual(respuesta.status_code, 409, respuesta.text)

        respuesta = self.client.post(
            "/api/categorias/", json={"nombre": f"{nombre} Bis"}
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        segunda = respuesta.json()

        # Renombrar a un nombre existente (sin distinguir mayúsculas) falla.
        respuesta = self.client.put(
            f"/api/categorias/{segunda['id']}",
            json={"nombre": nombre.lower()},
        )
        self.assertEqual(respuesta.status_code, 409, respuesta.text)

        # Mantener su propio nombre (aunque cambie mayúsculas) sí se permite.
        respuesta = self.client.put(
            f"/api/categorias/{segunda['id']}",
            json={"nombre": f"{nombre} bis"},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        self.client.delete(f"/api/categorias/{segunda['id']}")
        self.client.delete(f"/api/categorias/{primera['id']}")

    def test_10_apertura_de_turno_exige_sesion_y_cors_sin_comodin(self):
        # Sin token, cualquier ruta de la API responde 401.
        token = self.client.headers.pop("Authorization")
        try:
            respuesta = self.client.post("/api/caja/abrir")
        finally:
            self.client.headers["Authorization"] = token
        self.assertEqual(respuesta.status_code, 401, respuesta.text)

        with patch.dict(os.environ, {"CORS_ORIGINS": ""}):
            origenes = _cors_origins()
        self.assertNotIn("*", origenes)
        self.assertIn("http://localhost:3000", origenes)

        with patch.dict(os.environ, {"CORS_ORIGINS": "https://ejemplo.com/"}):
            self.assertEqual(_cors_origins(), ["https://ejemplo.com"])

        # El comodín se ignora incluso si aparece mezclado con un origen.
        with patch.dict(
            os.environ,
            {"CORS_ORIGINS": "*, https://ejemplo.com/"},
        ):
            self.assertEqual(_cors_origins(), ["https://ejemplo.com"])

        # Los previews del proyecto se aceptan aunque CORS_ORIGINS esté
        # definido; el dominio de producción sigue viniendo de la variable.
        with patch.dict(
            os.environ,
            {"CORS_ORIGINS": "https://inventario-pos-bfw.pages.dev"},
        ):
            regex = _cors_origin_regex()
            self.assertEqual(
                _cors_origins(), ["https://inventario-pos-bfw.pages.dev"]
            )
        self.assertIsNotNone(regex)
        self.assertRegex(
            "https://e706725d.inventario-pos-bfw.pages.dev", regex
        )
        self.assertNotRegex(
            "https://inventario-pos-bfw.pages.dev.evil.com", regex
        )
        self.assertNotRegex("https://otro-proyecto.pages.dev", regex)

    def test_11_edicion_no_sobrescribe_stock_y_catalogo_es_completo(self):
        respuesta = self.client.post(
            "/api/inventario/",
            json={
                "nombre": "Producto Bloque 2",
                "descripcion": "Prueba de delta",
                "precio": 1000,
                "precio_compra": 500,
                "stock": 10,
                "categoria_id": None,
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        producto = respuesta.json()

        # Simula una venta ocurrida después de cargar el formulario.
        respuesta = self.client.post(
            f"/api/inventario/{producto['id']}/stock/ajuste",
            json={"delta": -3},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertEqual(respuesta.json()["stock"], 7)

        datos_edicion = {
            "nombre": producto["nombre"],
            "descripcion": producto["descripcion"],
            "precio": 1200,
            "precio_compra": 600,
            "categoria_id": None,
        }

        # Un cliente anterior envía el stock absoluto: debe ignorarse.
        respuesta = self.client.put(
            f"/api/inventario/{producto['id']}",
            json={**datos_edicion, "stock": 10},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertEqual(respuesta.json()["stock"], 7)

        # La variación del formulario se aplica como delta sobre el stock real.
        respuesta = self.client.put(
            f"/api/inventario/{producto['id']}",
            json={**datos_edicion, "stock_delta": 2},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertEqual(respuesta.json()["stock"], 9)

        respuesta = self.client.get("/api/inventario/catalogo")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        catalogo = respuesta.json()
        self.assertTrue(any(p["id"] == producto["id"] for p in catalogo))
        self.assertTrue(all("precio_compra" not in p for p in catalogo))

        respuesta = self.client.delete(f"/api/inventario/{producto['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def test_12_indices_de_pedidos_y_pragmas_sqlite(self):
        from sqlalchemy import inspect

        indices = {
            indice["name"]
            for indice in inspect(engine).get_indexes("pedidos")
        }
        self.assertIn("ix_pedidos_fecha_estado", indices)
        self.assertIn("ix_pedidos_mesa_fecha", indices)

        if tipo_database() != "sqlite":
            self.skipTest("Los pragmas solo aplican a SQLite")

        with engine.connect() as conexion:
            modo = conexion.execute(text("PRAGMA journal_mode")).scalar()
            espera = conexion.execute(text("PRAGMA busy_timeout")).scalar()
            claves = conexion.execute(text("PRAGMA foreign_keys")).scalar()
        self.assertEqual(str(modo).lower(), "wal")
        self.assertEqual(int(espera), 5000)
        self.assertEqual(int(claves), 1)

    def test_13_migracion_recrea_indices_compuestos(self):
        from sqlalchemy import inspect

        from app.main import _migrar_indices_pedidos

        with engine.begin() as conexion:
            conexion.execute(text("DROP INDEX IF EXISTS ix_pedidos_fecha_estado"))
            conexion.execute(text("DROP INDEX IF EXISTS ix_pedidos_mesa_fecha"))

        _migrar_indices_pedidos()

        indices = {
            indice["name"]
            for indice in inspect(engine).get_indexes("pedidos")
        }
        self.assertIn("ix_pedidos_fecha_estado", indices)
        self.assertIn("ix_pedidos_mesa_fecha", indices)


if __name__ == "__main__":
    unittest.main()
