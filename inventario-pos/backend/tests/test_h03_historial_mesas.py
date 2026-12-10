"""Pruebas de H-03: borrado de mesas con historial de cuentas y Bolirana.

Cubren:
- Una mesa con divisiones pagadas se elimina sin error 500.
- Los tickets de división conservan "Mesa N" después del borrado.
- La última configuración de Bolirana conserva la etiqueta y marca la cuenta
  como no disponible.
- La migración de SQLite quita el NOT NULL de ``divisiones.mesa_id`` sin
  perder datos ni índices.
- Con ``PRAGMA foreign_keys=ON`` no quedan referencias huérfanas.
"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# La configuración de la base debe existir antes de importar app.database.
from tests import _entorno  # noqa: F401,E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.database import SessionLocal, engine, tipo_database  # noqa: E402
from app.main import app, _migrar_divisiones_mesa_nullable  # noqa: E402
from app.models import Division, ParticipanteBolirana  # noqa: E402
from tests._sesion import autenticar  # noqa: E402


class HistorialMesasH03Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_ctx = TestClient(app)
        cls.client = cls.client_ctx.__enter__()
        autenticar(cls.client)
        turno = cls.client.get("/api/caja/turno-actual")
        if not (turno.status_code == 200 and turno.json()):
            respuesta = cls.client.post(
                "/api/caja/abrir-turno",
                json={"usuario_id": 1, "fondo_inicial": 0},
            )
            assert respuesta.status_code == 200, respuesta.text
        # El módulo de Bolirana debe estar habilitado para la partida.
        respuesta = cls.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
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
    def crear_mesa(self, numero: int) -> dict:
        respuesta = self.client.post(
            "/api/mesas/",
            json={"numero": numero, "capacidad": 4, "estado": "disponible"},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def ocupar_mesa(self, mesa_id: int) -> None:
        respuesta = self.client.post(f"/api/mesas/{mesa_id}/ocupar")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def crear_pedido(self, mesa_id: int, producto: dict, cantidad: int) -> dict:
        respuesta = self.client.post(
            "/api/pedidos/",
            json={
                "mesa_id": mesa_id,
                "usuario_id": 1,
                "items": [
                    {
                        "producto_id": producto["id"],
                        "cantidad": cantidad,
                    }
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def crear_bolirana(self, nombre: str) -> dict:
        respuesta = self.client.post(
            "/api/boliranas/",
            json={"nombre": nombre, "usuario_id": 1},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def iniciar_partida(self, bolirana_id: int, participantes: list) -> dict:
        respuesta = self.client.post(
            f"/api/boliranas/{bolirana_id}/iniciar",
            json={"usuario_id": 1, "participantes": participantes},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        return respuesta.json()

    # ------------------------------------------------------------------
    # Borrado con historial
    # ------------------------------------------------------------------
    def test_borrado_barra_con_division_pagada(self):
        respuesta = self.client.post(
            "/api/mesas/barra",
            json={"numero": 99, "capacidad": 2},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        plazas = respuesta.json()
        self.assertEqual(len(plazas), 2)
        plaza = plazas[0]
        self.ocupar_mesa(plaza["id"])

        self.crear_pedido(plaza["id"], self.productos["Hamburguesa"], 2)
        respuesta = self.client.post(
            "/api/cuentas/dividir",
            json={
                "usuario_id": 1,
                "barra_numero": 99,
                "participantes": [
                    {
                        "alias": "Cliente Barra H3 A",
                        "items": [
                            {
                                "producto_id": self.productos["Hamburguesa"][
                                    "id"
                                ],
                                "cantidad": 1,
                            }
                        ],
                    },
                    {
                        "alias": "Cliente Barra H3 B",
                        "items": [
                            {
                                "producto_id": self.productos["Hamburguesa"][
                                    "id"
                                ],
                                "cantidad": 1,
                            }
                        ],
                    },
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        division = respuesta.json()
        self.assertEqual(division["mesa_id"], plaza["id"])
        for participante in division["participantes"]:
            pago = self.client.post(
                f"/api/cuentas/participante/{participante['id']}/pagar",
                params={"forma_pago": "efectivo", "usuario_id": 1},
            )
            self.assertEqual(pago.status_code, 200, pago.text)

        respuesta = self.client.delete(f"/api/mesas/{plaza['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        db = SessionLocal()
        try:
            guardada = (
                db.query(Division)
                .filter(Division.id == division["id"])
                .first()
            )
            self.assertIsNotNone(guardada)
            self.assertIsNone(guardada.mesa_id)
            self.assertEqual(
                guardada.mesa_etiqueta_historica, "Barra 99"
            )
        finally:
            db.close()

        tickets = self.client.get("/api/caja/tickets").json()["tickets"]
        tickets_barra = [
            t
            for t in tickets
            if t["tipo"] == "division"
            and t["alias"] in {"Cliente Barra H3 A", "Cliente Barra H3 B"}
        ]
        self.assertEqual(len(tickets_barra), 2)
        for ticket in tickets_barra:
            self.assertEqual(ticket["mesa"], "Barra 99")

    def test_borrado_con_divisiones_y_bolirana_conserva_historial(self):
        mesa = self.crear_mesa(930)
        rival = self.crear_mesa(931)
        self.ocupar_mesa(mesa["id"])
        self.ocupar_mesa(rival["id"])

        # Partida finalizada sin consumo: deja participantes históricos que
        # referencian ambas mesas.
        bolirana = self.crear_bolirana("Bolirana H-03")
        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {"tipo": "mesa", "mesa_id": mesa["id"]},
                {"tipo": "mesa", "mesa_id": rival["id"]},
                {
                    "tipo": "alias",
                    "alias": "Jugador H3",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
            ],
        )
        participantes_partida = {
            p["etiqueta"]: p
            for p in partida["partida"]["participantes"]
        }
        respuesta = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={
                "usuario_id": 1,
                "perdedores": [
                    participantes_partida["Mesa 930"]["id"]
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        # Cuenta de mesa dividida y pagada por completo.
        self.crear_pedido(mesa["id"], self.productos["Hamburguesa"], 2)
        respuesta = self.client.post(
            "/api/cuentas/dividir",
            json={
                "usuario_id": 1,
                "mesa_id": mesa["id"],
                "participantes": [
                    {
                        "alias": "Cliente H3 A",
                        "items": [
                            {
                                "producto_id": self.productos["Hamburguesa"][
                                    "id"
                                ],
                                "cantidad": 1,
                            }
                        ],
                    },
                    {
                        "alias": "Cliente H3 B",
                        "items": [
                            {
                                "producto_id": self.productos["Hamburguesa"][
                                    "id"
                                ],
                                "cantidad": 1,
                            }
                        ],
                    },
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        division = respuesta.json()
        for participante in division["participantes"]:
            pago = self.client.post(
                f"/api/cuentas/participante/{participante['id']}/pagar",
                params={"forma_pago": "efectivo", "usuario_id": 1},
            )
            self.assertEqual(pago.status_code, 200, pago.text)

        # La mesa más alta se elimina primero, luego la mesa con historial.
        respuesta = self.client.delete(f"/api/mesas/{rival['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        respuesta = self.client.delete(f"/api/mesas/{mesa['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        # La división quedó sin referencia viva, pero conserva su origen.
        db = SessionLocal()
        try:
            guardada = (
                db.query(Division)
                .filter(Division.id == division["id"])
                .first()
            )
            self.assertIsNotNone(guardada)
            self.assertIsNone(guardada.mesa_id)
            self.assertEqual(guardada.mesa_numero_historico, 930)
            self.assertEqual(guardada.mesa_etiqueta_historica, "Mesa 930")

            historicos = (
                db.query(ParticipanteBolirana)
                .filter(
                    ParticipanteBolirana.partida_id
                    == partida["partida"]["id"]
                )
                .all()
            )
            self.assertEqual(len(historicos), 3)
            por_etiqueta = {p.etiqueta(): p for p in historicos}
            self.assertEqual(
                set(por_etiqueta),
                {"Mesa 930", "Mesa 931", "Jugador H3 · Mesa 930"},
            )
            self.assertTrue(all(p.mesa_id is None for p in historicos))
            self.assertTrue(
                all(
                    p.mesa_etiqueta_historica
                    for p in historicos
                    if p.tipo == "mesa"
                )
            )
            alias_historico = next(
                p for p in historicos if p.tipo == "alias"
            )
            self.assertIsNone(alias_historico.origen_mesa_id)
            self.assertEqual(
                alias_historico.origen_mesa_numero_historico, 930
            )
            self.assertEqual(
                alias_historico.origen_etiqueta_historica, "Mesa 930"
            )
        finally:
            db.close()

        # Los tickets de los clientes conservan el nombre de la mesa.
        tickets = self.client.get("/api/caja/tickets").json()["tickets"]
        tickets_division = [
            t
            for t in tickets
            if t["tipo"] == "division"
            and t["alias"] in {"Cliente H3 A", "Cliente H3 B"}
        ]
        self.assertEqual(len(tickets_division), 2)
        for ticket in tickets_division:
            self.assertEqual(ticket["mesa"], "Mesa 930")

        # La configuración anterior de Bolirana mantiene las etiquetas y
        # detecta que las mesas ya no existen.
        configuracion = self.client.get(
            f"/api/boliranas/{bolirana['id']}/configuracion-anterior"
        ).json()
        self.assertTrue(configuracion["disponible"])
        etiquetas = {
            p["etiqueta"]: p for p in configuracion["participantes"]
        }
        self.assertEqual(
            set(etiquetas),
            {"Mesa 930", "Mesa 931", "Jugador H3 · Mesa 930"},
        )
        for participante in configuracion["participantes"]:
            self.assertFalse(participante["disponible"])
            self.assertIn("ya no existe", participante["motivo"])

        # Para SQLite: la integridad referencial queda activa y sin huérfanos.
        if tipo_database() == "sqlite":
            with engine.connect() as conexion:
                self.assertEqual(
                    conexion.exec_driver_sql("PRAGMA foreign_keys").scalar(),
                    1,
                )
                violaciones = conexion.execute(
                    text("PRAGMA foreign_key_check")
                ).fetchall()
            self.assertEqual(violaciones, [])

    def test_borrado_pendiente_sigue_bloqueado(self):
        mesa = self.crear_mesa(932)
        self.ocupar_mesa(mesa["id"])
        self.crear_pedido(mesa["id"], self.productos["Hamburguesa"], 2)
        respuesta = self.client.post(
            "/api/cuentas/dividir",
            json={
                "usuario_id": 1,
                "mesa_id": mesa["id"],
                "participantes": [
                    {
                        "alias": "Cliente H3 Pendiente A",
                        "items": [
                            {
                                "producto_id": self.productos["Hamburguesa"][
                                    "id"
                                ],
                                "cantidad": 1,
                            }
                        ],
                    },
                    {
                        "alias": "Cliente H3 Pendiente B",
                        "items": [
                            {
                                "producto_id": self.productos["Hamburguesa"][
                                    "id"
                                ],
                                "cantidad": 1,
                            }
                        ],
                    },
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        division = respuesta.json()

        # La regla de cuentas pendientes se valida antes de tocar el historial.
        respuesta = self.client.delete(f"/api/mesas/{mesa['id']}")
        self.assertEqual(respuesta.status_code, 400, respuesta.text)
        self.assertIn("cuenta pendiente", respuesta.json()["detail"])

        for participante in division["participantes"]:
            pago = self.client.post(
                f"/api/cuentas/participante/{participante['id']}/pagar",
                params={"forma_pago": "efectivo", "usuario_id": 1},
            )
            self.assertEqual(pago.status_code, 200, pago.text)

        respuesta = self.client.delete(f"/api/mesas/{mesa['id']}")
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def test_migracion_sqlite_quita_not_null_sin_perder_datos(self):
        if tipo_database() != "sqlite":
            self.skipTest("La reconstrucción de tabla solo aplica a SQLite")

        carpeta = Path(tempfile.mkdtemp(prefix="h03_migracion_"))
        ruta = carpeta / "divisiones_viejas.db"
        motor = create_engine(f"sqlite:///{ruta.as_posix()}")
        try:
            with motor.begin() as conexion:
                conexion.exec_driver_sql(
                    "CREATE TABLE mesas ("
                    "id INTEGER NOT NULL, "
                    "PRIMARY KEY (id)"
                    ")"
                )
                conexion.exec_driver_sql(
                    "CREATE TABLE usuarios ("
                    "id INTEGER NOT NULL, "
                    "PRIMARY KEY (id)"
                    ")"
                )
                conexion.exec_driver_sql(
                    "CREATE TABLE divisiones ("
                    "id INTEGER NOT NULL, "
                    "mesa_id INTEGER NOT NULL, "
                    "usuario_id INTEGER NOT NULL, "
                    "fecha DATETIME, "
                    "total FLOAT, "
                    "estado VARCHAR(20), "
                    "forma_pago VARCHAR(20), "
                    "fecha_ocupacion DATETIME, "
                    "PRIMARY KEY (id), "
                    "FOREIGN KEY(mesa_id) REFERENCES mesas (id), "
                    "FOREIGN KEY(usuario_id) REFERENCES usuarios (id)"
                    ")"
                )
                conexion.exec_driver_sql(
                    "CREATE TABLE participantes ("
                    "id INTEGER NOT NULL, "
                    "division_id INTEGER NOT NULL, "
                    "PRIMARY KEY (id), "
                    "FOREIGN KEY(division_id) REFERENCES divisiones (id)"
                    ")"
                )
                conexion.exec_driver_sql(
                    "CREATE INDEX ix_divisiones_id ON divisiones (id)"
                )
                conexion.exec_driver_sql(
                    "INSERT INTO mesas (id) VALUES (42)"
                )
                conexion.exec_driver_sql(
                    "INSERT INTO usuarios (id) VALUES (1)"
                )
                conexion.exec_driver_sql(
                    "INSERT INTO divisiones "
                    "(id, mesa_id, usuario_id, total, estado) "
                    "VALUES (1, 42, 1, 10.5, 'pagada')"
                )
                conexion.exec_driver_sql(
                    "INSERT INTO participantes (id, division_id) "
                    "VALUES (7, 1)"
                )

            columnas = {
                c["name"]: c
                for c in inspect(motor).get_columns("divisiones")
            }
            self.assertFalse(columnas["mesa_id"]["nullable"])

            with patch("app.main.engine", motor):
                _migrar_divisiones_mesa_nullable()

            columnas = {
                c["name"]: c
                for c in inspect(motor).get_columns("divisiones")
            }
            self.assertTrue(columnas["mesa_id"]["nullable"])
            with motor.connect() as conexion:
                fila = conexion.execute(
                    text(
                        "SELECT id, mesa_id, usuario_id, total, estado "
                        "FROM divisiones"
                    )
                ).one()
                division_participante = conexion.execute(
                    text(
                        "SELECT division_id FROM participantes WHERE id = 7"
                    )
                ).scalar()
                violaciones = conexion.exec_driver_sql(
                    "PRAGMA foreign_key_check"
                ).fetchall()
                indices = {
                    indice["name"]
                    for indice in inspect(motor).get_indexes("divisiones")
                }
            self.assertEqual(tuple(fila), (1, 42, 1, 10.5, "pagada"))
            self.assertEqual(division_participante, 1)
            self.assertEqual(violaciones, [])
            self.assertIn("ix_divisiones_id", indices)
        finally:
            motor.dispose()
            shutil.rmtree(carpeta, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
