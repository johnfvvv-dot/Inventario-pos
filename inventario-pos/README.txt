LA LECHUZA · INVENTARIO POS
===========================

Sistema de inventario y punto de venta La Lechuza para pequeños negocios
(bares, restaurantes y cafeterías). Integra en una sola aplicación nueve
módulos: Inventario, Mesas, Pedidos, Bolirana (activable), Reportes, Corte de
caja, Historial, Personalización y Usuarios. El nombre comercial y el logo se
configuran desde Personalización; el producto se llama Inventario POS.

Versión actual: 1.7.0 · Actualizado: 04/12/2026


REQUISITOS
----------
- Python 3.10 o superior
- Node.js 18 o superior (incluye npm)
- Git (opcional)


INSTALACIÓN Y EJECUCIÓN
-----------------------
1) Backend (Windows PowerShell):

   cd backend
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   uvicorn app.main:app --host 0.0.0.0 --port 8000

   En Linux o macOS:

   cd backend
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   uvicorn app.main:app --host 0.0.0.0 --port 8000

2) Frontend (en otra terminal):

   cd frontend
   npm install
   npm start

   También se puede usar yarn install / yarn start.


ACCESO
------
- Aplicación:    http://localhost:3000
- API:           http://localhost:8000
- Documentación: http://localhost:8000/docs
- Salud:         http://localhost:8000/health

La base de datos se crea automáticamente:
- SQLite local: backend/data/inventario.db
- Producción:   Neon PostgreSQL (modo híbrido)


USUARIO INICIAL
---------------
Usuario: Admin
Clave:   1234

Cambia la clave desde Usuarios > Cambiar clave al empezar a usar el sistema
en producción. Los usuarios nuevos también nacen con la clave 1234.


MÓDULOS Y COLORES
-----------------
La Lechuza usa nueve módulos con tarjetas blancas y una pestaña de color por
módulo:

- Inventario        emerald-500  Productos, categorías y stock.
- Mesas             cyan-500     Mesas, barras y clientes individuales.
- Pedidos           blue-500     Carrito, Para llevar y cobro.
- Bolirana          orange-500   Partidas, equipos, bebidas y cargos (activable).
- Reportes          indigo-500   KPIs, gráficos y exportación CSV.
- Corte de caja     amber-500    Turnos, tickets y cierre.
- Historial         violet-500   Ventas y exportación CSV.
- Personalización   pink-500     Nombre, logo e interruptor de Bolirana.
- Usuarios          sky-600      Roles y permisos por usuario.


ROLES
-----
- Administrador (admin):
  Acceso total. Configura Personalización, activa Bolirana, administra
  inventario, usuarios, permisos, reportes e historial.

- Bartender:
  Inventario en solo lectura (puede ingresar stock si el Administrador le
  habilita el permiso), Mesas, Pedidos, Para llevar, clientes individuales,
  Bolirana (si está activa) y Corte de caja. No accede a Reportes, Historial,
  Personalización ni Usuarios. Puede editar cantidades solo con el permiso
  "Edición de pedidos".


FLUJOS PRINCIPALES
------------------
- Mesas y barras:
  Crear, ocupar, pedir, dividir la cuenta, transferir y cobrar. Una barra se
  muestra como "Barra N" y cada plaza conserva su cuenta.

- Para llevar:
  Venta de mostrador sin ocupar mesa. Se elige "Para llevar" en Pedidos, se
  puede asignar un alias con "Crear alias" (por defecto "Mostrador") y se cobra
  al instante con efectivo, tarjeta, transferencia, pago simple o pago mixto.
  El ticket y el historial conservan el nombre del cliente o "Mostrador".

- Clientes individuales:
  Se crean desde el panel "CREAR CLIENTE INDIVIDUAL" de Mesas (borde superior
  punteado) y sus tarjetas aparecen en la cuadrícula después de las Barras.
  Tienen cuenta propia y pueden participar en Bolirana. Al quedar saldados se
  archivan, el modal de Cuenta se cierra y desaparecen de la operación diaria,
  pero su historial se conserva y los pedidos cobrados quedan en un único
  ticket.

- Bolirana:
  Módulo opcional. Administrador y Bartender pueden operar partidas; solo el
  Administrador crea/elimina boliranas y cambia el interruptor. Partidas
  directas o por equipos cruzados (integrantes de distintas mesas, barras,
  individuales y alias). Los aliases siempre se vinculan a una cuenta de origen;
  no existen jugadores libres. Las bebidas descuentan stock y al finalizar el
  total se reparte de forma equitativa entre los equipos perdedores y sus
  integrantes, con un cargo por integrante en su Cuenta de Cliente (máquina,
  equipo, fracción y bebidas). Si el perdedor no tiene división, se crea
  automáticamente con la estructura de "Dividir Cuenta"; el cargo nunca se suma
  a la Cuenta General. Cada cargo se muestra como
  "Bolirana #1 · Fabio (Equipo B)" y "½ de: ..." y conserva su propio ticket al
  cobrar. La tarjeta de una cuenta en partida muestra "Bolirana X" con candado
  y no se puede cobrar, dividir, transferir ni liberar hasta liquidar; tampoco
  se inicia otra ronda. Desde la 1.6.5 el modal de inicio recuerda la última
  partida finalizada y permite reutilizarla con vista previa por equipos y
  "Jugador → Mesa/Barra/Individual"; se puede quitar con [X], agregar jugadores
  y cambiar equipos sin borrar alias, mesas, divisiones, consumos ni historial.

- Tickets:
  Un comprobante por Cuenta General y uno por cada Cuenta de Cliente cobrada,
  con productos agrupados, cargos de Bolirana agrupados por partida, un único
  total y una única forma de pago (o desglose mixto). Se pueden
  imprimir/guardar como PDF o descargar como PNG.

- Corte de caja e historial:
  Apertura/cierre de turno por forma de pago, historial de turnos, filtros por
  fecha, mesa/barra, producto y pago, y exportación CSV. Las ventas con pago
  mixto muestran un badge "mixto" con tooltip en el Historial y el desglose
  completo de métodos/montos en los tickets. Los cargos de Bolirana se muestran
  compactos ("Bolirana #1 | Fabio | Equipo B" y "½ Consumo: ...") y el detalle
  original completo queda en un tooltip y un desplegable.


REGLAS DE PROTECCIÓN
--------------------
1. El stock se descuenta una sola vez por venta. Los cargos de Bolirana no
   vuelven a descontar stock ni crean una segunda venta.
2. Caja e historial cuadran: los tickets consolidados solo agrupan visualmente;
   no duplican ingresos ni unidades vendidas.
3. Los pedidos cerrados no se editan ni eliminan desde la operación normal. Las
   etiquetas históricas conservan "Mesa N" o "Barra N" aunque se elimine el
   lugar.
4. Todo participante de Bolirana proviene de una mesa, barra o cliente
   individual. No se permiten jugadores libres.
5. Una cuenta en partida activa no se cobra, divide, transfiere ni libera; el
   turno no cierra con partidas activas o cargos pendientes.
6. Antes de publicar: 31 pruebas de backend, npx tsc --noEmit y build de
   producción sin errores.


NOTAS
-----
- El ejecutable de Windows es dist/InventarioPOS.exe.
- Para compilar el ejecutable: scripts\build_exe.bat
- Para compilar el APK: scripts\build_apk.bat
- Para publicar el frontend: scripts\build_pages.ps1 -Deploy
- Más detalles en README.md, CONTEXT.md y EXECUTION_GUIDE.md.
