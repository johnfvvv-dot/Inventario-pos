"""Pruebas de integración del módulo de Bolirana.

Cubre el flujo completo: activación del módulo, candados de mesas, carga de
bebidas, liquidación entre perdedores y cargos cargados siempre a la cuenta de
origen (mesa, barra o cliente individual).
"""

import unittest

# La configuración de la base debe existir antes de importar app.database.
from tests import _entorno  # noqa: F401,E402

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from tests._sesion import CLAVE_PRUEBAS, autenticar, cabecera_usuario  # noqa: E402


class BoliranaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_ctx = TestClient(app)
        cls.client = cls.client_ctx.__enter__()
        # Las pruebas actúan como Administrador salvo que usen otra sesión.
        autenticar(cls.client)
        # La suite completa puede dejar un turno abierto de otro módulo.
        turno = cls.client.get("/api/caja/turno-actual")
        if not (turno.status_code == 200 and turno.json()):
            respuesta = cls.client.post(
                "/api/caja/abrir-turno",
                json={"usuario_id": 1, "fondo_inicial": 0},
            )
            assert respuesta.status_code == 200, respuesta.text
        productos = cls.client.get("/api/inventario/?limite=500").json()["items"]
        cls.productos = {p["nombre"]: p for p in productos}
        cls.refresco = cls.productos["Refresco"]
        cls.hamburguesa = cls.productos["Hamburguesa"]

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

    def crear_bolirana(self, nombre: str, usuario_id: int = 1) -> dict:
        respuesta = self.client.post(
            "/api/boliranas/",
            json={"nombre": nombre, "usuario_id": usuario_id},
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.text)
        return respuesta.json()

    def iniciar_partida(
        self, bolirana_id: int, participantes: list, modalidad: str = "directo"
    ) -> dict:
        respuesta = self.client.post(
            f"/api/boliranas/{bolirana_id}/iniciar",
            json={
                "usuario_id": 1,
                "modalidad": modalidad,
                "participantes": participantes,
            },
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        return respuesta.json()

    def cargos_de_cuenta(self, cuenta: dict) -> list:
        """Cargos de Bolirana que viven en las cuentas de cliente."""
        return [
            item
            for division in cuenta["divisiones"]
            for participante in division["participantes"]
            for item in participante["items"]
            if item.get("es_cargo")
        ]

    # ------------------------------------------------------------------
    # Configuración
    # ------------------------------------------------------------------
    def test_01_configuracion_modulo_solo_admin(self):
        # El bartender no puede cambiar el interruptor global.
        bartender = self.client.post(
            "/api/usuarios/",
            json={
                "alias": "BartenderBolirana",
                "rol": "bartender",
                "password": CLAVE_PRUEBAS,
            },
        )
        self.assertEqual(bartender.status_code, 201, bartender.text)
        bartender_id = bartender.json()["id"]
        headers = cabecera_usuario(self.client, bartender_id)

        respuesta = self.client.put(
            "/api/configuracion/modulos",
            headers=headers,
            json={"usuario_id": bartender_id, "modulo_bolirana": True},
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.text)

        respuesta = self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        self.assertTrue(respuesta.json()["modulo_bolirana"])

        config = self.client.get("/api/configuracion/").json()
        self.assertTrue(config["modulo_bolirana"])

    def test_01b_desactivar_modulo_quita_candados(self):
        """Al desactivar el módulo, las mesas dejan de estar bloqueadas."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(902)
        self.ocupar_mesa(mesa["id"])
        bolirana = self.crear_bolirana("Bolirana Candado")

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {"tipo": "mesa", "mesa_id": mesa["id"]},
                {
                    "tipo": "alias",
                    "alias": "Jugador Candado",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
            ],
        )
        participantes = partida["partida"]["participantes"]

        listado = self.client.get("/api/mesas/").json()
        fila = next(m for m in listado if m["id"] == mesa["id"])
        self.assertTrue(fila["en_bolirana"])

        # Desactivar el módulo elimina avisos y candados de cierre.
        respuesta = self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": False},
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

        listado = self.client.get("/api/mesas/").json()
        fila = next(m for m in listado if m["id"] == mesa["id"])
        self.assertFalse(fila["en_bolirana"])

        # La cuenta tampoco queda marcada en modo solo consulta.
        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        self.assertFalse(cuenta["en_bolirana"])
        self.assertIsNone(cuenta["bolirana_nombre"])

        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)

        # Se reactiva y se liquida la partida (sin bebidas) para limpiar.
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={
                "usuario_id": 1,
                "perdedores": [p["id"] for p in participantes],
            },
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)
        self.assertEqual(liquidar.json()["estado"], "disponible")

        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_01c_cuenta_barra_en_bolirana(self):
        """La cuenta de una barra en partida se consulta en modo solo lectura."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        plazas = self.client.post(
            "/api/mesas/barra",
            json={"numero": 95, "capacidad": 2},
        ).json()
        self.ocupar_mesa(plazas[0]["id"])
        bolirana = self.crear_bolirana("Bolirana Barra")
        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {"tipo": "barra", "barra_numero": 95},
                {
                    "tipo": "alias",
                    "alias": "Jugador Barra",
                    "origen_tipo": "barra",
                    "origen_barra_numero": 95,
                },
            ],
        )
        participante_barra = next(
            p for p in partida["partida"]["participantes"] if p["tipo"] == "barra"
        )

        # La tarjeta agregada de la barra muestra la píldora con candado.
        listado = self.client.get("/api/mesas/").json()
        tarjeta = next(
            m for m in listado if m["tipo"] == "barra" and m["numero"] == 95
        )
        self.assertTrue(tarjeta["en_bolirana"])
        self.assertEqual(tarjeta["bolirana_nombre"], "Bolirana Barra")

        # La cuenta de la barra se puede consultar y llega marcada.
        cuenta = self.client.get("/api/cuentas/barra/95").json()
        self.assertTrue(cuenta["en_bolirana"])
        self.assertEqual(cuenta["bolirana_nombre"], "Bolirana Barra")

        # Liquidar con la barra como perdedora y cerrar su cuenta.
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={
                "usuario_id": 1,
                "perdedores": [participante_barra["id"]],
            },
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta = self.client.get("/api/cuentas/barra/95").json()
        self.assertFalse(cuenta["en_bolirana"])
        self.assertIsNone(cuenta["bolirana_nombre"])

        cierre = self.client.post(
            "/api/cuentas/barra/95/cerrar",
            params={"forma_pago": "efectivo", "liberar_barra": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)

        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02_flujo_completo_de_partida(self):
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(901)
        self.ocupar_mesa(mesa["id"])
        bolirana = self.crear_bolirana("Bolirana Test 1")

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {"tipo": "mesa", "mesa_id": mesa["id"]},
                {
                    "tipo": "alias",
                    "alias": "Carlos",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
            ],
        )
        self.assertEqual(partida["estado"], "en_partida")
        participantes = partida["partida"]["participantes"]
        self.assertEqual(len(participantes), 2)
        mesa_participante = next(p for p in participantes if p["tipo"] == "mesa")
        alias_participante = next(p for p in participantes if p["tipo"] == "alias")

        # El listado de mesas avisa que la mesa está en una partida.
        listado = self.client.get("/api/mesas/").json()
        mesa_listada = next(m for m in listado if m["id"] == mesa["id"])
        self.assertTrue(mesa_listada["en_bolirana"])
        self.assertEqual(mesa_listada["bolirana_nombre"], "Bolirana Test 1")

        # La cuenta se puede consultar y llega marcada en modo solo consulta.
        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        self.assertTrue(cuenta["en_bolirana"])
        self.assertEqual(cuenta["bolirana_nombre"], "Bolirana Test 1")

        # Candado: no se puede cerrar la cuenta de la mesa participante.
        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(cierre.status_code, 409, cierre.text)
        self.assertIn("partida activa en Bolirana", cierre.json()["detail"])

        # Candado: tampoco se puede cerrar el turno.
        cierre_turno = self.client.post("/api/caja/cerrar", json={"observaciones": ""})
        self.assertEqual(cierre_turno.status_code, 409, cierre_turno.text)

        # No se puede iniciar otra partida en la misma bolirana.
        repetida = self.client.post(
            f"/api/boliranas/{bolirana['id']}/iniciar",
            json={
                "usuario_id": 1,
                "participantes": [
                    {"tipo": "mesa", "mesa_id": mesa["id"]},
                    {
                        "tipo": "alias",
                        "alias": "Otro",
                        "origen_tipo": "mesa",
                        "origen_mesa_id": mesa["id"],
                    },
                ],
            },
        )
        self.assertEqual(repetida.status_code, 409, repetida.text)

        # Cargar bebidas descuenta stock.
        stock_antes = self.refresco["stock"]
        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [
                    {"producto_id": self.refresco["id"], "cantidad": 2},
                ],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total_ronda = carga.json()["partida"]["total_bebidas"]
        self.assertAlmostEqual(total_ronda, self.refresco["precio"] * 2, places=2)

        inventario = self.client.get("/api/inventario/?limite=500").json()["items"]
        producto = next(p for p in inventario if p["id"] == self.refresco["id"])
        self.assertEqual(producto["stock"], stock_antes - 2)

        # Liquidar: ambos pierden y el total se divide en partes iguales.
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={
                "usuario_id": 1,
                "perdedores": [mesa_participante["id"], alias_participante["id"]],
            },
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)
        self.assertEqual(liquidar.json()["estado"], "disponible")
        esperado = round(total_ronda / 2, 2)

        # Con un cargo de bolirana pendiente tampoco se puede cerrar el turno.
        cierre_turno = self.client.post(
            "/api/caja/cerrar", json={"observaciones": ""}
        )
        self.assertEqual(cierre_turno.status_code, 409, cierre_turno.text)
        self.assertIn("pedidos pendientes de pago", cierre_turno.json()["detail"])

        # El cargo vive en una Cuenta de Cliente (división), no en la Cuenta
        # General: la mesa directa y el alias reciben su parte por separado.
        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        # Ya liquidada, la cuenta deja de estar en modo solo consulta.
        self.assertFalse(cuenta["en_bolirana"])
        self.assertIsNone(cuenta["bolirana_nombre"])
        self.assertEqual(cuenta["pedidos"], [])
        self.assertAlmostEqual(cuenta["total_general"], 0.0, places=2)
        self.assertAlmostEqual(
            cuenta["total_divisiones"], total_ronda, places=2
        )
        cargos = self.cargos_de_cuenta(cuenta)
        self.assertEqual(len(cargos), 2)
        for cargo in cargos:
            self.assertAlmostEqual(cargo["subtotal"], esperado, places=2)
        self.assertAlmostEqual(
            sum(c["subtotal"] for c in cargos), total_ronda, places=2
        )
        for cargo in cargos:
            self.assertTrue(
                cargo["producto_nombre"].startswith("Bolirana #1")
            )
            self.assertEqual(cargo["detalle"], "½ de: 2 Refresco")
        self.assertEqual({c["alias"] for c in cargos}, {"Mesa 901", "Carlos"})
        conceptos = {c["producto_nombre"] for c in cargos}
        self.assertIn("Bolirana #1", conceptos)
        self.assertIn("Bolirana #1 · Carlos", conceptos)

        # Ya sin partida activa, la mesa puede cobrarse y liberarse. El cobro
        # incluye los dos cargos de la partida en la misma cuenta.
        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)

        # Cada Cuenta de Cliente conserva su propio ticket: la mesa directa y
        # el alias no se mezclan en un mismo comprobante.
        tickets = self.client.get("/api/caja/tickets").json()["tickets"]
        tickets_mesa = [t for t in tickets if t["mesa"] == "Mesa 901"]
        self.assertEqual(len(tickets_mesa), 2)
        por_alias = {t["alias"]: t for t in tickets_mesa}
        self.assertEqual(set(por_alias), {"Mesa 901", "Carlos"})
        for ticket in tickets_mesa:
            self.assertEqual(len(ticket["items"]), 1)
            cargo_ticket = ticket["items"][0]
            self.assertTrue(cargo_ticket["es_cargo"])
            self.assertEqual(cargo_ticket["detalle"], "½ de: 2 Refresco")
            self.assertAlmostEqual(
                cargo_ticket["subtotal"], esperado, places=2
            )
            self.assertAlmostEqual(ticket["total"], esperado, places=2)
        self.assertEqual(
            por_alias["Mesa 901"]["items"][0]["nombre"], "Bolirana #1"
        )
        self.assertEqual(
            por_alias["Carlos"]["items"][0]["nombre"], "Bolirana #1 · Carlos"
        )

        # El consumo se registra una sola vez en el historial del turno, con
        # su detalle de bebidas y fracción.
        historial = self.client.get(
            "/api/caja/historial",
            params={"limite": 50, "origen": ""},
        ).json()["items"]
        cargos_historial = [
            h
            for h in historial
            if (h.get("concepto") or "").startswith("Bolirana #1")
        ]
        self.assertEqual(len(cargos_historial), 2)
        for cargo in cargos_historial:
            self.assertEqual(
                cargo["concepto_detalle"], "½ de: 2 Refresco"
            )

        # La bolirana con historial se elimina lógicamente.
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)
        activas = self.client.get("/api/boliranas/").json()
        self.assertFalse(any(b["id"] == bolirana["id"] for b in activas))

    def test_02a_alias_sin_cuenta_de_origen_es_rechazado(self):
        """Ningún alias puede quedar como jugador libre sin cuenta."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(909)
        self.ocupar_mesa(mesa["id"])
        bolirana = self.crear_bolirana("Bolirana Sin Origen")

        respuesta = self.client.post(
            f"/api/boliranas/{bolirana['id']}/iniciar",
            json={
                "usuario_id": 1,
                "participantes": [
                    {"tipo": "mesa", "mesa_id": mesa["id"]},
                    {"tipo": "alias", "alias": "Sin Cuenta"},
                ],
            },
        )
        self.assertEqual(respuesta.status_code, 422, respuesta.text)
        self.assertIn(
            "Selecciona la mesa, barra o cliente individual",
            respuesta.text,
        )

        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)

    def test_02b_alias_vinculado_a_mesa_carga_en_su_cuenta(self):
        """Un alias vinculado bloquea y cobra en la cuenta de su mesa."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(903)
        self.ocupar_mesa(mesa["id"])
        bolirana = self.crear_bolirana("Bolirana Alias")

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {
                    "tipo": "alias",
                    "alias": "Luis",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
                {
                    "tipo": "alias",
                    "alias": "Pedro",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
            ],
        )
        participantes = partida["partida"]["participantes"]
        luis = next(p for p in participantes if p["alias"] == "Luis")
        self.assertEqual(luis["etiqueta"], "Luis · Mesa 903")
        self.assertEqual(luis["origen_tipo"], "mesa")
        self.assertEqual(luis["origen_etiqueta"], "Mesa 903")

        # La mesa queda bloqueada aunque no sea participante directa.
        listado = self.client.get("/api/mesas/").json()
        fila = next(m for m in listado if m["id"] == mesa["id"])
        self.assertTrue(fila["en_bolirana"])
        self.assertEqual(fila["bolirana_nombre"], "Bolirana Alias")

        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        self.assertTrue(cuenta["en_bolirana"])
        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(cierre.status_code, 409, cierre.text)

        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 1}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]

        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "perdedores": [luis["id"]]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        self.assertFalse(cuenta["en_bolirana"])
        self.assertEqual(cuenta["pedidos"], [])
        cargos = self.cargos_de_cuenta(cuenta)
        self.assertEqual(len(cargos), 1)
        self.assertEqual(cargos[0]["alias"], "Luis")
        self.assertAlmostEqual(cargos[0]["subtotal"], total, places=2)
        self.assertEqual(
            cargos[0]["producto_nombre"],
            f"Bolirana #{bolirana['id']} · Luis",
        )
        self.assertEqual(cargos[0]["detalle"], "Ronda completa: 1 Refresco")

        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02c_partida_por_equipos_reparte_y_carga_por_integrante(self):
        """El total se reparte entre equipos y luego entre sus integrantes."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(904)
        self.ocupar_mesa(mesa["id"])
        individual = self.client.post(
            "/api/mesas/individual", json={"nombre": "Cliente Equipos"}
        ).json()
        pedido_individual = self.client.post(
            "/api/pedidos/",
            json={
                "mesa_id": individual["id"],
                "usuario_id": 1,
                "items": [
                    {"producto_id": self.hamburguesa["id"], "cantidad": 2}
                ],
            },
        )
        self.assertEqual(pedido_individual.status_code, 201, pedido_individual.text)
        plazas = self.client.post(
            "/api/mesas/barra", json={"numero": 96, "capacidad": 2}
        ).json()
        self.ocupar_mesa(plazas[0]["id"])
        bolirana = self.crear_bolirana("Bolirana Equipos")

        # Un solo equipo no es una partida por equipos válida.
        invalida = self.client.post(
            f"/api/boliranas/{bolirana['id']}/iniciar",
            json={
                "usuario_id": 1,
                "modalidad": "equipos",
                "participantes": [
                    {"tipo": "mesa", "mesa_id": mesa["id"], "equipo": "Rojos"},
                    {"tipo": "alias", "alias": "Solo", "equipo": "Rojos"},
                ],
            },
        )
        self.assertEqual(invalida.status_code, 422, invalida.text)

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {"tipo": "mesa", "mesa_id": mesa["id"], "equipo": "Rojos"},
                {
                    "tipo": "alias",
                    "alias": "Ana",
                    "origen_tipo": "individual",
                    "origen_mesa_id": individual["id"],
                    "equipo": "Azules",
                },
                {
                    "tipo": "alias",
                    "alias": "Beto",
                    "origen_tipo": "barra",
                    "origen_barra_numero": 96,
                    "equipo": "Azules",
                },
                {"tipo": "barra", "barra_numero": 96, "equipo": "Azules"},
            ],
            modalidad="equipos",
        )
        self.assertEqual(partida["partida"]["modalidad"], "equipos")
        participantes = partida["partida"]["participantes"]
        ana = next(p for p in participantes if p["alias"] == "Ana")
        barra_participante = next(
            p for p in participantes if p["tipo"] == "barra"
        )
        self.assertEqual(
            ana["etiqueta"], "Ana · Individual — Cliente Equipos"
        )
        self.assertEqual(ana["origen_tipo"], "individual")
        self.assertEqual(ana["equipo"], "Azules")
        self.assertEqual(barra_participante["equipo"], "Azules")

        # Los candados alcanzan la cuenta individual y la barra.
        cuenta_individual = self.client.get(
            f"/api/cuentas/mesa/{individual['id']}"
        ).json()
        self.assertTrue(cuenta_individual["en_bolirana"])
        cierre_individual = self.client.post(
            f"/api/cuentas/mesa/{individual['id']}/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(
            cierre_individual.status_code, 409, cierre_individual.text
        )
        cuenta_barra = self.client.get("/api/cuentas/barra/96").json()
        self.assertTrue(cuenta_barra["en_bolirana"])

        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 2}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]

        # El equipo perdedor tiene 3 integrantes.
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "equipos_perdedores": ["Azules"]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)
        self.assertEqual(liquidar.json()["estado"], "disponible")

        base = round(total / 3, 2)
        ultimo = round(total - base * 2, 2)

        cuenta_individual = self.client.get(
            f"/api/cuentas/mesa/{individual['id']}"
        ).json()
        self.assertFalse(cuenta_individual["en_bolirana"])
        # El pedido normal sigue en la Cuenta General; el cargo de Bolirana
        # vive en la Cuenta de Cliente del individuo.
        self.assertEqual(len(cuenta_individual["pedidos"]), 1)
        self.assertAlmostEqual(
            cuenta_individual["total_general"],
            round(self.hamburguesa["precio"] * 2, 2),
            places=2,
        )
        cargos_individual = self.cargos_de_cuenta(cuenta_individual)
        self.assertEqual(len(cargos_individual), 1)
        # El jugador vinculado conserva su alias como Cuenta de Cliente.
        self.assertEqual(cargos_individual[0]["alias"], "Ana")
        self.assertEqual(
            cargos_individual[0]["producto_nombre"],
            f"Bolirana #{bolirana['id']} · Ana (Azules)",
        )
        self.assertAlmostEqual(
            cargos_individual[0]["subtotal"], base, places=2
        )
        self.assertEqual(
            cargos_individual[0]["detalle"],
            "1/3 de: 2 Refresco",
        )

        cuenta_barra = self.client.get("/api/cuentas/barra/96").json()
        self.assertEqual(cuenta_barra["pedidos"], [])
        cargos_barra = self.cargos_de_cuenta(cuenta_barra)
        # La barra recibe el cargo directo y el de Beto, su jugador vinculado.
        self.assertEqual(len(cargos_barra), 2)
        por_alias = {c["alias"]: c for c in cargos_barra}
        self.assertEqual(set(por_alias), {"Beto", "Barra 96"})
        self.assertAlmostEqual(por_alias["Beto"]["subtotal"], base, places=2)
        self.assertAlmostEqual(
            por_alias["Barra 96"]["subtotal"], ultimo, places=2
        )
        self.assertAlmostEqual(
            sum(c["subtotal"] for c in cargos_barra),
            round(total - base, 2),
            places=2,
        )
        for cargo in cargos_barra:
            self.assertEqual(cargo["detalle"], "1/3 de: 2 Refresco")

        # El equipo ganador no recibe cargo.
        cuenta_mesa = self.client.get(
            f"/api/cuentas/mesa/{mesa['id']}"
        ).json()
        self.assertEqual(cuenta_mesa["pedidos"], [])
        self.assertEqual(cuenta_mesa["divisiones"], [])
        self.assertEqual(self.cargos_de_cuenta(cuenta_mesa), [])

        # Limpieza: cerrar las cuentas participantes.
        cierre_individual = self.client.post(
            f"/api/cuentas/mesa/{individual['id']}/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(
            cierre_individual.status_code, 200, cierre_individual.text
        )

        # El pedido normal y el cargo de Bolirana se cobran juntos, pero cada
        # uno conserva su ticket: Cuenta General y Cuenta de Cliente.
        tickets = self.client.get("/api/caja/tickets").json()["tickets"]
        tickets_individual = [
            t
            for t in tickets
            if t["mesa"] == "Individual"
            and t["alias"] in {"Cliente Equipos", "Ana"}
        ]
        self.assertEqual(len(tickets_individual), 2)
        for ticket in tickets_individual:
            self.assertEqual(ticket["mesa"], "Individual")
            self.assertEqual(ticket["forma_pago"], "efectivo")
        ticket_productos = next(
            t
            for t in tickets_individual
            if any(i["nombre"] == "Hamburguesa" for i in t["items"])
        )
        ticket_cargo = next(
            t
            for t in tickets_individual
            if any(i["es_cargo"] for i in t["items"])
        )
        hamburguesa_item = next(
            i for i in ticket_productos["items"] if i["nombre"] == "Hamburguesa"
        )
        self.assertEqual(hamburguesa_item["cantidad"], 2)
        self.assertAlmostEqual(
            hamburguesa_item["subtotal"],
            self.hamburguesa["precio"] * 2,
            places=2,
        )
        self.assertAlmostEqual(
            ticket_productos["total"],
            round(self.hamburguesa["precio"] * 2, 2),
            places=2,
        )
        cargo_ticket = next(
            i for i in ticket_cargo["items"] if i["es_cargo"]
        )
        self.assertEqual(
            cargo_ticket["nombre"],
            f"Bolirana #{bolirana['id']} · Ana (Azules)",
        )
        self.assertEqual(
            cargo_ticket["detalle"],
            "1/3 de: 2 Refresco",
        )
        self.assertAlmostEqual(cargo_ticket["subtotal"], base, places=2)
        self.assertAlmostEqual(ticket_cargo["total"], base, places=2)
        self.assertAlmostEqual(
            sum(t["total"] for t in tickets_individual),
            round(self.hamburguesa["precio"] * 2 + base, 2),
            places=2,
        )

        cierre_barra = self.client.post(
            "/api/cuentas/barra/96/cerrar",
            params={"forma_pago": "efectivo", "liberar_barra": "true"},
        )
        self.assertEqual(cierre_barra.status_code, 200, cierre_barra.text)
        cierre_mesa = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre_mesa.status_code, 200, cierre_mesa.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02d_alias_vinculado_a_barra_carga_en_su_cuenta(self):
        """Un alias vinculado a una barra bloquea y cobra la barra completa."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        plazas = self.client.post(
            "/api/mesas/barra", json={"numero": 97, "capacidad": 1}
        ).json()
        self.ocupar_mesa(plazas[0]["id"])
        bolirana = self.crear_bolirana("Bolirana Alias Barra")

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {
                    "tipo": "alias",
                    "alias": "Marta",
                    "origen_tipo": "barra",
                    "origen_barra_numero": 97,
                },
                {
                    "tipo": "alias",
                    "alias": "Nico",
                    "origen_tipo": "barra",
                    "origen_barra_numero": 97,
                },
            ],
        )
        participantes = partida["partida"]["participantes"]
        marta = next(p for p in participantes if p["alias"] == "Marta")
        self.assertEqual(marta["etiqueta"], "Marta · Barra 97")
        self.assertEqual(marta["origen_tipo"], "barra")
        self.assertEqual(marta["origen_barra_numero"], 97)

        listado = self.client.get("/api/mesas/").json()
        tarjeta = next(
            m for m in listado if m["tipo"] == "barra" and m["numero"] == 97
        )
        self.assertTrue(tarjeta["en_bolirana"])
        self.assertEqual(tarjeta["bolirana_nombre"], "Bolirana Alias Barra")

        cuenta = self.client.get("/api/cuentas/barra/97").json()
        self.assertTrue(cuenta["en_bolirana"])
        cierre = self.client.post(
            "/api/cuentas/barra/97/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(cierre.status_code, 409, cierre.text)

        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 1}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]

        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "perdedores": [marta["id"]]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta = self.client.get("/api/cuentas/barra/97").json()
        self.assertFalse(cuenta["en_bolirana"])
        self.assertEqual(cuenta["pedidos"], [])
        cargos = self.cargos_de_cuenta(cuenta)
        self.assertEqual(len(cargos), 1)
        self.assertEqual(cargos[0]["alias"], "Marta")
        self.assertAlmostEqual(cargos[0]["subtotal"], total, places=2)
        self.assertEqual(
            cargos[0]["producto_nombre"],
            f"Bolirana #{bolirana['id']} · Marta",
        )
        self.assertEqual(cargos[0]["detalle"], "Ronda completa: 1 Refresco")

        cierre = self.client.post(
            "/api/cuentas/barra/97/cerrar",
            params={"forma_pago": "efectivo", "liberar_barra": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02e_equipos_con_dos_perdedores_reparte_el_total_exacto(self):
        """Dos equipos perdedores reparten el total sin perder centavos."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa_uno = self.crear_mesa(905)
        mesa_dos = self.crear_mesa(906)
        self.ocupar_mesa(mesa_uno["id"])
        self.ocupar_mesa(mesa_dos["id"])
        bolirana = self.crear_bolirana("Bolirana Dos Equipos")

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {
                    "tipo": "mesa",
                    "mesa_id": mesa_uno["id"],
                    "equipo": "Equipo Uno",
                },
                {"tipo": "alias", "alias": "Jugador Uno", "origen_tipo": "mesa", "origen_mesa_id": mesa_uno["id"], "equipo": "Equipo Uno"},
                {
                    "tipo": "mesa",
                    "mesa_id": mesa_dos["id"],
                    "equipo": "Equipo Dos",
                },
                {"tipo": "alias", "alias": "Jugador Dos", "origen_tipo": "mesa", "origen_mesa_id": mesa_dos["id"], "equipo": "Equipo Dos"},
            ],
            modalidad="equipos",
        )
        participantes = partida["partida"]["participantes"]

        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 2}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]

        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={
                "usuario_id": 1,
                "equipos_perdedores": ["Equipo Uno", "Equipo Dos"],
            },
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta_uno = self.client.get(
            f"/api/cuentas/mesa/{mesa_uno['id']}"
        ).json()
        cuenta_dos = self.client.get(
            f"/api/cuentas/mesa/{mesa_dos['id']}"
        ).json()
        for cuenta in (cuenta_uno, cuenta_dos):
            self.assertEqual(cuenta["pedidos"], [])
            self.assertAlmostEqual(cuenta["total_general"], 0.0, places=2)
        cargos_mesas = self.cargos_de_cuenta(cuenta_uno) + self.cargos_de_cuenta(
            cuenta_dos
        )
        self.assertEqual(len(cargos_mesas), len(participantes))
        self.assertEqual(len(cargos_mesas), 4)

        montos = [c["subtotal"] for c in cargos_mesas]
        self.assertAlmostEqual(sum(montos), total, places=2)
        self.assertEqual(
            {c["alias"] for c in cargos_mesas},
            {"Mesa 905", "Jugador Uno", "Mesa 906", "Jugador Dos"},
        )
        for cargo in cargos_mesas:
            self.assertEqual(cargo["detalle"], "1/4 de: 2 Refresco")

        for mesa in (mesa_uno, mesa_dos):
            cierre = self.client.post(
                f"/api/cuentas/mesa/{mesa['id']}/cerrar",
                params={"forma_pago": "efectivo", "liberar_mesa": "true"},
            )
            self.assertEqual(cierre.status_code, 200, cierre.text)

        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02f_varios_jugadores_por_mesa_y_barra(self):
        """Varios alias comparten mesa/barra y se reparten en equipos."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(907)
        self.ocupar_mesa(mesa["id"])
        plazas = self.client.post(
            "/api/mesas/barra", json={"numero": 98, "capacidad": 1}
        ).json()
        self.ocupar_mesa(plazas[0]["id"])
        bolirana = self.crear_bolirana("Bolirana Varios Jugadores")

        # El mismo nombre en la misma mesa sí se rechaza.
        duplicado = self.client.post(
            f"/api/boliranas/{bolirana['id']}/iniciar",
            json={
                "usuario_id": 1,
                "modalidad": "equipos",
                "participantes": [
                    {
                        "tipo": "alias",
                        "alias": "Camilo",
                        "origen_tipo": "mesa",
                        "origen_mesa_id": mesa["id"],
                        "equipo": "Equipo A",
                    },
                    {
                        "tipo": "alias",
                        "alias": "Camilo",
                        "origen_tipo": "mesa",
                        "origen_mesa_id": mesa["id"],
                        "equipo": "Equipo B",
                    },
                ],
            },
        )
        self.assertEqual(duplicado.status_code, 400, duplicado.text)

        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {
                    "tipo": "alias",
                    "alias": "Camilo",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                    "equipo": "Equipo A",
                },
                {
                    "tipo": "alias",
                    "alias": "Andrés",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                    "equipo": "Equipo A",
                },
                {
                    "tipo": "alias",
                    "alias": "Laura",
                    "origen_tipo": "barra",
                    "origen_barra_numero": 98,
                    "equipo": "Equipo B",
                },
                {
                    "tipo": "alias",
                    "alias": "Marta",
                    "origen_tipo": "barra",
                    "origen_barra_numero": 98,
                    "equipo": "Equipo B",
                },
            ],
            modalidad="equipos",
        )
        self.assertEqual(
            [p["etiqueta"] for p in partida["partida"]["participantes"]],
            [
                "Camilo · Mesa 907",
                "Andrés · Mesa 907",
                "Laura · Barra 98",
                "Marta · Barra 98",
            ],
        )

        # La mesa y la barra quedan bloqueadas una sola vez para la partida.
        listado = self.client.get("/api/mesas/").json()
        fila_mesa = next(m for m in listado if m["id"] == mesa["id"])
        self.assertTrue(fila_mesa["en_bolirana"])
        self.assertEqual(
            fila_mesa["bolirana_nombre"], "Bolirana Varios Jugadores"
        )
        tarjeta_barra = next(
            m for m in listado if m["tipo"] == "barra" and m["numero"] == 98
        )
        self.assertTrue(tarjeta_barra["en_bolirana"])

        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 2}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]

        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "equipos_perdedores": ["Equipo A"]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        # Los dos integrantes del equipo perdedor cargan a la misma mesa,
        # cada uno en su propia Cuenta de Cliente.
        cuenta_mesa = self.client.get(
            f"/api/cuentas/mesa/{mesa['id']}"
        ).json()
        self.assertEqual(cuenta_mesa["pedidos"], [])
        cargos = self.cargos_de_cuenta(cuenta_mesa)
        self.assertEqual(len(cargos), 2)
        self.assertEqual({c["alias"] for c in cargos}, {"Camilo", "Andrés"})
        self.assertEqual(
            {c["producto_nombre"] for c in cargos},
            {
                f"Bolirana #{bolirana['id']} · Camilo (Equipo A)",
                f"Bolirana #{bolirana['id']} · Andrés (Equipo A)",
            },
        )
        self.assertAlmostEqual(
            sum(c["subtotal"] for c in cargos), total, places=2
        )
        base = round(total / 2, 2)
        self.assertAlmostEqual(cargos[0]["subtotal"], base, places=2)
        self.assertAlmostEqual(
            cargos[1]["subtotal"], round(total - base, 2), places=2
        )
        for cargo in cargos:
            self.assertEqual(cargo["detalle"], "½ de: 2 Refresco")

        # La barra ganadora no recibe cargos.
        cuenta_barra = self.client.get("/api/cuentas/barra/98").json()
        self.assertEqual(cuenta_barra["pedidos"], [])
        self.assertEqual(cuenta_barra["divisiones"], [])
        self.assertEqual(self.cargos_de_cuenta(cuenta_barra), [])

        cierre_mesa = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre_mesa.status_code, 200, cierre_mesa.text)

        # Cada perdedor conserva su ticket individual, con su fracción.
        tickets = self.client.get("/api/caja/tickets").json()["tickets"]
        tickets_mesa = [t for t in tickets if t["mesa"] == "Mesa 907"]
        self.assertEqual(len(tickets_mesa), 2)
        por_alias = {t["alias"]: t for t in tickets_mesa}
        self.assertEqual(set(por_alias), {"Camilo", "Andrés"})
        for ticket in tickets_mesa:
            self.assertEqual(len(ticket["items"]), 1)
            cargo_ticket = ticket["items"][0]
            self.assertTrue(cargo_ticket["es_cargo"])
            self.assertEqual(cargo_ticket["detalle"], "½ de: 2 Refresco")
            self.assertAlmostEqual(
                cargo_ticket["subtotal"], base, places=2
            )
        self.assertEqual(
            por_alias["Camilo"]["items"][0]["nombre"],
            f"Bolirana #{bolirana['id']} · Camilo (Equipo A)",
        )
        self.assertAlmostEqual(
            sum(t["total"] for t in tickets_mesa), total, places=2
        )
        cierre_barra = self.client.post(
            "/api/cuentas/barra/98/cerrar",
            params={"forma_pago": "efectivo", "liberar_barra": "true"},
        )
        self.assertEqual(cierre_barra.status_code, 200, cierre_barra.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02g_individual_solo_participa_una_vez(self):
        """Un cliente individual no puede repetirse ni directo ni como alias."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        individual = self.client.post(
            "/api/mesas/individual", json={"nombre": "Cliente Único"}
        ).json()
        bolirana = self.crear_bolirana("Bolirana Individual Único")

        repetido = self.client.post(
            f"/api/boliranas/{bolirana['id']}/iniciar",
            json={
                "usuario_id": 1,
                "participantes": [
                    {
                        "tipo": "alias",
                        "alias": "Uno",
                        "origen_tipo": "individual",
                        "origen_mesa_id": individual["id"],
                    },
                    {
                        "tipo": "alias",
                        "alias": "Dos",
                        "origen_tipo": "individual",
                        "origen_mesa_id": individual["id"],
                    },
                ],
            },
        )
        self.assertEqual(repetido.status_code, 400, repetido.text)

        directo = self.client.post(
            f"/api/boliranas/{bolirana['id']}/iniciar",
            json={
                "usuario_id": 1,
                "participantes": [
                    {"tipo": "mesa", "mesa_id": individual["id"]},
                    {
                        "tipo": "alias",
                        "alias": "Tres",
                        "origen_tipo": "individual",
                        "origen_mesa_id": individual["id"],
                    },
                ],
            },
        )
        self.assertEqual(directo.status_code, 400, directo.text)

        cierre = self.client.post(
            f"/api/cuentas/mesa/{individual['id']}/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02h_cargo_separa_cuenta_de_cliente_ya_pagada(self):
        """Si la cuenta del cliente ya pagó, el cargo abre una división nueva."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(908)
        self.ocupar_mesa(mesa["id"])

        # Pedido normal que permite crear la primera división.
        pedido = self.client.post(
            "/api/pedidos/",
            json={
                "mesa_id": mesa["id"],
                "usuario_id": 1,
                "items": [
                    {"producto_id": self.hamburguesa["id"], "cantidad": 1}
                ],
            },
        )
        self.assertEqual(pedido.status_code, 201, pedido.text)

        # Carlos y Pedro comparten una división pendiente; Carlos ya pagó.
        alias_carlos = self.client.post(
            "/api/cuentas/alias",
            json={"mesa_id": mesa["id"], "usuario_id": 1, "alias": "Carlos"},
        )
        self.assertEqual(alias_carlos.status_code, 201, alias_carlos.text)
        division_vieja = alias_carlos.json()
        alias_pedro = self.client.post(
            "/api/cuentas/alias",
            json={"mesa_id": mesa["id"], "usuario_id": 1, "alias": "Pedro"},
        )
        self.assertEqual(alias_pedro.status_code, 201, alias_pedro.text)
        self.assertEqual(alias_pedro.json()["id"], division_vieja["id"])
        carlos_viejo = next(
            p
            for p in alias_pedro.json()["participantes"]
            if p["alias"] == "Carlos"
        )
        pago = self.client.post(
            f"/api/cuentas/participante/{carlos_viejo['id']}/pagar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(pago.status_code, 200, pago.text)

        # La división sigue pendiente por Pedro, pero Carlos ya está pagado.
        divisiones = self.client.get(
            f"/api/cuentas/mesa/{mesa['id']}/divisiones"
        ).json()
        self.assertEqual(len(divisiones), 1)
        self.assertEqual(divisiones[0]["estado"], "pendiente")

        bolirana = self.crear_bolirana("Bolirana División Existente")
        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {
                    "tipo": "alias",
                    "alias": "Carlos",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
                {
                    "tipo": "alias",
                    "alias": "Pedro",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
            ],
        )
        carlos = next(
            p
            for p in partida["partida"]["participantes"]
            if p["alias"] == "Carlos"
        )
        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 1}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "perdedores": [carlos["id"]]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        # La hamburguesa sigue en la Cuenta General; el cargo no la infla.
        self.assertEqual(len(cuenta["pedidos"]), 1)
        self.assertAlmostEqual(
            cuenta["total_general"],
            self.hamburguesa["precio"],
            places=2,
        )
        # Dos divisiones: la vieja (Carlos pagado, Pedro pendiente) y una
        # nueva para el cargo porque la cuenta de Carlos ya estaba pagada.
        self.assertEqual(len(cuenta["divisiones"]), 2)
        nuevas = [
            d
            for d in cuenta["divisiones"]
            if d["id"] != division_vieja["id"]
        ]
        self.assertEqual(len(nuevas), 1)
        cargos = self.cargos_de_cuenta(cuenta)
        self.assertEqual(len(cargos), 1)
        self.assertEqual(cargos[0]["alias"], "Carlos")
        self.assertAlmostEqual(cargos[0]["subtotal"], total, places=2)
        self.assertEqual(cargos[0]["detalle"], "Ronda completa: 1 Refresco")

        # Al cobrar la cuenta se pagan la división vieja y la nueva.
        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)
        self.assertEqual(cierre.json()["total"], 0.0)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02i_cargo_se_suma_a_cuenta_de_cliente_existente(self):
        """Un cargo impago reutiliza la división y el alias ya existentes."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(910)
        self.ocupar_mesa(mesa["id"])
        pedido = self.client.post(
            "/api/pedidos/",
            json={
                "mesa_id": mesa["id"],
                "usuario_id": 1,
                "items": [
                    {"producto_id": self.hamburguesa["id"], "cantidad": 1}
                ],
            },
        )
        self.assertEqual(pedido.status_code, 201, pedido.text)

        alias = self.client.post(
            "/api/cuentas/alias",
            json={"mesa_id": mesa["id"], "usuario_id": 1, "alias": "Carlos"},
        )
        self.assertEqual(alias.status_code, 201, alias.text)
        division = alias.json()

        bolirana = self.crear_bolirana("Bolirana Cuenta Existente")
        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {
                    "tipo": "alias",
                    "alias": "Carlos",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
                {
                    "tipo": "alias",
                    "alias": "Pedro",
                    "origen_tipo": "mesa",
                    "origen_mesa_id": mesa["id"],
                },
            ],
        )
        carlos = next(
            p
            for p in partida["partida"]["participantes"]
            if p["alias"] == "Carlos"
        )
        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 1}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "perdedores": [carlos["id"]]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta = self.client.get(f"/api/cuentas/mesa/{mesa['id']}").json()
        # No se duplica la cuenta del cliente: sigue existiendo una división.
        self.assertEqual(len(cuenta["divisiones"]), 1)
        self.assertEqual(cuenta["divisiones"][0]["id"], division["id"])
        self.assertEqual(
            [p["alias"] for p in cuenta["divisiones"][0]["participantes"]],
            ["Carlos"],
        )
        cargos = self.cargos_de_cuenta(cuenta)
        self.assertEqual(len(cargos), 1)
        self.assertEqual(cargos[0]["alias"], "Carlos")
        self.assertAlmostEqual(cargos[0]["subtotal"], total, places=2)
        # La Cuenta General conserva solo la hamburguesa.
        self.assertEqual(len(cuenta["pedidos"]), 1)
        self.assertAlmostEqual(
            cuenta["total_general"],
            self.hamburguesa["precio"],
            places=2,
        )

        cierre = self.client.post(
            f"/api/cuentas/mesa/{mesa['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02j_cliente_individual_directo_recibe_cargo_en_su_cuenta(self):
        """Un cliente individual directo recibe el cargo en su Cuenta de Cliente."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        individual = self.client.post(
            "/api/mesas/individual",
            json={"nombre": "Cliente Directo Bolirana"},
        ).json()
        rival = self.crear_mesa(911)
        self.ocupar_mesa(rival["id"])
        pedido = self.client.post(
            "/api/pedidos/",
            json={
                "mesa_id": individual["id"],
                "usuario_id": 1,
                "items": [
                    {"producto_id": self.hamburguesa["id"], "cantidad": 1}
                ],
            },
        )
        self.assertEqual(pedido.status_code, 201, pedido.text)

        bolirana = self.crear_bolirana("Bolirana Individual Directo")
        partida = self.iniciar_partida(
            bolirana["id"],
            [
                {"tipo": "mesa", "mesa_id": individual["id"]},
                {"tipo": "mesa", "mesa_id": rival["id"]},
            ],
        )
        cliente = next(
            p
            for p in partida["partida"]["participantes"]
            if p["mesa_id"] == individual["id"]
        )
        carga = self.client.post(
            f"/api/boliranas/{bolirana['id']}/pedidos",
            json={
                "usuario_id": 1,
                "items": [{"producto_id": self.refresco["id"], "cantidad": 1}],
            },
        )
        self.assertEqual(carga.status_code, 200, carga.text)
        total = carga.json()["partida"]["total_bebidas"]
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "perdedores": [cliente["id"]]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)

        cuenta = self.client.get(
            f"/api/cuentas/mesa/{individual['id']}"
        ).json()
        self.assertEqual(cuenta["mesa_tipo"], "individual")
        self.assertEqual(len(cuenta["pedidos"]), 1)
        self.assertAlmostEqual(
            cuenta["total_general"],
            self.hamburguesa["precio"],
            places=2,
        )
        cargos = self.cargos_de_cuenta(cuenta)
        self.assertEqual(len(cargos), 1)
        self.assertEqual(cargos[0]["alias"], "Cliente Directo Bolirana")
        self.assertEqual(
            cargos[0]["producto_nombre"], f"Bolirana #{bolirana['id']}"
        )
        self.assertAlmostEqual(cargos[0]["subtotal"], total, places=2)
        self.assertEqual(cargos[0]["detalle"], "Ronda completa: 1 Refresco")

        cierre = self.client.post(
            f"/api/cuentas/mesa/{individual['id']}/cerrar",
            params={"forma_pago": "efectivo"},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)

        tickets = self.client.get("/api/caja/tickets").json()["tickets"]
        tickets_cliente = [
            t
            for t in tickets
            if t["mesa"] == "Individual"
            and t["alias"] == "Cliente Directo Bolirana"
        ]
        self.assertEqual(len(tickets_cliente), 2)
        cargo_ticket = next(
            t for t in tickets_cliente if any(i["es_cargo"] for i in t["items"])
        )
        self.assertAlmostEqual(cargo_ticket["total"], total, places=2)
        self.assertEqual(
            cargo_ticket["items"][0]["nombre"], f"Bolirana #{bolirana['id']}"
        )

        cierre_rival = self.client.post(
            f"/api/cuentas/mesa/{rival['id']}/cerrar",
            params={"forma_pago": "efectivo", "liberar_mesa": "true"},
        )
        self.assertEqual(cierre_rival.status_code, 200, cierre_rival.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_02k_configuracion_anterior_recuerda_participantes_y_equipos(self):
        """La última partida finalizada alimenta la reutilización con un clic."""
        self.client.put(
            "/api/configuracion/modulos",
            json={"usuario_id": 1, "modulo_bolirana": True},
        )
        mesa = self.crear_mesa(921)
        self.ocupar_mesa(mesa["id"])
        bolirana = self.crear_bolirana("Bolirana Memoria")

        # Sin partidas finalizadas no hay configuración anterior.
        inicial = self.client.get(
            f"/api/boliranas/{bolirana['id']}/configuracion-anterior"
        )
        self.assertEqual(inicial.status_code, 200, inicial.text)
        self.assertFalse(inicial.json()["disponible"])

        participantes = [
            {"tipo": "mesa", "mesa_id": mesa["id"], "equipo": "Equipo A"},
            {
                "tipo": "alias",
                "alias": "Memoria Jugador",
                "origen_tipo": "mesa",
                "origen_mesa_id": mesa["id"],
                "equipo": "Equipo B",
            },
        ]
        partida = self.iniciar_partida(
            bolirana["id"], participantes, modalidad="equipos"
        )

        # Sin bebidas el perdedor queda sin consumo y no crea división.
        liquidar = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "equipos_perdedores": ["Equipo B"]},
        )
        self.assertEqual(liquidar.status_code, 200, liquidar.text)
        self.assertEqual(liquidar.json()["estado"], "disponible")

        memoria = self.client.get(
            f"/api/boliranas/{bolirana['id']}/configuracion-anterior"
        ).json()
        self.assertTrue(memoria["disponible"])
        self.assertEqual(memoria["partida_id"], partida["partida"]["id"])
        self.assertEqual(memoria["modalidad"], "equipos")
        self.assertEqual(memoria["equipos"], ["Equipo A", "Equipo B"])
        self.assertEqual(len(memoria["participantes"]), 2)
        self.assertTrue(all(p["disponible"] for p in memoria["participantes"]))

        jugador = next(
            p for p in memoria["participantes"] if p["tipo"] == "alias"
        )
        self.assertEqual(jugador["alias"], "Memoria Jugador")
        self.assertEqual(jugador["origen_tipo"], "mesa")
        self.assertEqual(jugador["origen_mesa_id"], mesa["id"])
        self.assertEqual(jugador["equipo"], "Equipo B")
        self.assertIn("Mesa 921", jugador["etiqueta"])

        # Si la cuenta se libera, la memoria sigue existiendo pero avisa que
        # sus participantes no están disponibles ahora.
        liberar = self.client.post(f"/api/mesas/{mesa['id']}/liberar")
        self.assertEqual(liberar.status_code, 200, liberar.text)
        memoria_libre = self.client.get(
            f"/api/boliranas/{bolirana['id']}/configuracion-anterior"
        ).json()
        self.assertTrue(memoria_libre["disponible"])
        self.assertTrue(
            all(not p["disponible"] for p in memoria_libre["participantes"])
        )
        self.assertTrue(
            any(
                "libre" in (p["motivo"] or "")
                for p in memoria_libre["participantes"]
            )
        )

        # Al usarla en otra partida activa tampoco se ofrece reutilizar.
        self.ocupar_mesa(mesa["id"])
        self.iniciar_partida(
            bolirana["id"], participantes, modalidad="equipos"
        )
        memoria_activa = self.client.get(
            f"/api/boliranas/{bolirana['id']}/configuracion-anterior"
        ).json()
        self.assertEqual(
            memoria_activa["partida_id"], partida["partida"]["id"]
        )
        self.assertTrue(
            all(not p["disponible"] for p in memoria_activa["participantes"])
        )
        self.assertTrue(
            any(
                "otra partida activa" in (p["motivo"] or "")
                for p in memoria_activa["participantes"]
            )
        )

        # Limpieza: finalizar la segunda partida y liberar la mesa.
        cierre = self.client.post(
            f"/api/boliranas/{bolirana['id']}/finalizar",
            json={"usuario_id": 1, "equipos_perdedores": ["Equipo B"]},
        )
        self.assertEqual(cierre.status_code, 200, cierre.text)
        liberar = self.client.post(f"/api/mesas/{mesa['id']}/liberar")
        self.assertEqual(liberar.status_code, 200, liberar.text)
        eliminada = self.client.delete(
            f"/api/boliranas/{bolirana['id']}", params={"usuario_id": 1}
        )
        self.assertEqual(eliminada.status_code, 200, eliminada.text)

    def test_03_bolirana_no_admin_no_administra(self):
        bartender = self.client.post(
            "/api/usuarios/",
            json={
                "alias": "BartenderOpera",
                "rol": "bartender",
                "password": CLAVE_PRUEBAS,
            },
        )
        self.assertEqual(bartender.status_code, 201, bartender.text)
        bartender_id = bartender.json()["id"]
        headers = cabecera_usuario(self.client, bartender_id)

        crear = self.client.post(
            "/api/boliranas/",
            headers=headers,
            json={"nombre": "Bolirana Bartender", "usuario_id": bartender_id},
        )
        self.assertEqual(crear.status_code, 403, crear.text)

    def test_04_cierre_turno_sin_pendientes(self):
        """Al final del flujo no quedan partidas activas de bolirana."""
        boliranas = self.client.get("/api/boliranas/").json()
        self.assertTrue(all(b["estado"] == "disponible" for b in boliranas))

        respuesta = self.client.post("/api/caja/cerrar", json={"observaciones": ""})
        if respuesta.status_code != 200:
            # Otras pruebas pueden dejar mesas ocupadas; lo que importa aquí
            # es que el cierre no esté bloqueado por Bolirana.
            self.assertNotIn("Bolirana", respuesta.json().get("detail", ""))


if __name__ == "__main__":
    unittest.main()
