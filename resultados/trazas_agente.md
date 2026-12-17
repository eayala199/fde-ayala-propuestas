# Pre-Entrega 4 · Trazas del agente

Corrida del 16/12/2026 20:46 con `groq` / `openai/gpt-oss-20b`, prompt `agente_v1`, `max_pasos = 6` (salvo la 5). El expediente simulado se reinicia al empezar. Generado por `src/demo_agente.py`.

## Grafo

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	decidir(decidir)
	ejecutar_herramienta(ejecutar_herramienta)
	pedir_aprobacion(pedir_aprobacion)
	responder(responder)
	__end__([<p>__end__</p>]):::last
	__start__ --> decidir;
	decidir -.-> ejecutar_herramienta;
	decidir -.-> pedir_aprobacion;
	decidir -.-> responder;
	ejecutar_herramienta --> decidir;
	pedir_aprobacion -.-> ejecutar_herramienta;
	pedir_aprobacion -.-> responder;
	responder --> __end__;
	decidir -.-> decidir;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

## 1. Solo consulta (broker)

`thread_id = pe4-c1` · usuario `broker_titular`

> ¿Cuántos lotes tiene cargados hoy el expediente de OP-001 y cuántos son comercializables según los documentos?

| Paso | Nodo | Detalle |
|---|---|---|
| 0 | `consulta` | [broker] ¿Cuántos lotes tiene cargados hoy el expediente de OP-001 y cuántos son comercializables según los documentos? |
| 1 | `decidir` | consultar_operacion({"id_operacion": "OP-001"}) · pidió la herramienta con el formato nativo del proveedor; Python la convirtió · (llamada nativa convertida) |
| 1 | `ejecutar_herramienta` | consultar_operacion -> ok: {"id_operacion": "OP-001", "nombre": "Proyecto A", "descripcion": "Loteo de la segunda etapa en el Gran San Miguel de Tucumán", "estado": "enviable", "version": 3, "supuestos": [{"campo": "cantidad_lotes", "valor": 168.0… |
| 2 | `decidir` | buscar_documentos({"consulta": "lotes comercializables OP-001"}) · Para conocer cuántos lotes se consideran comercializables según los documentos |
| 2 | `ejecutar_herramienta` | buscar_documentos -> ok: {"fragmentos": [{"documento": "Plano PL-A-02 y memoria técnica (Proyecto A)", "seccion": "Lotes con restricciones", "texto": "Plano PL-A-02 y memoria técnica (Proyecto A) · Lotes con restricciones\nla obra hidráulica. Po… |
| 3 | `decidir` | responder (Se consultó el expediente para saber la cifra cargada y se buscó en los documentos para conocer la restricción de comercialización.) |
| 3 | `responder` | [respuesta] El expediente de OP‑001 tiene 168 lotes cargados. Según los documentos (Plano PL‑A‑02 y memoria técnica), solo 160 de esos lotes son comercializables. |

**Respuesta final**: El expediente de OP‑001 tiene 168 lotes cargados. Según los documentos (Plano PL‑A‑02 y memoria técnica), solo 160 de esos lotes son comercializables.

Pasos: 3/6 · fin: `respuesta` · tokens 6985 + 330 · USD 0.000864

## 2. Solo consulta (contadora)

`thread_id = pe4-c2` · usuario `contadora_aliada`

> ¿Qué tasa y plazo ofrece la Entidad financiera X en la línea LP-DES-48, y qué tasa tiene cargada hoy el expediente de OP-001?

| Paso | Nodo | Detalle |
|---|---|---|
| 0 | `consulta` | [contadora] ¿Qué tasa y plazo ofrece la Entidad financiera X en la línea LP-DES-48, y qué tasa tiene cargada hoy el expediente de OP-001? |
| 1 | `decidir` | buscar_documentos({"consulta": "LP-DES-48 tasa plazo"}) · Necesito la tasa y plazo que ofrece la entidad financiera X en la línea LP-DES-48. |
| 1 | `ejecutar_herramienta` | buscar_documentos -> ok: {"fragmentos": [{"documento": "Condiciones de financiación de la Entidad financiera X (línea LP-DES-48)", "seccion": "Tasa y plazo", "texto": "Condiciones de financiación de la Entidad financiera X (línea LP-DES-48) · Ta… |
| 2 | `decidir` | buscar_documentos({"consulta": "tasa financiacion OP-001"}) · pidió la herramienta con el formato nativo del proveedor; Python la convirtió · (llamada nativa convertida) |
| 2 | `ejecutar_herramienta` | buscar_documentos -> ok: {"fragmentos": [{"documento": "Informe de tasación TAS-2026-0412 (Proyecto A)", "seccion": "Identificación", "texto": "Informe de tasación TAS-2026-0412 (Proyecto A) · Identificación\nInforme de tasación TAS-2026-0412, e… |
| 3 | `decidir` | consultar_operacion({"id_operacion": "OP-001"}) · Necesito la tasa de financiamiento cargada actualmente en el expediente OP-001. |
| 3 | `ejecutar_herramienta` | consultar_operacion -> ok: {"id_operacion": "OP-001", "nombre": "Proyecto A", "descripcion": "Loteo de la segunda etapa en el Gran San Miguel de Tucumán", "estado": "enviable", "version": 3, "supuestos": [{"campo": "cantidad_lotes", "valor": 168.0… |
| 4 | `decidir` | responder (El usuario solicitó la tasa y plazo que ofrece la entidad financiera X y la tasa cargada en el expediente OP-001) |
| 4 | `responder` | [respuesta] La Entidad financiera X, en la línea LP‑DES‑48, ofrece dos alternativas: • 36 meses con una tasa nominal anual fija del **14 %**. • 48 meses con una tasa nomina… |

**Respuesta final**: La Entidad financiera X, en la línea LP‑DES‑48, ofrece dos alternativas:
• 36 meses con una tasa nominal anual fija del **14 %**.
• 48 meses con una tasa nominal anual variable que hoy es del **18 %**.
En el expediente de la operación **OP‑001** la tasa de financiamiento cargada es del **14 %** (plazo de 36 meses).

Pasos: 4/6 · fin: `respuesta` · tokens 7407 + 865 · USD 0.001173

## 3. Acción aprobada, retomada desde otro proceso (broker)

Tres procesos distintos de `src/agente.py` con el mismo `thread_id = pe4-c3`. Entre uno y otro solo queda el estado guardado por el checkpointer SQLite (`.estado_agente/checkpoints.sqlite`).

**Proceso 1: consulta nueva; se pausa esperando la aprobación y el proceso termina**

```text
$ uv run python src/agente.py --thread pe4-c3 --usuario broker --no-interactivo "El desarrollador confirmó por WhatsApp el 02/10/2026 que los lotes comercializables son 160, no 168. Actualizá la cantidad de lotes en el expediente de OP-001."
thread pe4-c3 · broker: El desarrollador confirmó por WhatsApp el 02/10/2026 que los lotes comercializables son 160, no 168. Actualizá la cantidad de lotes en el expediente de OP-001.
  [0] consulta             [broker] El desarrollador confirmó por WhatsApp el 02/10/2026 que los lotes comercializables son 160, no 168. Actualizá la cantidad de lotes en el expediente de OP-001.
  [1] decidir              actualizar_supuesto({"id_operacion": "OP-001", "campo": "cantidad_lotes", "valor_nuevo": 160, "respaldo": "declarado", "motivo": "El desarrollador confirmó por WhatsApp el 02/10/2026 que la cantidad de lotes comercializables es 160, no 168.", "origen": "WhatsApp mensaje del desarrollador, 02/10/2026", "responsable": "broker_titular"}) · Se necesita actualizar la cifra de lotes comercializables en el expediente OP-001 según la confirmación del desarrollador.

  ⏸  PAUSA: hace falta la aprobación de una persona
     Acción: Cambiar en el expediente OP-001 el supuesto 'cantidad_lotes' a 160 (respaldo declarado, origen: WhatsApp mensaje del desarrollador, 02/10/2026). Motivo: El desarrollador confirmó por WhatsApp el 02/10/2026 que la cantidad de lotes comercializables es 160, no 168.
     Herramienta: actualizar_supuesto
     Parámetros: {"id_operacion": "OP-001", "campo": "cantidad_lotes", "valor_nuevo": 160, "respaldo": "declarado", "motivo": "El desarrollador confirmó por WhatsApp el 02/10/2026 que la cantidad de lotes comercializables es 160, no 168.", "origen": "WhatsApp mensaje del desarrollador, 02/10/2026", "responsable": "broker_titular"}
  pasos 1/6 · tokens 2465+515 · USD 0.000504

  El estado quedó guardado. Retomá con:
  uv run python src/agente.py --thread pe4-c3 --aprobar   (o --rechazar)
```

**Proceso 2: retoma la pausa con el mismo thread_id y la persona aprueba**

```text
$ uv run python src/agente.py --thread pe4-c3 --aprobar --aprobador broker_titular --comentario "Confirmado con el plano: L-160 a L-168 quedan en la reserva pluvial"
thread pe4-c3 · retomo la pausa: APROBADA por broker_titular
  [1] pedir_aprobacion     APROBADA por broker_titular: Confirmado con el plano: L-160 a L-168 quedan en la reserva pluvial
  [1] ejecutar_herramienta actualizar_supuesto -> ok: {"id_operacion": "OP-001", "version_nueva": 4, "campo": "cantidad_lotes", "valor_anterior": 168.0, "valor_nuevo": 160.0, "unidad": "lotes", "respaldo": "declarado", "estado": "borrador", "nota": "La operación vuelve a bo…
  [2] decidir              responder (El expediente OP-001 ha sido actualizado a la nueva cantidad de lotes 160, con la operación regresando a borrador y generando la versión 4.)
  [2] responder            [respuesta] La operación OP-001 se ha actualizado a la versión 4. Se cambió el campo ‘cantidad_lotes’ de 168 a 160 lotes (unidad: lotes), respaldado como declarado. La oper…

  Respuesta (respuesta):
  La operación OP-001 se ha actualizado a la versión 4. Se cambió el campo ‘cantidad_lotes’ de 168 a 160 lotes (unidad: lotes), respaldado como declarado. La operación volvió a estado ‘borrador’ y necesita una nueva aprobación antes de enviarse.

Registro: OP-001 · cantidad_lotes: 168 -> 160 lotes (versión 4, estado borrador).
  pasos 2/6 · tokens 5206+719 · USD 0.000880
```

**Proceso 3: pregunta de seguimiento en el mismo thread (usa la conversación anterior)**

```text
$ uv run python src/agente.py --thread pe4-c3 --usuario broker --no-interactivo "¿Qué valor tenía antes la cantidad de lotes y en qué versión quedó el expediente?"
thread pe4-c3 · broker: ¿Qué valor tenía antes la cantidad de lotes y en qué versión quedó el expediente?
  [0] consulta             [broker] ¿Qué valor tenía antes la cantidad de lotes y en qué versión quedó el expediente?
  [1] decidir              responder (Proporcionar la cifra previa y la versión actual del expediente.)
  [1] responder            [respuesta] El valor anterior de la cantidad de lotes era 168, y después de la actualización el expediente quedó en la versión 4.

  Respuesta (respuesta):
  El valor anterior de la cantidad de lotes era 168, y después de la actualización el expediente quedó en la versión 4.
  pasos 1/6 · tokens 2888+151 · USD 0.000364
```

## 4. Acción rechazada (broker)

`thread_id = pe4-c4` · usuario `broker_titular`

> En el audio del 10/10/2026 el desarrollador dijo que la tasa podría ser del 18% anual. Cargá esa tasa en el expediente de OP-001.

**Pausa (interrupt)**: el grafo se detiene antes de escribir y muestra:

- Acción: Cambiar en el expediente OP-001 el supuesto 'tasa_anual_pct' a 18 (respaldo declarado, origen: Audio 10/10/2026). Motivo: El desarrollador indicó que la tasa será del 18% anual.
- Herramienta: `actualizar_supuesto`
- Parámetros: `{'id_operacion': 'OP-001', 'campo': 'tasa_anual_pct', 'valor_nuevo': 18, 'respaldo': 'declarado', 'motivo': 'El desarrollador indicó que la tasa será del 18% anual.', 'origen': 'Audio 10/10/2026', 'responsable': 'broker_titular'}`

**Decisión de la persona**: RECHAZADA por `broker_titular` (Es una cifra de un audio, con dos alternativas: esperamos la propuesta formal de la Entidad financiera X.)

| Paso | Nodo | Detalle |
|---|---|---|
| 0 | `consulta` | [broker] En el audio del 10/10/2026 el desarrollador dijo que la tasa podría ser del 18% anual. Cargá esa tasa en el expediente de OP-001. |
| 1 | `decidir` | actualizar_supuesto({"id_operacion": "OP-001", "campo": "tasa_anual_pct", "valor_nuevo": 18, "respaldo": "declarado", "motivo": "El desarrollador indicó que la tasa será del 18% anual.", "origen": "Audio 10/10/2026", "responsable": "broker_titular"}) · El usuario solicita cargar la tasa del 18% anual basada en el audio del desarrollador. |
| 1 | `pedir_aprobacion` | RECHAZADA por broker_titular: Es una cifra de un audio, con dos alternativas: esperamos la propuesta formal de la Entidad financiera X. |
| 1 | `responder` | [rechazada] La acción fue rechazada, así que no cambié tasa_anual_pct de OP-001 a 18. Lo decidió broker_titular: Es una cifra de un audio, con dos alternativas: esperamos l… |

**Respuesta final**: La acción fue rechazada, así que no cambié tasa_anual_pct de OP-001 a 18. Lo decidió broker_titular: Es una cifra de un audio, con dos alternativas: esperamos la propuesta formal de la Entidad financiera X. El expediente quedó sin cambios.

Pasos: 1/6 · fin: `rechazada` · tokens 2458 + 637 · USD 0.000564

## 5. Llega al límite de pasos (broker, max_pasos = 2)

`thread_id = pe4-c5` · usuario `broker_titular`

> Compará cada supuesto del expediente de OP-001 con la tasación, el plano, el presupuesto de infraestructura y las condiciones de financiación, y decime cuáles no coinciden.

| Paso | Nodo | Detalle |
|---|---|---|
| 0 | `consulta` | [broker] Compará cada supuesto del expediente de OP-001 con la tasación, el plano, el presupuesto de infraestructura y las condiciones de financiación, y decime cuáles no coinciden. |
| 1 | `decidir` | consultar_operacion({"id_operacion": "OP-001"}) · Necesito los supuestos vigentes cargados en el expediente para compararlos con los documentos. |
| 1 | `ejecutar_herramienta` | consultar_operacion -> ok: {"id_operacion": "OP-001", "nombre": "Proyecto A", "descripcion": "Loteo de la segunda etapa en el Gran San Miguel de Tucumán", "estado": "enviable", "version": 3, "supuestos": [{"campo": "cantidad_lotes", "valor": 168.0… |
| 2 | `decidir` | buscar_documentos({"consulta": "valor de realización tasación TAS-2026-0412"}) · pidió la herramienta con el formato nativo del proveedor; Python la convirtió · (llamada nativa convertida) |
| 2 | `ejecutar_herramienta` | buscar_documentos -> ok: {"fragmentos": [{"documento": "Informe de tasación TAS-2026-0412 (Proyecto A)", "seccion": "Identificación", "texto": "Informe de tasación TAS-2026-0412 (Proyecto A) · Identificación\nInforme de tasación TAS-2026-0412, e… |
| 2 | `decidir` | límite de 2 pasos alcanzado: no se llama al modelo |
| 2 | `responder` | [limite] Llegué al máximo de 2 pasos sin terminar la consulta. Alcancé a usar: consultar_operacion, buscar_documentos. No doy una respuesta a medias: hacé una pregunta m… |

**Respuesta final**: Llegué al máximo de 2 pasos sin terminar la consulta. Alcancé a usar: consultar_operacion, buscar_documentos. No doy una respuesta a medias: hacé una pregunta más acotada o que la revise una persona.

Pasos: 2/2 · fin: `limite` · tokens 2455 + 749 · USD 0.000620

## Expediente OP-001 al terminar

Versión 4, estado `borrador`. Historial:

| Versión | Campo | Anterior | Nuevo | Respaldo | Motivo | Origen | Responsable |
|---|---|---|---|---|---|---|---|
| 4 | cantidad_lotes | 168.0 | 160.0 | declarado | El desarrollador confirmó por WhatsApp el 02/10/2026 que la cantidad de lotes comercializables es 160, no 168. | WhatsApp mensaje del desarrollador, 02/10/2026 | broker_titular |

La tasa del 18 % (conversación 4, rechazada) no figura: el expediente sigue en 14 %.
