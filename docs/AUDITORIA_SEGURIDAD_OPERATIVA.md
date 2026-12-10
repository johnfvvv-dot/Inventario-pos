# Auditoría de seguridad funcional y operativa — Inventario POS

**Fecha:** 04/12/2026

**Versión de trabajo:** 1.7.0 (cambios locales sin publicar)

**Alcance:** Inventario, Mesas, Barras, Pedidos, Cuentas, Divisiones, Usuarios, Historial, Reportes, Corte de Caja, Corte de Turno y Bolirana.

**Método:** revisión de código backend/frontend, validación de endpoints, pruebas de integración y build de producción.

---

## 1. Resumen ejecutivo

Se implementaron y validaron las dos reglas solicitadas:

1. **Eliminación ordenada de mesas y barras:** solo puede eliminarse la mesa o barra con la numeración más alta de su tipo. El backend es la fuente de verdad y el frontend muestra el aviso antes de confirmar. Los clientes individuales quedan fuera de la regla porque se archivan, no se eliminan físicamente.
2. **Permiso “Mostrar información de ganancias” para Bartender:** desactivado por defecto, administrable desde Usuarios y validado en el backend. Sin permiso, el Bartender no recibe ganancias ni precios de compra; el Administrador siempre ve la información financiera.

**Resultado de validación:** 37/37 pruebas de backend, `tsc --noEmit` sin errores y build de producción correcto (`main.379e07ea.js`).

**Conclusión:** las reglas operativas quedaron implementadas y cubiertas por pruebas. Sin embargo, la API **no tiene autenticación de sesión**: la identidad viaja en la cabecera `X-Usuario-Id`, que un cliente malicioso puede falsificar. Por tanto, los permisos nuevos son una defensa operativa y de interfaz, **no una frontera de seguridad definitiva**. Antes de publicar deben atenderse como mínimo los hallazgos H-01 y H-02; H-03 quedó validado en PostgreSQL 18 local.

> **Actualización 08/12/2026:** la sección 12 reemplaza esta conclusión. El Bloque 3 incorporó sesión de servidor con token Bearer, identidad derivada de la sesión (H-01/H-10), auditoría (H-07), bloqueo de login y cambio obligatorio de la clave inicial (H-09). H-02 sigue pendiente.

---

## 2. Reglas implementadas

### 2.1. Eliminación ordenada de mesas y barras

**Comportamiento**

- Solo se permite eliminar la mesa con el número más alto entre las mesas, o la barra con el número más alto entre las barras.
- Si se intenta eliminar una mesa o barra intermedia, se muestra el mensaje exacto:

  > No es posible eliminar esta mesa/barra.
  >
  > Las mesas y barras deben eliminarse de la numeración más alta hacia la más baja.
  >
  > Por favor elimine primero la última mesa/barra creada.

- El aviso tiene un único botón **Aceptar** (`ConfirmModal` con `ocultarCancelar`). La “X” de cierre sigue disponible como cierre estándar del modal.
- Al eliminar la última, la anterior pasa a ser la máxima y puede eliminarse a continuación.
- Las barras se comparan por grupo (`numero // 100`), no por la posición interna de cada plaza.
- Los clientes individuales se archivan y no están sujetos a la regla.

**Backend**

- `backend/app/routes/mesas.py`: constante `MENSAJE_ELIMINACION_ORDENADA` y validación en `eliminar_mesa`.
- La validación se ejecuta antes de borrar y devuelve `400` con el mensaje exacto.
- Se conserva el historial: los pedidos pasan a `mesa_id = NULL` y guardan `mesa_numero_historico` / `mesa_etiqueta_historica`.

**Frontend**

- `frontend/src/pages/MesasPage.tsx`: `esUltimaEnSuTipo`, `solicitarEliminar`, aviso informativo y manejo del rechazo del backend si la pantalla quedó desactualizada.
- `frontend/src/components/ConfirmModal.tsx`: nueva prop `ocultarCancelar`.
- `frontend/src/App.css`: `white-space: pre-line` para conservar los párrafos del mensaje.

**Pruebas**

- `test_01_eliminacion_ordenada_mesas`
- `test_02_eliminacion_ordenada_barras`

Ambas crean numeraciones libres por encima de las existentes para no depender del orden de otras pruebas.

### 2.2. Permiso “Mostrar información de ganancias”

**Modelo y migración**

- `Usuario.mostrar_ganancias`: entero, `nullable=False`, `default=0`.
- La migración ligera de arranque agrega la columna en bases existentes (SQLite y PostgreSQL).
- Los usuarios nuevos nacen con el permiso apagado.
- El Administrador no depende del campo: `puede_ver_ganancias` siempre le concede acceso.

**Backend**

- `backend/app/permisos.py`:
  - `id_solicitante`: lee `X-Usuario-Id`.
  - `puede_ver_ganancias`: Administrador activo o Bartender activo con `mostrar_ganancias`.
  - `exigir_admin`: rechaza con `403` a quien no sea Administrador activo.
  - `exigir_ingreso_stock`: Administrador o Bartender con `ingreso_stock`.
- `backend/app/routes/caja.py`: oculta `ganancia` (`null`) en:
  - `/turno-actual`
  - `/turno-ayer`
  - `/turnos`
  - `/resumen`
  - `/ventas-por-dia`
  - `/cerrar`
  - apertura de turno
- `backend/app/routes/inventario.py`: oculta `precio_compra` (`null`) en el listado y en respuestas de ajuste de stock cuando no hay permiso.
- `backend/app/routes/usuarios.py`: expone y actualiza `mostrar_ganancias`.
- Guardas adicionales de Administrador en mutaciones de inventario, categorías, usuarios y configuración.
- El Bartender con `ingreso_stock` solo puede **sumar** stock; descontar sigue siendo exclusivo del Administrador.

**Frontend**

- `frontend/src/pages/UsuariosPage.tsx`: columna **Ganancias**, toggle por Bartender y referencia visible en el bloque “Permisos por rol”.
- `frontend/src/pages/CorteCajaPage.tsx`: oculta el KPI de ganancia del turno, el KPI del resumen y la columna del historial de turnos. Si el permiso cambia en caliente, recarga turno y resumen.
- `frontend/src/layouts/BartenderLayout.tsx`: refresca el permiso cada 5 segundos y al volver a la ventana; lo propaga por contexto.
- `frontend/src/layouts/AdminLayout.tsx`: el Administrador siempre recibe `mostrarGananciasHabilitado: true`.
- `frontend/src/services/api.ts`: envía `X-Usuario-Id` en todas las peticiones y tipa el nuevo permiso.
- `frontend/src/types/turno.ts` y `CorteCajaPage`: `ganancia` opcional/nullable.

**Compatibilidad**

- **Historial:** no muestra costo ni ganancia; sigue funcionando igual. El Bartender no tiene ruta de Historial.
- **Reportes:** ruta solo de Administrador; además, los endpoints de caja ocultan la ganancia si la petición no tiene permiso.
- **Corte de caja y corte de turno:** totales, formas de pago, tickets y cierre siguen disponibles; solo se oculta la ganancia.
- **Bolirana:** no expone costo ni margen; los cargos son precios de venta.
- **Inventario:** el Bartender sigue viendo precio de venta y stock; el precio de compra queda en `null` sin permiso.

---

## 3. Matriz de acceso resultante

| Módulo / acción | Administrador | Bartender sin permiso | Bartender con `mostrar_ganancias` |
|---|---|---|---|
| Inventario: crear/editar/eliminar | Sí | No | No |
| Inventario: ver productos y stock | Sí | Sí | Sí |
| Inventario: ver `precio_compra` | Sí | No (`null`) | Sí en API; la UI no lo muestra porque el formulario es de Administrador |
| Inventario: ingresar stock | Sí | Solo si `ingreso_stock` | Solo si `ingreso_stock` |
| Inventario: descontar stock | Sí | No | No |
| Mesas/Barras: crear, ocupar, liberar, eliminar | Sí | Sí (con regla de numeración) | Sí (con regla de numeración) |
| Pedidos/Cuentas/Divisiones | Sí | Sí | Sí |
| Editar cantidades de pedidos | Sí | Solo si `editar_cantidades` | Solo si `editar_cantidades` |
| Usuarios: listar/crear/editar/clave/eliminar | Sí | No | No |
| Historial | Sí | No (ruta no disponible) | No (ruta no disponible) |
| Reportes | Sí | No (ruta no disponible) | No (ruta no disponible) |
| Corte de caja/turno: operar | Sí | Sí | Sí |
| Corte de caja/turno: ver ganancia | Sí | No | Sí |
| Configuración/Personalización | Sí | No | No |
| Bolirana: configurar | Sí | No | No |
| Bolirana: operar partidas | Sí | Sí | Sí |

---

## 4. Hallazgos de auditoría

### 4.1. Tabla resumen

| ID | Área | Hallazgo | Riesgo | Prioridad | Recomendación | Estado |
|---|---|---|---|---|---|---|
| H-01 | API / Autenticación | No hay sesión firmada en el servidor; el rol y el usuario se deducen de `X-Usuario-Id` o de parámetros enviados por el cliente. | Suplantación de Administrador, lectura de ganancias/costos, mutaciones no autorizadas. | **Crítica** | Implementar JWT o sesión firmada, validar identidad y rol en cada endpoint, rate limiting y auditoría. | Resuelto: sesión opaca con token Bearer, hash SHA-256 en BD y middleware global; `X-Usuario-Id` ya no autoriza |
| H-02 | API / CORS | `CORS_ORIGINS` por defecto es `*` y se habilita `allow_private_network`. | Cualquier sitio web puede llamar al backend local o público; con H-01, compromiso total. | **Alta** | Restringir orígenes a Cloudflare Pages y localhost/LAN explícitos; eliminar `*` en producción. | Mitigado parcialmente en código: sin `CORS_ORIGINS` solo se permite localhost/LAN; `allow_private_network` sigue activo |
| H-03 | Mesas/Barras / PostgreSQL | `divisiones.mesa_id` es `NOT NULL` y `participantes_bolirana.mesa_id`/`origen_mesa_id` referencian mesas sin `ON DELETE`. Al borrar una mesa con historial, PostgreSQL puede rechazar el `DELETE`. | Error 500 al eliminar la mesa/barra más alta con divisiones pagadas o Bolirana histórica; SQLite no lo detecta porque no aplica FKs por defecto. | **Alta** | Migrar `Division.mesa_id` a nullable y ponerlo en `NULL` antes de borrar; hacer lo mismo con las referencias históricas de Bolirana o guardar etiqueta histórica. Probar contra PostgreSQL. | Resuelto y validado en PostgreSQL 18 local; pendiente repetirlo en Neon |
| H-04 | Ganancias / Historial | La ganancia histórica se calcula con el `precio_compra` **actual** del producto. | Cambiar el costo de un producto reescribe la ganancia de ventas pasadas; reportes y cortes dejan de ser reproducibles. | **Alta** | Guardar `costo_unitario` en `PedidoItem` al momento de la venta y usar ese snapshot en todos los cálculos históricos. | Abierto |
| H-05 | Ganancias / Bolirana | Los cargos de Bolirana se cierran como pedidos sin `PedidoItem`; la ganancia solo suma líneas de producto. | La ganancia del turno/reporte omite los ingresos por Bolirana (se subestima). | **Media** | Incluir los pedidos de cargo con costo 0 o definir explícitamente que Bolirana no forma parte de la ganancia. | Abierto |
| H-06 | Mesas/Barras / Numeración | Crear una barra cuyas posiciones (`numero * 100 + posición`) choquen con mesas existentes puede provocar un `IntegrityError` no controlado. | Error 500 al crear la barra; numeración inconsistente. | **Media** | Validar todas las posiciones generadas antes de insertar y devolver `400` con un mensaje claro. | Abierto |
| H-07 | Auditoría / Trazabilidad | No hay registro de cambios sensibles: permisos, precios, eliminaciones, pagos y cierres. | Sin evidencia para investigar abusos o errores; difícil conciliar caja. | **Media** | Tabla de auditoría con usuario, acción, entidad, valores anteriores/nuevos y fecha. | Resuelto: tabla `auditoria` y eventos en usuarios, configuración, inventario, categorías, mesas, pedidos, cuentas, caja y Bolirana |
| H-08 | Exportaciones CSV | Los CSV de Historial y Reportes no neutralizan fórmulas de hoja de cálculo. | Un nombre de producto/cliente que empiece por `=`, `+`, `-` o `@` puede ejecutar una fórmula al abrir el archivo en Excel. | **Media** | Anteponer `'` a celdas que empiecen por esos caracteres y agregar prueba. | Abierto |
| H-09 | Login | No hay límite de intentos, bloqueo temporal ni rate limiting; la clave inicial es `1234`. | Fuerza bruta o acceso con credenciales por defecto. | **Media** | Rate limiting, bloqueo progresivo, obligar cambio de clave inicial y registrar intentos fallidos. | Resuelto: bloqueo tras 5 intentos/15 min, auditoría y cambio obligatorio de la clave inicial |
| H-10 | Pedidos / Identidad | `usuario_id` viaja en query/body y se usa para autorizar `editar_cantidades` y atribuir cierres. | Un Bartender puede enviar el id de un Administrador y saltarse la restricción de cantidades o atribuir ventas a otro. | **Media** | Derivar el usuario de la sesión y no confiar en ids enviados por el cliente para autorización. | Resuelto: identidad, rol y permisos se derivan de la sesión; los ids del cliente se ignoran para autorizar |
| H-11 | Mesas/Barras / Concurrencia | Dos eliminaciones simultáneas de la misma mesa/barra pueden competir entre la validación y el borrado. | Un usuario recibe un error confuso; riesgo bajo de corrupción. | **Baja** | Bloquear la fila o serializar la operación con transacción y `SELECT ... FOR UPDATE`. | Aceptado / pendiente |
| H-12 | Mesas/Barras / Rol | El Bartender puede crear y eliminar mesas/barras (comportamiento existente). | Puede eliminar la mesa más alta por error operativo. | **Baja** | Decidir si la gestión de mesas debe ser solo de Administrador; si sí, añadir guarda y ocultar botones. | Decisión pendiente |
| H-13 | Superficie expuesta | `/docs` y mensajes de error detallados quedan accesibles en producción. | Divulgación de estructura interna y rutas. | **Baja** | Deshabilitar `/docs` en producción o protegerlo; unificar errores 500. | Abierto |
| H-14 | Operación / Datos | No se verificó un plan de respaldo/restauración de Neon. | Pérdida de datos ante un incidente. | **Baja** | Programar copias, probar restauración y documentar el procedimiento. | Abierto |
| H-15 | Historial / Reportes | Las pantallas de Historial y Reportes se ocultan en el frontend, pero los endpoints de lectura compartidos (`/api/caja/historial`, `/api/caja/anios-ventas`, `/api/caja/ventas-por-dia` y `/api/caja/turno-ayer`) no exigen Administrador. | Un Bartender podría consultar ventas y movimientos (sin ganancia) llamando la API directamente. | **Media** | Añadir `exigir_admin` a los endpoints usados solo por esas pantallas; mantener `/api/caja/resumen` para Corte de Caja con la ganancia oculta o separar un endpoint de reportes. | Abierto |

### 4.2. Detalle de los hallazgos prioritarios

#### H-01. La API no autentica la sesión

El login valida usuario y clave y devuelve el usuario, pero no emite un token. El frontend guarda ese objeto en `localStorage` y envía `X-Usuario-Id`. El backend usa esa cabecera para `puede_ver_ganancias`, `exigir_admin` y `exigir_ingreso_stock`.

**Riesgo:** un cliente puede cambiar la cabecera por el id de un Administrador y obtener acceso a todas las operaciones. Las guardas nuevas elevan el costo de un error operativo, pero no impiden un ataque dirigido.

**Recomendación:** implementar sesiones firmadas (JWT con expiración o cookie `HttpOnly` + CSRF) y validar el usuario en el servidor. Mientras no exista, no considerar el permiso de ganancias como un control de seguridad frente a un usuario malicioso.

#### H-02. CORS abierto y acceso a red privada

`app/main.py` usa `CORS_ORIGINS` con valor por defecto `*` y responde `Access-Control-Allow-Private-Network: true`. Esto es necesario para el modo híbrido (Pages → localhost), pero deja la API disponible para cualquier origen.

**Riesgo:** una página maliciosa abierta por el operador puede llamar al backend local, leer inventario o ejecutar mutaciones si conoce la URL.

**Recomendación:** definir en producción `CORS_ORIGINS` con el dominio exacto de Cloudflare Pages y, si se usa el modo local, los orígenes locales permitidos. Revisar si `allow_private_network` debe quedar limitado a esos orígenes.

#### H-03. Claves foráneas históricas al eliminar mesas/barras

**Estado:** resuelto en código y probado en SQLite y PostgreSQL 18 local; falta repetir la validación en Neon con credenciales reales.

La eliminación de una mesa/barra pone `Pedido.mesa_id = NULL` y conserva la etiqueta histórica, pero no hacía lo mismo con:

- `Division.mesa_id` (`nullable=False`).
- `ParticipanteBolirana.mesa_id` y `origen_mesa_id`.

En SQLite las claves foráneas no se aplican por defecto, por lo que las pruebas pasaban. En Neon PostgreSQL sí se aplican: si la mesa/barra más alta tenía una división pagada o participó en una partida de Bolirana, el `DELETE` podía fallar con un error de integridad.

**Implementación:** `Division.mesa_id` ahora es nullable y conserva `mesa_numero_historico`/`mesa_etiqueta_historica`. `ParticipanteBolirana` guarda el número y la etiqueta de su mesa y de su origen antes del borrado. `eliminar_mesa` limpia todas esas referencias y hace `flush` antes del `DELETE`. La migración quita el `NOT NULL` en PostgreSQL con `ALTER COLUMN` y reconstruye la tabla en SQLite conservando datos, claves foráneas e índices. SQLite activa ahora `PRAGMA foreign_keys=ON`. Los tickets de división y la configuración anterior de Bolirana usan los campos históricos cuando la mesa ya no existe.

#### H-04. Costo histórico no congelado

`_ganancia_periodo` y `ventas_por_dia` calculan:

```
(precio_unitario - Producto.precio_compra) * cantidad
```

`precio_unitario` sí es el precio de venta del momento, pero `precio_compra` se lee del producto actual. Si el Administrador actualiza el costo, la ganancia de todos los meses anteriores cambia.

**Recomendación:** agregar `costo_unitario` a `PedidoItem`, guardarlo al crear el pedido y usarlo en los cálculos históricos. Para los datos existentes, hacer una migración de mejor esfuerzo con el costo actual y documentar que las ventas anteriores quedan estimadas.

#### H-05. Ganancias de Bolirana

Los cargos de Bolirana se materializan como pedidos cerrados con `concepto` y `total`, pero sin `PedidoItem`. La consulta de ganancia solo suma `PedidoItem`, por lo que esos ingresos no aparecen en la ganancia.

**Recomendación:** decidir la política del negocio. Si el cargo es ingreso sin costo, incluirlo como ganancia (costo 0). Si se debe prorratear un costo de máquina, registrar ese costo explícitamente.

---

## 5. Validación ejecutada

| Validación | Comando | Resultado |
|---|---|---|
| Sintaxis backend | `python -m compileall -q app tests` | OK |
| Suite backend | `python -m unittest discover -s tests -v` | **37/37 OK** (31 existentes + 6 nuevas) |
| Tipos frontend | `npx tsc --noEmit` | OK |
| Build producción | `npm run build` | OK; `main.379e07ea.js`, `main.03e021ae.css` |
| Espacios/errores de diff | `git diff --check` | OK |

**Cobertura de las pruebas nuevas**

- Eliminación ordenada de mesas y barras, incluyendo el mensaje exacto y la reutilización de la numeración al borrar la última.
- Bartender sin permiso: `ganancia = null` en turno actual, turnos, resumen y serie diaria; `precio_compra = null` en inventario.
- Bartender con permiso: recibe ganancia y precio de compra.
- Administrador: sigue recibiendo la información financiera.
- Bartender: no puede crear usuarios, productos ni categorías, ni cambiar la configuración; con `ingreso_stock` solo puede sumar stock.

**Limitaciones de la validación**

- No se ejecutó contra Neon real. H-03 se validó después en PostgreSQL 18 local (sección 12.4); falta repetirlo con las credenciales de Neon.
- No hubo prueba visual automatizada en navegador; la validación de UI fue por revisión de código, TypeScript y build.
- No se probaron eliminaciones concurrentes (H-11).
- No se probó la migración sobre una base productiva con datos históricos.

---

## 6. Plan recomendado

### Antes de publicar

1. Configurar `CORS_ORIGINS` con los orígenes exactos y revisar `allow_private_network` (H-02).
2. Verificar en Neon el borrado de una mesa/barra con divisiones pagadas y con historial de Bolirana (H-03 ya validado en PostgreSQL 18 local).
3. Hacer respaldo de la base y probar la migración de `mostrar_ganancias` en un entorno de ensayo.
4. Definir si el Bartender debe poder crear/eliminar mesas y barras (H-12).

### Corto plazo

1. Implementar autenticación de sesión y autorización server-side (H-01/H-10).
2. Congelar el costo unitario en `PedidoItem` (H-04).
3. Añadir registro de auditoría de acciones sensibles (H-07).
4. Rate limiting y bloqueo de intentos de login (H-09).

### Mediano plazo

1. Resolver la ganancia de Bolirana (H-05).
2. Validar colisiones de numeración al crear barras (H-06).
3. Neutralizar fórmulas en CSV (H-08).
4. Deshabilitar `/docs` en producción y unificar errores (H-13).
5. Automatizar pruebas E2E de Administrador/Bartender y una prueba de integración con PostgreSQL.

---

## 7. Archivos modificados

**Backend**

- `backend/app/models.py`
- `backend/app/schemas.py`
- `backend/app/permisos.py` (nuevo)
- `backend/app/routes/caja.py`
- `backend/app/routes/categorias.py`
- `backend/app/routes/configuracion.py`
- `backend/app/routes/inventario.py`
- `backend/app/routes/mesas.py`
- `backend/app/routes/usuarios.py`
- `backend/tests/test_permisos_operativos.py` (nuevo)
- `backend/tests/test_bolirana.py`
- `backend/tests/test_cuentas_asignacion.py`
- `backend/tests/test_zz_clientes_individuales.py`

**Frontend**

- `frontend/src/App.css`
- `frontend/src/components/ConfirmModal.tsx`
- `frontend/src/layouts/AdminLayout.tsx`
- `frontend/src/layouts/BartenderLayout.tsx`
- `frontend/src/pages/CorteCajaPage.tsx`
- `frontend/src/pages/MesasPage.tsx`
- `frontend/src/pages/UsuariosPage.tsx`
- `frontend/src/services/api.ts`
- `frontend/src/types/turno.ts`

---

## 8. Conclusión

Las dos reglas solicitadas están implementadas con validación en backend, reflejo en frontend y pruebas de integración. El Administrador conserva acceso financiero total; el Bartender lo tiene solo cuando el Administrador habilita `mostrar_ganancias`, y por defecto no recibe ganancias, utilidades, márgenes ni precios de compra.

La aplicación sigue teniendo una deuda estructural de seguridad: **la API no autentica sesiones**. Mientras esa brecha exista, las guardas de permisos deben entenderse como control operativo y de interfaz, no como garantía frente a un cliente malicioso. H-01 continúa siendo el bloqueante principal antes de considerar estos cambios listos para producción; H-03 quedó resuelto en código y solo resta validarlo en PostgreSQL.

---

## 9. Actualización 07/12/2026 — Bloque 1

Se cerraron las fugas operativas de bajo riesgo detectadas en la revisión:

- `POST /api/caja/abrir` ya no asume `usuario_id=1`; el parámetro es obligatorio.
- Abrir turno y crear pedidos rechazan usuarios inactivos.
- `GET /api/usuarios/{id}` solo permite la ficha propia al Bartender; el Administrador conserva acceso total.
- Una categoría duplicada al crear o renombrar responde `409` en lugar de `500`.
- Sin `CORS_ORIGINS`, el backend solo acepta localhost, red privada y `capacitor://localhost`; el comodín `*` se ignora.
- El frontend tiene un `ErrorBoundary` global para evitar pantallas en blanco.

**Validación:** 41/41 pruebas de backend, `tsc --noEmit` sin errores y build de producción correcto (`main.e34768b6.js`).

---

## 10. Actualización 07/12/2026 — Bloque 2

Se completaron las mejoras de integridad y rendimiento de bajo riesgo:

- **Stock sin sobrescritura:** editar un producto ya no asigna el stock absoluto del formulario. El frontend envía `stock_delta` calculado contra el stock cargado y el backend lo aplica sobre el valor actual con bloqueo de fila; un campo `stock` de clientes anteriores se ignora. Una venta ocurrida con el formulario abierto ya no se pierde.
- **Catálogo ligero:** `GET /api/inventario/catalogo` devuelve todos los productos con `id`, `nombre`, `precio`, `stock` y `categoria_id`, sin costos. Historial y Reportes lo usan en lugar de `getProductos({ limite: 500 })`, que truncaba catálogos grandes.
- **Índices de pedidos:** se agregaron `ix_pedidos_fecha_estado` y `ix_pedidos_mesa_fecha`, con migración idempotente para bases existentes.
- **SQLite:** se activaron `journal_mode=WAL` y `busy_timeout=5000` para reducir bloqueos con varios clientes locales.
- **Polling:** Mesas y Bolirana solo se refrescan con la pestaña visible; los permisos del Bartender pasan de cada 5 s a cada 30 s y se pausan al ocultar la pestaña.

**Nota:** en este bloque `PRAGMA foreign_keys=ON` seguía desactivado a la espera de H-03. La sección 11 activa la integridad referencial y documenta la corrección.

**Validación:** 44/44 pruebas de backend, `tsc --noEmit` sin errores y build de producción correcto (`main.aa271a22.js`).

---

## 11. Actualización 07/12/2026 — H-03

Se resolvió el borrado de mesas y barras con historial:

- **`Division.mesa_id` nullable:** una división pagada ya no bloquea el `DELETE` de su mesa/barra. Antes de borrar se guardan `mesa_numero_historico` y `mesa_etiqueta_historica`.
- **Historial de Bolirana:** `ParticipanteBolirana` conserva el número y la etiqueta de su mesa (`mesa_numero_historico`, `mesa_etiqueta_historica`) y de su cuenta de origen (`origen_mesa_numero_historico`, `origen_etiqueta_historica`). Luego las referencias se ponen en `NULL`.
- **Tickets e historial:** los tickets de división y la configuración anterior de Bolirana usan las etiquetas históricas cuando la mesa ya no existe.
- **Migración:** en PostgreSQL se ejecuta `ALTER TABLE divisiones ALTER COLUMN mesa_id DROP NOT NULL`. En SQLite se reconstruye la tabla conservando datos, claves foráneas e índices. La migración es idempotente.
- **Integridad referencial:** SQLite activa `PRAGMA foreign_keys=ON`. Las pruebas verifican que no quedan referencias huérfanas después del borrado. También se incluye `PartidaBolirana` en la validación de historial al eliminar usuarios, para que un usuario con partidas no provoque un `500` con las FKs activas.

**Pruebas nuevas:** borrado de una mesa con división pagada y partida de Bolirana finalizada, borrado de una barra con división pagada, bloqueo del borrado cuando queda una cuenta pendiente, conservación de etiquetas en tickets/configuración anterior y migración SQLite de `NOT NULL` a nullable con datos y FKs.

**Validación:** 48/48 pruebas de backend, `tsc --noEmit` sin errores y build de producción correcto (`main.aa271a22.js`).

**Pendiente:** repetir el borrado y la migración en Neon real. La validación se completó en una instancia PostgreSQL 18 local (ver sección 12.4).

---

## 12. Actualización 08/12/2026 — Bloque 3

Se cerraron la autenticación de sesión (H-01/H-10), la auditoría de acciones sensibles (H-07), el bloqueo de intentos de login y el cambio obligatorio de la clave inicial (H-09).

### 12.1. Sesión firmada y autorización server-side

- **Token opaco:** `POST /api/usuarios/login` devuelve un token aleatorio (`secrets.token_urlsafe(32)`). El cliente lo envía como `Authorization: Bearer <token>`; en la tabla `sesiones` solo se guarda su hash SHA-256, nunca el token en claro.
- **Duración:** 12 horas por defecto, configurable con `SESION_HORAS` (mínimo 1). Las sesiones vencidas se eliminan de forma oportunista al crear una nueva.
- **Middleware global:** toda la API (`/api/*`) exige una sesión válida salvo `POST /api/usuarios/login` y las peticiones `OPTIONS`. Sin token responde `401`; con el usuario desactivado responde `403`.
- **Identidad desde la sesión:** el middleware resuelve usuario, rol y permisos (`ingreso_stock`, `editar_cantidades`, `mostrar_ganancias`) desde la base y los expone en `request.state.identidad`. `X-Usuario-Id` ya no autoriza ni atribuye operaciones; los `usuario_id` que aún envían algunos cuerpos o parámetros se conservan por compatibilidad y se ignoran para autorización.
- **Logout:** `POST /api/usuarios/logout` invalida la sesión actual. Desactivar o eliminar un usuario y cambiar su clave invalidan todas sus sesiones.
- **Frontend:** `frontend/src/services/api.ts` adjunta el Bearer, limpia la sesión local y redirige al login ante un `401` fuera del login. Los layouts de Administrador y Bartender cierran la sesión contra la API antes de limpiar el navegador.

### 12.2. Bloqueo de login y cambio obligatorio de la clave inicial (H-09)

- Tras **5 intentos fallidos**, el usuario queda bloqueado **15 minutos** y el login responde `429` con `Retry-After`, incluso con la clave correcta.
- Cada intento fallido, el bloqueo, el login y el logout quedan registrados en `auditoria`.
- `usuarios.debe_cambiar_clave` marca la cuenta cuando se inicia sesión con la clave inicial `1234` o cuando un Administrador resetea la clave de otro usuario a `1234`. Mientras la marca esté activa, el middleware solo permite `PUT /api/usuarios/{id}/clave` del propio usuario y `POST /api/usuarios/logout`; cualquier otra ruta responde `403` con `"Debes cambiar la clave inicial antes de continuar."`.
- La nueva clave propia no puede ser `1234`. Al cambiarla se invalidan todas las sesiones, se limpia la marca y el usuario debe iniciar sesión de nuevo.
- El frontend redirige a `/cambiar-clave` desde el login y desde los guards de Administrador/Bartender. Si `ADMIN_PASSWORD` se define al crear una base nueva, `Admin` nace con esa clave fuerte y sin cambio obligatorio.

### 12.3. Auditoría (H-07)

La tabla `auditoria` guarda usuario, acción, entidad, id de entidad, datos anteriores y nuevos, fecha e IP. Se registran, entre otras:

- sesiones: login, login fallido, bloqueo y logout;
- usuarios: creación, edición, cambio de clave, activación/desactivación y eliminación;
- configuración del negocio y del módulo de Bolirana;
- inventario y categorías: altas, ediciones, ajustes de stock y eliminaciones;
- mesas, barras y clientes individuales: creación, edición, liberación, archivado y eliminación;
- pedidos, ajustes de líneas, cierres y pagos;
- cuentas: divisiones, alias, pagos por participante/división, cierre general y transferencias;
- caja: apertura y cierre de turno;
- Bolirana: administración, inicio/fin de partida, bebidas y cargos.

### 12.4. Pruebas y validación

| Validación | Resultado |
|---|---|
| Suite backend | **56/56 OK** (48 anteriores + 8 del Bloque 3) |
| `npx tsc --noEmit` | OK |
| `npm run build` | OK; `main.5a200cee.js`, `main.cd84693a.css` |
| Migración SQLite sobre copia de una base existente | OK: agrega `usuarios.intentos_fallidos`, `usuarios.bloqueado_hasta` y `usuarios.debe_cambiar_clave`, crea `sesiones` y `auditoria`, conserva usuarios/productos/pedidos y no deja FKs rotas |
| Login/logout sobre la base migrada | OK: login `200`, ruta protegida `200`, logout `200` y token invalidado `401` |
| H-09 sobre copia de la SQLite local | OK: agrega `usuarios.debe_cambiar_clave`; `Admin`/`1234` entra marcado, `/api/mesas` responde `403`, el cambio invalida la sesión (`401`) y el nuevo login entra sin marca |
| Migración PostgreSQL 18 local | OK: `ALTER TABLE divisiones ALTER COLUMN mesa_id DROP NOT NULL` idempotente, con datos conservados y 4 FKs hacia `mesas` |
| H-03 en PostgreSQL 18 local | OK: 3/3 pruebas aplicables (la de SQLite se omite); 0 referencias huérfanas en pedidos, divisiones y participantes; etiquetas históricas conservadas |
| Neon real | Pendiente: el entorno no tiene `DATABASE_URL` ni credenciales de Neon |

Las 8 pruebas nuevas cubren: API sin token (`401`), login/logout y hash del token, suplantación por cabecera/cuerpo ignorada, bloqueo tras 5 fallos con `Retry-After`, auditoría de inventario, desactivación de usuario, cambio de clave y cambio obligatorio de la clave inicial (bloqueo `403`, rechazo de `1234`, invalidación de la sesión y login posterior sin la marca).

### 12.5. Estado de hallazgos

- **H-01:** resuelto en código y pruebas con sesión opaca de servidor; pendiente de despliegue.
- **H-07:** resuelto para las acciones sensibles listadas.
- **H-10:** resuelto; la identidad y los permisos ya no dependen de ids del cliente.
- **H-09:** resuelto; el cambio de la clave inicial es obligatorio y está cubierto por pruebas.
- **H-03:** validado en SQLite y PostgreSQL 18 local; pendiente repetir la validación en Neon real.
