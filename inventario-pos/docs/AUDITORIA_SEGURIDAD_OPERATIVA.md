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

**Conclusión:** las reglas operativas quedaron implementadas y cubiertas por pruebas. Sin embargo, la API **no tiene autenticación de sesión**: la identidad viaja en la cabecera `X-Usuario-Id`, que un cliente malicioso puede falsificar. Por tanto, los permisos nuevos son una defensa operativa y de interfaz, **no una frontera de seguridad definitiva**. Antes de publicar deben atenderse como mínimo los hallazgos H-01, H-02 y H-03.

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
| H-01 | API / Autenticación | No hay sesión firmada en el servidor; el rol y el usuario se deducen de `X-Usuario-Id` o de parámetros enviados por el cliente. | Suplantación de Administrador, lectura de ganancias/costos, mutaciones no autorizadas. | **Crítica** | Implementar JWT o sesión firmada, validar identidad y rol en cada endpoint, rate limiting y auditoría. | Mitigado parcialmente; abierto |
| H-02 | API / CORS | `CORS_ORIGINS` por defecto es `*` y se habilita `allow_private_network`. | Cualquier sitio web puede llamar al backend local o público; con H-01, compromiso total. | **Alta** | Restringir orígenes a Cloudflare Pages y localhost/LAN explícitos; eliminar `*` en producción. | Abierto |
| H-03 | Mesas/Barras / PostgreSQL | `divisiones.mesa_id` es `NOT NULL` y `participantes_bolirana.mesa_id`/`origen_mesa_id` referencian mesas sin `ON DELETE`. Al borrar una mesa con historial, PostgreSQL puede rechazar el `DELETE`. | Error 500 al eliminar la mesa/barra más alta con divisiones pagadas o Bolirana histórica; SQLite no lo detecta porque no aplica FKs por defecto. | **Alta** | Migrar `Division.mesa_id` a nullable y ponerlo en `NULL` antes de borrar; hacer lo mismo con las referencias históricas de Bolirana o guardar etiqueta histórica. Probar contra PostgreSQL. | Abierto |
| H-04 | Ganancias / Historial | La ganancia histórica se calcula con el `precio_compra` **actual** del producto. | Cambiar el costo de un producto reescribe la ganancia de ventas pasadas; reportes y cortes dejan de ser reproducibles. | **Alta** | Guardar `costo_unitario` en `PedidoItem` al momento de la venta y usar ese snapshot en todos los cálculos históricos. | Abierto |
| H-05 | Ganancias / Bolirana | Los cargos de Bolirana se cierran como pedidos sin `PedidoItem`; la ganancia solo suma líneas de producto. | La ganancia del turno/reporte omite los ingresos por Bolirana (se subestima). | **Media** | Incluir los pedidos de cargo con costo 0 o definir explícitamente que Bolirana no forma parte de la ganancia. | Abierto |
| H-06 | Mesas/Barras / Numeración | Crear una barra cuyas posiciones (`numero * 100 + posición`) choquen con mesas existentes puede provocar un `IntegrityError` no controlado. | Error 500 al crear la barra; numeración inconsistente. | **Media** | Validar todas las posiciones generadas antes de insertar y devolver `400` con un mensaje claro. | Abierto |
| H-07 | Auditoría / Trazabilidad | No hay registro de cambios sensibles: permisos, precios, eliminaciones, pagos y cierres. | Sin evidencia para investigar abusos o errores; difícil conciliar caja. | **Media** | Tabla de auditoría con usuario, acción, entidad, valores anteriores/nuevos y fecha. | Abierto |
| H-08 | Exportaciones CSV | Los CSV de Historial y Reportes no neutralizan fórmulas de hoja de cálculo. | Un nombre de producto/cliente que empiece por `=`, `+`, `-` o `@` puede ejecutar una fórmula al abrir el archivo en Excel. | **Media** | Anteponer `'` a celdas que empiecen por esos caracteres y agregar prueba. | Abierto |
| H-09 | Login | No hay límite de intentos, bloqueo temporal ni rate limiting; la clave inicial es `1234`. | Fuerza bruta o acceso con credenciales por defecto. | **Media** | Rate limiting, bloqueo progresivo, obligar cambio de clave inicial y registrar intentos fallidos. | Abierto |
| H-10 | Pedidos / Identidad | `usuario_id` viaja en query/body y se usa para autorizar `editar_cantidades` y atribuir cierres. | Un Bartender puede enviar el id de un Administrador y saltarse la restricción de cantidades o atribuir ventas a otro. | **Media** | Derivar el usuario de la sesión y no confiar en ids enviados por el cliente para autorización. | Abierto |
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

La eliminación de una mesa/barra pone `Pedido.mesa_id = NULL` y conserva la etiqueta histórica, pero no hace lo mismo con:

- `Division.mesa_id` (`nullable=False`).
- `ParticipanteBolirana.mesa_id` y `origen_mesa_id`.

En SQLite las claves foráneas no se aplican por defecto, por lo que las pruebas pasan. En Neon PostgreSQL sí se aplican: si la mesa/barra más alta tiene una división pagada o participó en una partida de Bolirana, el `DELETE` puede fallar con un error de integridad.

**Recomendación:** migrar `Division.mesa_id` a nullable y ponerlo en `NULL` antes de borrar; hacer lo mismo con las referencias de Bolirana o agregar una etiqueta histórica. Añadir una prueba contra PostgreSQL con FKs activas. Como mitigación inmediata, se puede bloquear el borrado con un mensaje claro si existen esas referencias, pero eso impediría reutilizar la regla en mesas con historial.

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

- No se ejecutó contra una instancia PostgreSQL/Neon real; H-03 requiere esa prueba.
- No hubo prueba visual automatizada en navegador; la validación de UI fue por revisión de código, TypeScript y build.
- No se probaron eliminaciones concurrentes (H-11).
- No se probó la migración sobre una base productiva con datos históricos.

---

## 6. Plan recomendado

### Antes de publicar

1. Configurar `CORS_ORIGINS` con los orígenes exactos y revisar `allow_private_network` (H-02).
2. Verificar en PostgreSQL/Neon el borrado de una mesa/barra con divisiones pagadas y con historial de Bolirana (H-03).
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

La aplicación sigue teniendo una deuda estructural de seguridad: **la API no autentica sesiones**. Mientras esa brecha exista, las guardas de permisos deben entenderse como control operativo y de interfaz, no como garantía frente a un cliente malicioso. Los hallazgos H-01, H-02 y H-03 son los bloqueantes recomendados antes de considerar estos cambios listos para producción.
