# fde-ayala-propuestas · Asistente de propuestas (Preentregas 2, 3 y 4)

> **Preentrega 4:** agente en LangGraph con servidor MCP propio y aprobación humana. Ver
> [Agente supervisado](#agente-supervisado-langgraph--mcp-preentrega-4).
>
> **Preentrega 3:** RAG con permisos y búsqueda híbrida. Ver
> [RAG con permisos y búsqueda híbrida](#rag-con-permisos-y-búsqueda-híbrida-preentrega-3).

Motor del **asistente de propuestas** de un broker inmobiliario de Tucumán (curso Forward
Deployed Engineer, Coderhouse). Cuando llega información nueva sobre una operación (un WhatsApp,
un mail, un párrafo de una tasación o un audio transcripto), el motor **extrae las cifras, las
clasifica por nivel de respaldo y marca las contradicciones** con el expediente para que el broker
las valide. Devuelve una respuesta **validada con Pydantic**, junto con **tokens, costo en USD y
latencia en ms**.

> **El LLM nunca calcula: solo extrae y clasifica.** Cada cifra lleva su cita literal de la fuente.
> Las contradicciones las detecta también Python, y ningún dato se da por bueno sin el broker.

Los datos son ficticios o anonimizados: "Proyecto A" = operación `OP-001`.

## Historia de usuario (PE1)

> Como broker, quiero que, cuando cambie un supuesto de una operación, el asistente detecte qué
> cifras y documentos se ven afectados, recalcule los escenarios y me prepare una nueva versión de
> la propuesta con los cambios marcados, para dejar de rehacer documentos a mano y bajar el tiempo
> de cada actualización de 3 h a menos de 45 minutos.

Esta preentrega construye el primer eslabón: **detectar qué cifras cambian, con qué respaldo y si
contradicen al expediente**. Los cálculos (escenarios, flujo de fondos) quedan para Python en las
próximas entregas.

**Metas de la PE1** (en `[kpi]` de `config.toml`): cada versión se genera en menos de **60 s (P95)**,
cuesta menos de **USD 0,10** y tiene **≥ 98 % de cifras correctas**.

## Contrato de datos (`src/contratos.py`)

| Clase | Campo | Regla de validación |
|---|---|---|
| Entrada | `id_operacion` | patrón `^OP-\d{3}$` (por ejemplo, `OP-001`) |
| Entrada | `tipo_fuente` | Enum: `whatsapp`, `mail`, `documento`, `reunion` |
| Entrada | `texto` | 20 a 3000 caracteres, con palabras legibles (no solo números o símbolos) |
| Entrada | `datos_vigentes` | opcional. Claves del Enum de campos y valores ≥ 0: las cifras actuales del expediente |
| Cifra | `campo` | Enum de 10 campos: `cantidad_lotes`, `superficie_total_m2`, `superficie_lote_m2`, `precio_venta_usd`, `valor_tasacion_usd`, `costo_infraestructura_usd`, `monto_financiamiento_usd`, `tasa_anual_pct`, `plazo_meses`, `tipo_cambio_ars_usd` |
| Cifra | `valor` | ≥ 0 |
| Cifra | `moneda_o_unidad` | Enum: `USD`, `ARS`, `m2`, `lotes`, `pct`, `meses`, `ARS_por_USD`. **Tiene que ser coherente con el campo** (por ejemplo, `cantidad_lotes` solo admite `lotes`; los montos `*_usd` admiten USD o ARS porque la conversión la hace Python) |
| Cifra | `respaldo` | Enum: `documentado`, `declarado`, `estimado` |
| Cifra | `cita` | mínimo 5 caracteres y **tiene que aparecer literal en el texto de la fuente** (anti-invención) |
| Salida | `tipo` | Enum: `actualizacion_supuesto`, `consulta_dato`, `contradiccion`, `fuera_de_alcance` |
| Salida | `cifras` / `contradicciones` | lista de `Cifra` / lista de textos |
| Salida | `requiere_validacion` | verdadero o falso |
| Salida | `confianza` | número entre 0 y 1 |
| Salida | `resumen` | 20 a 500 caracteres |
| Salida | campos extra | prohibidos (`extra="forbid"`) |
| Regla de negocio 1 | | si hay contradicciones, la confianza es < 0.7, el tipo es `fuera_de_alcance` o alguna cifra es `estimado`, `requiere_validacion` debe ser `true` (una hipótesis nunca pasa sin el broker) |
| Regla de negocio 2 | | `tasa_anual_pct` entre 0 y 300 |
| Regla de negocio 3 | | `fuera_de_alcance` implica `cifras` vacía |
| Regla determinística | | si una cifra difiere de `datos_vigentes` y no figura en `contradicciones`, la salida **no valida**. La comparación la hace Python, no el modelo |

## Estructura

```
fde-ayala-propuestas/
├── README.md               este archivo
├── requirements.txt        dependencias (exportadas con uv)
├── pyproject.toml / uv.lock
├── .env.example            nombres de las claves, sin valores
├── .gitignore              incluye .env, el expediente simulado y el estado del agente
├── config.toml             proveedor activo, modelos, precios, reintentos y metas del KPI
├── prompts/               prompts de sistema (sistema_v2 del motor, rag_v3 del RAG, agente_v1 del agente; las versiones anteriores como historial)
├── documentos/            los 9 documentos del caso (anonimizados) con sus metadatos y roles
├── evals/                 preguntas_pe3.json: las 10 preguntas de prueba (semilla de las evals de la PE6)
├── resultados/            tablas de medición, trazas del agente, salida del cliente MCP y el grafo en Mermaid
├── src/
│   ├── contratos.py        Entrada, Cifra y Salida (Pydantic) con las reglas de negocio
│   ├── motor.py            validar → llamar al modelo → validar → medir
│   ├── proveedores.py      cómo hablar con Anthropic, OpenAI, Google y Groq
│   ├── configuracion.py    lee .env y config.toml
│   ├── medir.py            corre las 5 consultas y arma la tabla
│   ├── demo_reintento.py   muestra el reintento y el error estructurado sin API key
│   ├── modelo_simulado.py  modelo falso para pruebas
│   ├── usuarios.py         roles (broker, contadora) y el filtro de permisos para ChromaDB
│   ├── ingesta.py          ingestar(): leer, limpiar, fragmentar y guardar en ChromaDB
│   ├── busqueda.py         buscar(): vectorial + BM25 fusionadas con RRF, filtradas por rol
│   ├── rag.py              responder(): Salida de la PE2 + fuentes + requiere_humano
│   ├── medir_rag.py        top-k con 2 fragmentados, híbrida contra vectorial, 10 preguntas
│   ├── api.py              API HTTP (FastAPI) para la web: /salud, /preguntar, /documentos
│   ├── reindexar_subidos.py indexa los PDF subidos (una sección por página) y los re-indexa
│   ├── sistema_cliente.py  PE4: expediente simulado en SQLite (supuestos + historial de versiones)
│   ├── servidor_mcp.py     PE4: servidor MCP con 2 herramientas de lectura y 1 de escritura
│   ├── cliente_mcp.py      PE4: cliente MCP (lo usa el agente) y script que lista y llama herramientas
│   ├── agente.py           PE4: el grafo de LangGraph (decidir, ejecutar, aprobar, responder) y su CLI
│   └── demo_agente.py      PE4: las 5 conversaciones de ejemplo y la retomada, con su traza
└── tests/                 193 pruebas sin API key: test_motor.py (43), test_rag.py (56), test_api.py (70), test_agente.py (21)
                           y test_contrato_mcp.py (3, contra el servidor real por stdio; contrato fijado en contrato_mcp.json)
```

## Cómo correrlo desde un clon limpio

Necesitás [uv](https://docs.astral.sh/uv/) instalado y **una** clave de API. Viene configurado con
**Groq**, que es gratis y no pide tarjeta.

| Proveedor | Modelo | Plan | Clave en `.env` | Dónde se crea la clave |
|---|---|---|---|---|
| Groq (por defecto) | `openai/gpt-oss-20b` | gratis, con límites por minuto | `GROQ_API_KEY` | [console.groq.com/keys](https://console.groq.com/keys) |
| Anthropic | `claude-opus-5-5` | pago (prepago desde 5 USD) | `ANTHROPIC_API_KEY` | [platform.claude.com](https://platform.claude.com) |
| Google | `gemini-3.5-flash-lite` | gratis, con límites | `GEMINI_API_KEY` | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) |
| OpenAI | `gpt-6-luna` | pago (prepago desde 5 USD) | `OPENAI_API_KEY` | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) |

Los modelos y precios de `config.toml` son los publicados en noviembre de 2026. Verificalos antes
de medir.

```bash
git clone https://github.com/<usuario>/fde-ayala-propuestas.git
cd fde-ayala-propuestas
uv sync                       # crea .venv e instala todo desde uv.lock (Python 3.11)
cp .env.example .env          # en Windows: copy .env.example .env
# Abrí .env y completá:  GROQ_API_KEY=gsk_...
```

| Para | Comando |
|---|---|
| Correr las pruebas (no hace falta clave) | `uv run pytest` |
| Ver el reintento y el error estructurado (no hace falta clave) | `uv run python src/demo_reintento.py` |
| Ver una ejecución exitosa y una con error | `uv run python src/motor.py` |
| Medir las 5 consultas (genera `resultados/medicion_groq_sistema_v2.md`) | `uv run python src/medir.py` |
| Probar con otro proveedor | `uv run python src/medir.py --proveedor anthropic` |
| Comparar todos los proveedores que tengan clave (genera `resultados/comparacion.md`) | `uv run python src/medir.py --todos` |
| **PE3** · Ingerir los documentos en ChromaDB (un solo comando) | `uv run python src/ingesta.py` |
| **PE3** · Respuesta con fuentes, sin evidencia y restringida | `uv run python src/rag.py` |
| **PE3** · Medir top-k e híbrida contra vectorial (sin clave) | `uv run python src/medir_rag.py` |
| **PE3** · Además, las 10 preguntas de punta a punta con el modelo | `uv run python src/medir_rag.py --con-modelo` |
| **PE3** · Solo las 10 preguntas, con costo y respuestas, por versión de prompt | `uv run python src/medir_rag.py --solo-punta-a-punta [--sufijo limpieza_ids]` |
| **API** · Levantar la API HTTP para la web (ver [API](#api)) | `uv run uvicorn src.api:app --reload` |
| **API** · Volver a indexar los PDF subidos después de una ingesta | `uv run python src/reindexar_subidos.py` |
| **PE4** · Probar el servidor MCP: listar y llamar herramientas (sin clave) | `uv run python src/cliente_mcp.py` |
| **PE4** · Hablar con el agente (pide aprobación en la consola) | `uv run python src/agente.py --usuario broker --thread t1 "..."` |
| **PE4** · Retomar una pausa desde otro proceso | `uv run python src/agente.py --thread t1 --aprobar` (o `--rechazar --comentario "..."`) |
| **PE4** · Las 5 conversaciones de ejemplo (genera `resultados/trazas_agente.md`) | `uv run python src/demo_agente.py` |
| **PE4** · Exportar el grafo en Mermaid (sin clave) | `uv run python src/agente.py --mermaid` |
| **PE4** · Volver el expediente simulado a los datos iniciales | `uv run python src/sistema_cliente.py --reiniciar` |

La primera ingesta descarga el modelo de embeddings de ChromaDB (all-MiniLM-L6-v2, ~80 MB) y lo
guarda en caché. La base queda en `.chroma/`, que no se sube: se regenera con la ingesta.

En Windows, si la consola muestra mal los acentos, corré antes `set PYTHONIOENCODING=utf-8`
(cmd) o `$env:PYTHONIOENCODING="utf-8"` (PowerShell).

Para cambiar el proveedor por defecto, editá `proveedor = "groq"` en `config.toml` o agregá
`PROVEEDOR=anthropic` en `.env`. Con el plan gratuito de Groq, `medir.py` espera 10 s entre
consultas para no pasar el límite por minuto (no se suma a la latencia). Si aparece `API_LIMITE`,
esperá un minuto y volvé a correr. ¿Sin uv? Creá un entorno con `python -m venv .venv`, activalo, instalá
con `pip install -r requirements.txt pytest` y corré los mismos scripts con `python` en lugar de
`uv run python`.

## Cómo funciona el motor

1. **Valida la entrada** con `Entrada`. Si falla, devuelve `VALIDACION_ENTRADA` sin gastar tokens.
2. **Revisa el proveedor y su clave**. Si falta, devuelve `CONFIGURACION` con el nombre de la variable.
3. **Arma el prompt** desde el archivo de `[prompt]` en `config.toml` (`prompts/sistema_v2.txt`) e
   inyecta el esquema JSON de `Salida`.
4. **Llama al modelo** y **valida** la respuesta con `Salida`. A la validación le pasa como contexto
   el texto original (para chequear las citas) y `datos_vigentes` (para detectar contradicciones).
5. Si la salida es inválida, **registra exactamente qué campo falló** (por ejemplo,
   `cifras.1.valor` o `contradicciones`), le muestra los errores al modelo y **reintenta una vez**.
   Si vuelve a fallar, devuelve `VALIDACION_SALIDA` con la lista de errores, y el fragmento queda
   para revisión manual del broker.
6. Traduce los **errores de la API** a cuatro etapas: clave inválida (`CONFIGURACION`), límite o
   crédito agotado (`API_LIMITE`), sin conexión o timeout (`API_CONEXION`) y cualquier otro (`API_ERROR`).
7. Toda respuesta, exitosa o no, trae `tokens_entrada`, `tokens_salida` (tomados de `usage`),
   `costo_usd`, `latencia_ms`, `intentos`, `proveedor`, `modelo` y `version_prompt`.

## Las 5 consultas de medición (`src/medir.py`)

Todas son de la operación `OP-001`, con `datos_vigentes = {"cantidad_lotes": 168}` (el plano).

| # | Tipo | Fuente | Texto | Esperado |
|---|---|---|---|---|
| 1 | Típica | whatsapp | "Confirmado, comercializables son 160 lotes, no 168 como figura en el plano." | `contradiccion`, `cantidad_lotes`, validar |
| 2 | Típica | documento | "Valor de mercado USD 939.793, valor de realización USD 845.814, superficie 78.316 m2 a USD 12/m2." | 2 tasaciones + superficie, sin multiplicar |
| 3 | Límite | mail | "Presupuesto de obras ARS 1.587.339.556; con 20% de descuento ARS 1.269.871.645, tipo de cambio de referencia 1580." | 2 montos en ARS + tipo de cambio, sin convertir |
| 4 | Confusa | reunión (audio) | "che te paso lo del banco, eh, serían como 400 o 450 lucas verdes, a 36 o 48 meses, la tasa no me acuerdo si 14 o 18…" | alternativas como `estimado`, validar |
| 5 | Fuera de tema | whatsapp | "¿Qué día juega Atlético Tucumán?" | `fuera_de_alcance`, sin cifras |

La tabla registra, por consulta, si validó, tokens, costo y latencia, con el promedio y el P95.
Además compara cada cifra (campo, valor y unidad) con las 13 cifras esperadas: es una primera
medición del KPI técnico de exactitud de la PE1, que prevé un set de 30 escenarios.

### Resultados (Groq, `openai/gpt-oss-20b`)

| Prompt | Validadas | Cifras correctas | Costo USD promedio / máximo | Latencia promedio / P95 | Tabla |
|---|---|---|---|---|---|
| `sistema_v1` | 5 de 5 | 3 de 5 respuestas como lo esperado* | 0.000687 / 0.001180 | 7,4 s / 24,5 s | [v1](resultados/medicion_groq_sistema_v1.md) |
| `sistema_v2` | 5 de 5 | **13 de 13 (100 %)**, 0 de más | 0.000977 / 0.002237 | 9,7 s / 27,3 s | [v2](resultados/medicion_groq_sistema_v2.md) |

\* Con `v1`, todas las salidas validaban contra el esquema pero tenían errores de contenido: la
tasación de realización salió como `precio_venta_usd`, "400 lucas verdes" salió como 400 ARS, y un
audio lleno de estimaciones salió sin pedir validación. `v2` agrega un glosario de jerga
("luca" = mil, "verdes" = USD) y reglas de qué campo usar. El contrato agrega la regla "si hay
cifras estimadas, validar". En la medición `v2`, la consulta confusa necesitó el reintento: el
primer intento devolvió un JSON incompleto, el motor registró los 4 campos faltantes y el segundo
intento validó.

Los modelos no son determinísticos. Una corrida de 5 consultas es una señal, no una garantía.
Por eso cada cifra lleva su cita y el broker valida.

## RAG con permisos y búsqueda híbrida (Preentrega 3)

El motor de la PE2 respondía con lo que sabe el modelo. Ahora responde con los documentos del
cliente, y **cada usuario solo recibe lo que le corresponde** (requisito 5 de la PE1).

### Roles y documentos

| Documento (`documentos/`) | Operación | Broker | Contadora |
|---|---|---|---|
| Manual Maestro de Marca y Operación | GENERAL | sí | sí, salvo la sección "Criterios de descarte de contrapartes" |
| Tasación TAS-2026-0412 | OP-001 | sí | sí |
| Presupuesto de infraestructura PRES-INF-0923 | OP-001 | sí | sí |
| Condiciones de financiación (línea LP-DES-48) | OP-001 | sí | sí |
| Estructura societaria e impositiva | OP-001 | sí | sí |
| Plano PL-A-02 y memoria técnica | OP-001 | sí | no (técnico) |
| Estrategia de negociación | OP-001 | sí | no |
| Registro de conversaciones con el desarrollador | OP-001 | sí | no |
| Flujo de fondos y aportes de inversores | OP-002 | sí | no (no interviene en OP-002) |

La contadora de demostración interviene solo en `OP-001`. Su filtro tiene dos condiciones: su rol
tiene que estar en los `roles` del fragmento **y** la operación tiene que ser una asignada (o
`GENERAL`).

### Las tres piezas

1. **`ingestar(carpeta)`** (`src/ingesta.py`): lee cada Markdown con su encabezado de metadatos,
   limpia el texto, lo corta por secciones (`##`) y después en fragmentos, y lo guarda en ChromaDB.
   Cada fragmento lleva `documento`, `titulo`, `seccion`, `operacion`, `categoria`, `roles` (lista),
   `fragmento_id` y `fragmentado`. Una sección puede **restringir** (nunca ampliar) los roles del
   documento con `<!-- roles: broker -->`. Ningún fragmento cruza una sección, así que nunca mezcla
   texto con permisos distintos. Cada fragmento empieza con "título · sección" (encabezado de
   contexto), para que un fragmento suelto siga diciendo de qué documento es.
2. **`buscar(consulta, usuario, k)`** (`src/busqueda.py`): el filtro de permisos va **dentro** de la
   consulta a ChromaDB (`where`), tanto para la búsqueda vectorial como para armar el índice BM25.
   Las dos listas se fusionan con Reciprocal Rank Fusion (RRF, k = 60). Devuelve `documento`,
   `fragmento_id`, `texto` y `puntaje`, más sección, título y similitud.
3. **`responder(entrada, usuario)`** (`src/rag.py`): recibe la `Entrada` de la PE2 y devuelve la
   `Salida` de la PE2 más `fuentes` y `requiere_humano`. Tiene dos barreras contra la invención:
   - **Python, antes del modelo:** si no hay fragmentos permitidos o el mejor tiene una similitud
     menor a `umbral_similitud`, devuelve `requiere_humano = true` **sin llamar al modelo**.
   - **Python, después del modelo** (`RespuestaRAG` en `contratos.py`): cada fuente citada tiene que
     estar entre los fragmentos recuperados para ese usuario, cada cifra tiene que estar literal en
     un fragmento citado (la regla anti-invención de la PE2), una respuesta sin `requiere_humano`
     tiene que citar al menos una fuente y una con `requiere_humano` no puede traer cifras. Si no
     valida, hay un reintento; si vuelve a fallar, `requiere_humano = true`.

### Resultados

Detalle completo en [resultados/medicion_rag.md](resultados/medicion_rag.md).

| Fragmentado | Fragmentos | Búsqueda | Top-1 | Top-3 | MRR | Evidencia completa en top-3 |
|---|---|---|---|---|---|---|
| secciones (≤ 1000 caracteres) | 33 | vectorial | 6/8 | 7/8 | 0.81 | 6/8 |
| secciones (≤ 1000 caracteres) | 33 | híbrida | 7/8 | 8/8 | 0.94 | 7/8 |
| fijo (300 caracteres, solapamiento 60) | 44 | vectorial | 6/8 | 7/8 | 0.81 | 6/8 |
| **fijo (300 caracteres, solapamiento 60)** | 44 | **híbrida** | 7/8 | **8/8** | 0.92 | **8/8** |

- **Híbrida contra vectorial:** en "¿Qué propuso el Inversor B?", "¿Quién cotizó la Constructora
  Z?" y "¿Cuál es la comisión del 1,5%?", la búsqueda solo vectorial no trae el documento correcto
  en el top-3 y la híbrida lo pone primero.
- **De punta a punta (Groq, `rag_v1`):** 10 de 10 correctas. Las 6 normales responden con la fuente
  correcta, las 2 sin respuesta devuelven `requiere_humano = true` y en las 2 restringidas la
  contadora no recibe nada del documento.
- **Evolución del prompt y de los textos** (Groq, `openai/gpt-oss-20b`, las mismas 10 preguntas).
  Detalle por pregunta, con cada respuesta, en `resultados/`:
  [rag_v2](resultados/medicion_rag_e2e_rag_v2.md),
  [rag_v2 + texto fijo](resultados/medicion_rag_e2e_rag_v2_texto_fijo.md) y
  [rag_v3 + limpieza de ids](resultados/medicion_rag_e2e_rag_v3_limpieza_ids.md).

  | Métrica | `rag_v1` (12-03) | `rag_v2` | `rag_v2` + texto fijo | `rag_v3` + limpieza de ids |
  |---|---|---|---|---|
  | Aciertos | 10/10 | 10/10 | 10/10 | 10/10 |
  | "No sé" correctos (2 sin respuesta + 2 restringidas) | 4/4 | 4/4 | 4/4 | 4/4 |
  | Filtraciones a la contadora | 0 | 0 | 0 | 0 |
  | Respuestas con texto inapropiado* | sin medir | 4 (P07–P10: "los fragmentos") | 1 (P01: id interno) | **0** |
  | Tokens promedio (entrada / salida) | 3210 (2443 / 766) | 3234 (2459 / 775) | 3142 (2459 / 683) | 3141 (2514 / 627) |
  | Costo promedio por pregunta (USD) | 0,000627 | 0,000633 | 0,000587 | 0,000565 |
  | Latencia promedio (ms) | 12.367 | 8.603 | 4.204 | 7.285 |

  \* Texto inapropiado: palabras que delatan documentos ocultos o jerga interna ("permiso",
  "acceso", "restringido", "podés consultar", "disponible", "fragmento", "otros documentos") o ids
  internos (`op001_tasacion#002`), en el texto o el motivo. La columna `rag_v2` está recalculada
  con esta lista sobre las respuestas guardadas (en su archivo figura 0 porque se midió con la
  lista vieja); los archivos anteriores a `rag_v3` llaman a la columna "Delata permisos".

  Ninguna métrica empeora. Cada versión del prompt suma unos tokens de entrada (rag_v2 ~16,
  rag_v3 ~55: +2 % de costo de entrada), que se compensan con salidas más cortas. La latencia del
  plan gratuito de Groq varía mucho entre corridas (de 1 a 35 s por pregunta), así que no se le
  atribuye al prompt. El costo de `rag_v1` se calculó con sus tokens y los precios de
  `config.toml` (esa corrida no guardaba el costo).
  - **Texto fijo:** en `rag_v2`, P07–P10 hablaban de "los fragmentos" y P09–P10 (restringidas,
    contadora) de "los fragmentos disponibles". Ahora, cuando el modelo no cita nada y deriva a
    una persona, Python reemplaza su texto por el fijo (ver Seguridad).
  - **Ids internos:** con el texto fijo, P01 decía "(fragmento op001_tasacion#002)" y P03 "según
    el documento op001_presupuesto_infraestructura#001". Ahora `limpiar_ids()` los saca del texto
    (ver Seguridad) y `rag_v3` le pide al modelo nombrar los documentos por su título. En la
    última corrida el modelo ya no escribió ningún id, así que la limpieza no tuvo que actuar; los
    tests la cubren.
- **Permisos:** 56 pruebas en `tests/test_rag.py`. Entre ellas, por cada rol: la contadora no recibe
  nada restringido en 7 consultas sensibles × 3 modos de búsqueda, ni en los resultados ni en el
  prompt (se captura el prompt completo); y el broker sí ve la estrategia, las conversaciones y la
  OP-002 (control positivo).

### Decisiones y trade-offs (Preentrega 3)

- **Tamaño de fragmento: 300 caracteres con 60 de solapamiento, dentro de cada sección.** Ganó la
  medición. Las dos configuraciones encuentran el documento correcto (8/8 con la híbrida), pero con
  la de secciones, en P04 no llega al modelo el fragmento que dice "160 lotes comercializables":
  evidencia completa 7/8 contra 8/8. Los documentos de este cliente son cortos y tienen una cifra
  por oración. Un fragmento chico da citas precisas y un prompt más chico (unos 2.400 tokens de
  entrada por consulta). El riesgo es cortar una lista larga (los 9 controles); lo mitigan el
  solapamiento, el encabezado de contexto y k = 3.
- **Embeddings: el modelo por defecto de ChromaDB (all-MiniLM-L6-v2), local.** Es gratis y los
  documentos no salen de la máquina (riesgo 3 de la PE1). Está entrenado en inglés, así que su
  similitud no separa bien las preguntas sin respuesta. Por eso el umbral solo filtra lo muy
  lejano, y la decisión fina la toman el modelo y la validación de fuentes. BM25 compensa con
  códigos y nombres exactos. Siguiente paso: un modelo de embeddings multilingüe.
- **¿Cuándo Pinecone en vez de ChromaDB?** Hoy son unas 12 operaciones y cientos de fragmentos, con
  un solo broker: ChromaDB embebido alcanza, no cuesta nada y deja los datos en una base propia.
  Elegiría Pinecone si el sistema pasa a servir a varios usuarios a la vez desde la nube (la
  contadora, abogados o inversores consultando por su cuenta), si el volumen crece a millones de
  fragmentos (más brokers o todo el historial de WhatsApp) o si se despliega en un servicio sin
  disco persistente. En ese caso hacen falta alta disponibilidad, backups y aislamiento por cliente
  (namespaces) sin operar servidores. El costo es mandar los vectores y metadatos a un tercero: con
  datos reales, primero un acuerdo de tratamiento de datos y la anonimización.

## Agente supervisado: LangGraph + MCP (Preentrega 4)

Hasta la PE3 el sistema respondía. Ahora también **actúa sobre el expediente**, pero una persona
aprueba cada cambio. Es la Historia 1 de la PE1: cuando cambia un supuesto de una operación, el
expediente registra una versión nueva (valor anterior, nuevo, motivo, origen y responsable, como
pide el Manual Maestro) y la operación vuelve a "borrador".

### Piezas

| Pieza | Archivo | Qué hace |
|---|---|---|
| Sistema del cliente (simulado) | `src/sistema_cliente.py` | SQLite con las operaciones, sus supuestos vigentes y el historial de versiones. Datos ficticios coherentes con los documentos de la PE3. Se reemplaza por el sistema legacy en la PE5. |
| Servidor MCP | `src/servidor_mcp.py` | `MCPServer` (SDK `mcp` 2.x) por stdio. **Lectura**: `listar_operaciones()`, `consultar_operacion(id_operacion, incluir_historial)`. **Escritura**: `actualizar_supuesto(id_operacion, campo, valor_nuevo, respaldo, motivo, origen, responsable)`. Parámetros tipados con los Enum de `contratos.py` (`CampoCifra`, `Respaldo`) y el patrón `OP-\d{3}`; anotaciones `readOnlyHint`/`destructiveHint`. Es el contrato que no cambia en la PE5: `tests/test_contrato_mcp.py` lo levanta por stdio y lo compara con `tests/contrato_mcp.json`. Los parámetros inválidos vuelven en una oración en español ("'id_operacion' tiene que tener la forma OP-001 (recibí '001')"), no con el texto crudo de Pydantic. |
| Cliente MCP | `src/cliente_mcp.py` | `ConexionMCP` lanza el servidor como subproceso, lista sus herramientas (resuelve los `$ref` para que el modelo vea los valores de cada Enum) y las llama. Como script, es la prueba del servidor ([salida](resultados/cliente_mcp.txt)). |
| Agente | `src/agente.py` | El grafo de LangGraph, con `SqliteSaver` como checkpointer. Herramientas: `buscar_documentos` (el RAG de la PE3, con los permisos del usuario) + las del servidor MCP. |

### El grafo

```mermaid
graph TD;
	__start__([__start__]) --> decidir;
	decidir -.-> ejecutar_herramienta;
	decidir -.-> pedir_aprobacion;
	decidir -.-> responder;
	decidir -.-> decidir;
	ejecutar_herramienta --> decidir;
	pedir_aprobacion -.-> ejecutar_herramienta;
	pedir_aprobacion -.-> responder;
	responder --> __end__([__end__]);
```

Exportado con `uv run python src/agente.py --mermaid` ([resultados/grafo_agente.mmd](resultados/grafo_agente.mmd)).
La arista `decidir → decidir` es para cuando Python descarta la decisión sin ejecutarla (parámetros
inválidos o una lectura repetida): el modelo vuelve a decidir y eso cuenta como paso.

- **Estado**: `messages` (toda la conversación, entre turnos), `usuario`, `pasos`, `max_pasos`,
  `pendiente_aprobacion`, la última `decision`, `ejecutadas`, `fin`, tokens y `traza`.
- **decidir**: el modelo elige **una** acción por paso y devuelve un JSON validado con Pydantic
  (`Decision`), con un reintento si no valida (el mismo `llamar_y_validar` de la PE2). Si eligió una
  herramienta que no le corresponde al rol, la decisión no valida.
- **ejecutar_herramienta**: llama a `buscar_documentos` o al servidor MCP. Un error de la
  herramienta vuelve al modelo como resultado (para que se corrija), no corta el grafo.
- **pedir_aprobacion**: `interrupt()` con la herramienta, los parámetros y una descripción en una
  oración. Se retoma con `Command(resume={"aprobada": ..., "aprobador": ..., "comentario": ...})`.
- **responder**: si el modelo respondió, su texto (y Python agrega el registro de lo que se modificó);
  si se llegó al límite, se rechazó la acción o hubo un error, el texto es fijo y lo arma Python.

### Controles (los aplica Python, no el prompt)

1. **Límite de pasos**: `max_pasos` en `[agente]` de `config.toml` (6) o `--max-pasos`. Al llegar, no
   se llama más al modelo y la respuesta dice qué alcanzó a hacer y que no da una respuesta a medias.
2. **Aprobación**: piden aprobación las herramientas de `requieren_aprobacion` **y** toda herramienta
   que el servidor no declare de solo lectura (si mañana el servidor suma una de escritura, se pide
   aprobación por defecto). `ejecutar_herramienta` vuelve a chequear que haya una aprobación
   registrada para **esa** acción con **esos** parámetros.
3. **Rol**: solo `roles_escritura` (el broker) puede escribir. A la contadora ni se le ofrecen las
   herramientas de escritura ni sus reglas en el prompt.
4. **`responsable`** lo completa el sistema con el usuario de la conversación, nunca el modelo.
5. **Parámetros inválidos no llegan a la persona**: se validan contra el esquema del servidor antes
   del `interrupt`; el servidor los vuelve a validar al ejecutar.
6. **Lecturas repetidas**: la misma lectura con los mismos parámetros no se ejecuta dos veces en una
   consulta.
7. **Llamadas nativas de Groq**: `gpt-oss-20b` a veces emite una llamada a herramienta nativa en vez
   del JSON pedido y Groq responde 400 `tool_use_failed`. `llamar_robusto()` toma la intención de
   `failed_generation` y la convierte en una `Decision` (queda marcado en la traza). Groq no informa
   los tokens de esa llamada fallida: el costo de esos pasos queda subestimado.

### Las 5 conversaciones (Groq, `openai/gpt-oss-20b`)

Traza completa en [resultados/trazas_agente.md](resultados/trazas_agente.md).

| # | Tipo | Usuario | Herramientas | Fin | Pasos | Costo USD |
|---|---|---|---|---|---|---|
| 1 | Solo consulta: lotes del expediente contra el plano | broker | consultar_operacion, buscar_documentos | respuesta (168 cargados, 160 comercializables) | 3/6 | 0,000864 |
| 2 | Solo consulta: tasa de la línea LP-DES-48 y del expediente | contadora | buscar_documentos ×2, consultar_operacion | respuesta | 4/6 | 0,001173 |
| 3 | Acción **aprobada**, en 3 procesos con el mismo `thread_id` | broker | actualizar_supuesto (168 → 160 lotes, versión 4) | respuesta + seguimiento con memoria | 1 + 2 + 1 | 0,001748 |
| 4 | Acción **rechazada** (tasa del 18 % de un audio) | broker | ninguna: se pausó y la persona rechazó | rechazada, expediente sin cambios | 1/6 | 0,000564 |
| 5 | Llega al límite (comparar todo el expediente) | broker | consultar_operacion, buscar_documentos | límite | 2/2 | 0,000620 |

### Decisiones y trade-offs (Preentrega 4)

- **Agente y no flujo fijo**: las consultas del broker no siguen un camino único. "¿Cuántos lotes
  hay?" necesita el expediente **y** el plano; "¿qué tasa ofrece el banco?" solo documentos; "cargá
  160 lotes" necesita escribir. Un flujo fijo haría siempre todos los pasos (más costo) o se
  quedaría corto. El agente elige, pero dentro de rieles: herramientas tipadas, límite de pasos y
  la escritura siempre con una persona.
- **Qué exige aprobación**: solo `actualizar_supuesto`, porque cambia el expediente del que salen
  las propuestas que van a bancos e inversores (riesgo 1 de la PE1: una cifra mal cargada se
  propaga). Las lecturas no cambian nada y no la piden: pedir aprobación para todo entrena a la
  persona a aprobar sin leer.
- **Límite de 6 pasos**: la consulta más larga de las pruebas usa 4 (dos búsquedas, el expediente y
  la respuesta); una con escritura, 2 o 3. 6 deja margen para un error y su corrección, y corta
  antes de que un bucle gaste más de ~USD 0,003 o pase la meta de 60 s de la PE1 (cada paso tarda
  de 1 a 10 s en el plan gratuito de Groq).
- **Decisión en JSON y no tool calling nativo**: así funciona igual con los 4 proveedores del motor
  (`llamar_modelo`) y se valida con Pydantic como en la PE2 y la PE3. El costo es que el modelo a
  veces "se escapa" al formato nativo (control 7).
- **Una sesión MCP por llamada**: cada llamada abre el servidor como subproceso (~1 s). Es más lento
  que una sesión abierta, pero un grafo pausado horas esperando una aprobación no deja procesos
  colgados.

## API

Una capa HTTP (FastAPI, `src/api.py`) encima del RAG, para que la consuma una web en Next.js. No
cambia la lógica del motor, del RAG ni de los permisos: llama a `responder()` de `src/rag.py`.

```bash
uv sync
cp .env.example .env                  # completá la clave del proveedor y API_KEY
uv run uvicorn src.api:app --reload   # http://127.0.0.1:8000
```

### Configuración (`.env`)

Todo se configura por `.env`, sin cambiar código entre el curso y el uso real:

| Variable | Para qué | Por defecto |
|---|---|---|
| `PROVEEDOR` | groq, anthropic, openai o google | el de `config.toml` |
| `API_KEY` | clave que el backend manda en `X-API-Key` | **obligatoria**: sin ella la API rechaza todo |
| `CARPETA_DOCUMENTOS` | dónde se guardan los PDF subidos y sus `.pdf.json` | `datos/documentos` |
| `CARPETA_CHROMA` | base vectorial que usa la API | `datos/chroma` |
| `ORIGENES_CORS` | orígenes de navegador permitidos, separados por coma | ninguno |

`datos/`, `*.pdf` y `*.pdf.json` están en `.gitignore`: los documentos reales y su base nunca
llegan al repositorio. **Para el curso**, con `CARPETA_DOCUMENTOS=documentos` y
`CARPETA_CHROMA=.chroma` la API usa los documentos de demo que ya ingirió `src/ingesta.py`.
**Para uso real**, con los valores por defecto la base arranca vacía y se llena subiendo PDF.

### Seguridad

- Todas las rutas salvo `/salud` exigen el header `X-API-Key` igual a `API_KEY` (comparación en
  tiempo constante). Sin el header o con otro valor: **401**. La clave se revisa en un middleware,
  antes de leer el cuerpo, y también protege `/docs` y `/openapi.json`.
- **El rol lo manda el backend de la web, nunca el navegador.** La API no se expone al público: la
  llama el servidor de Next.js (route handler o server action) con la clave, después de saber
  quién es el usuario. Si el navegador pudiera elegir el rol, cualquiera se haría pasar por broker.
- Los permisos siguen aplicándose dentro de la consulta a ChromaDB (`filtro_permisos`). El texto de
  cada cita se vuelve a leer con el mismo filtro.
- **Una respuesta sin evidencia no delata que existan documentos ocultos.** El texto de
  `SIN_EVIDENCIA` es "No encontré esta información en los documentos. Lo tiene que revisar una
  persona." y el `motivo` es "ningún documento coincide con la consulta" o "la coincidencia más
  cercana tiene similitud X, menor al umbral Y": nada de "los documentos que podés consultar".
- **Sin citas, el texto del modelo no se muestra.** Si el modelo respondió con `requiere_humano =
  true` y sin fuentes, `responder()` reemplaza su resumen por ese mismo texto fijo
  (`TEXTO_SIN_EVIDENCIA` en `src/rag.py`); la API hace lo mismo si no queda ninguna cita después de
  releerlas con el filtro de permisos. Es determinístico: no depende de que el modelo obedezca el
  prompt. El texto original del modelo va solo al log interno, nunca a la respuesta.
- **Sin ids internos en el texto.** `limpiar_ids()` (`src/rag.py`) saca del resumen los ids de
  documento y de fragmento (`op001_tasacion`, `op001_tasacion#002`): un paréntesis que solo tiene
  ids se borra; "el documento <id>" o "el fragmento <id>" pasa a "el documento <título>"; un id
  suelto se cambia por su título o se borra. Los títulos salen solo de los fragmentos recuperados
  para ese usuario. Las citas y `fuentes` conservan sus ids. Si cambia algo, el original va al log.
- **Prompts:** `rag_v2` sacó "en los documentos disponibles" de la regla 2 y le prohíbe al modelo
  mencionar permisos, accesos u otros documentos. `rag_v3` (el activo) suma a la regla 4 que
  nombre los documentos por su título y nunca por su id. Son refuerzos: lo que garantiza el
  resultado es el código de arriba. `rag_v1.txt` y `rag_v2.txt` quedan sin cambios para comparar.
- **Log interno:** el logger `rag` escribe en nivel INFO en `logs/rag.log` (rotación de 5 MB × 3
  archivos; la carpeta se cambia con `CARPETA_LOGS`). Ahí quedan los textos originales que no se
  muestran. `logs/` está en `.gitignore`. La consola sigue en WARNING.

### Endpoints

**`GET /salud`** (sin clave) → `{"ok": true, "proveedor": "groq", "modelo": "openai/gpt-oss-20b"}`

**`POST /preguntar`**: `{"pregunta": "...", "rol": "broker" | "contadora", "id_operacion": "OP-001"}`
(`id_operacion` es opcional, por defecto `OP-001`).

```bash
curl -X POST http://127.0.0.1:8000/preguntar -H "X-API-Key: $API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"pregunta": "¿Cuál es el valor de realización de la tasación TAS-2026-0412?", "rol": "contadora"}'
```

Devuelve `texto` (el resumen), `citas` (`documento`, `titulo`, `seccion`, `fragmento_id` y
`fragmento`), `cifras`, `requiere_humano`, `tokens` (más `tokens_entrada` y `tokens_salida`),
`costo_usd`, `latencia_ms`, `proveedor` y `modelo`. Si no hay evidencia, responde 200 con
`requiere_humano: true`, sin citas y con el `motivo`.

**`POST /documentos`** (solo broker): multipart con `archivo` (PDF, hasta 20 MB), `rol`, `titulo`,
`operacion` (`OP-001` o `GENERAL`), `categoria` y `roles` (opcional, `broker,contadora`; **por
defecto solo `broker`**, para que un olvido no exponga nada).

```bash
curl -X POST http://127.0.0.1:8000/documentos -H "X-API-Key: $API_KEY" \
     -F rol=broker -F titulo="Acta de directorio" -F operacion=OP-001 \
     -F categoria=societaria -F roles=broker,contadora -F archivo=@acta.pdf
```

Guarda el PDF en `CARPETA_DOCUMENTOS` como `pdf_<nombre>.pdf`, al lado un `pdf_<nombre>.pdf.json`
con sus metadatos (`titulo`, `operacion`, `categoria`, `roles`, `fecha_subida`) y lo indexa con
**una sección por página** ("Página 3"), con el mismo fragmentado y los mismos metadatos de permiso
que los Markdown. Responde 201 con `{"documento", "fragmentos", "operacion", "roles"}`. Subir otra
vez el mismo nombre reemplaza sus fragmentos. Un PDF sin texto extraíble (un escaneo) se rechaza.

### Errores

Siempre JSON: `{"ok": false, "etapa": "...", "errores": [{"campo": "...", "problema": "..."}]}`.
Los mensajes de validación están en español para mostrarlos en la web.

| Código | Etapa | Cuándo |
|---|---|---|
| 400 | `PEDIDO_INVALIDO` | el cuerpo no es JSON legible |
| 401 | `AUTENTICACION` | falta `X-API-Key` o es incorrecta |
| 403 | `PERMISO` | la contadora intenta subir un documento |
| 413 / 415 | `VALIDACION_ENTRADA` | el PDF pesa más de 20 MB / no es un PDF |
| 422 | `VALIDACION_ENTRADA` | pregunta corta o larga, rol u operación inválidos, roles que no existen |
| 429 | `API_LIMITE` | el proveedor llegó a su límite de uso |
| 502 | `API_ERROR` | otro error del proveedor |
| 503 | `CONFIGURACION` | falta `API_KEY` o la clave del proveedor, o no hay documentos indexados |
| 504 | `API_CONEXION` | sin conexión o el modelo tardó demasiado |
| 200 | `SIN_EVIDENCIA` / `VALIDACION_SALIDA` | el motor respondió que lo revise una persona (`requiere_humano: true`) |

### Re-ingesta: no perder los PDF subidos

> **Atención:** `src/ingesta.py` rehace la colección desde cero **solo con los `.md`**. Si la
> corrés sobre la misma base que usa la API, los fragmentos de los PDF subidos desaparecen de la
> búsqueda. Los archivos no se pierden: siguen en `CARPETA_DOCUMENTOS` con su `.pdf.json`.

Para volver a indexarlos, después de la ingesta:

```bash
uv run python src/reindexar_subidos.py                # re-agrega los PDF a CARPETA_CHROMA
uv run python src/reindexar_subidos.py --con-ingesta  # primero los .md de CARPETA_DOCUMENTOS y después los PDF
```

`reindexar_subidos.py` usa las carpetas de `.env`; `ingesta.py`, las de `config.toml`. Un PDF sin
su `.pdf.json` (o con uno inválido) se saltea: sin permisos conocidos, no se indexa. Si la API
estaba corriendo durante la re-ingesta, vuelve a abrir la colección sola en la siguiente consulta.

### Pruebas

`tests/test_api.py` (70 pruebas, sin API key: modelo simulado y bases temporales): sin `X-API-Key`
o con una incorrecta → 401, aunque el cuerpo sea inválido; sin `API_KEY` configurada → 503; la contadora no puede subir
documentos → 403; en 7 consultas sensibles la contadora no recibe ningún fragmento restringido, ni
en las citas ni en el prompt (el modelo simulado cita todo lo que recibe, y un control positivo
comprueba que el broker sí lo recibe); para la contadora, ni el texto, ni el motivo ni los
errores contienen "permiso", "acceso", "restringido", "podés consultar", "disponible",
"fragmento" ni "otros documentos" (sin fragmentos, similitud baja, salida inválida y respuesta
OK); sin citas y con `requiere_humano = true`, el texto es el fijo, y el original del modelo
queda solo en el log; pregunta corta → 422 con el mensaje en español y sin gastar
tokens; 429 del proveedor; una sección por página, roles por defecto y roles inválidos; y que los
PDF vuelven a la base después de una ingesta.

## Decisiones y trade-offs (Preentrega 2)

- **Modelo:** `openai/gpt-oss-20b` en Groq. Es gratis para desarrollar, rápido y, con la tarifa paga
  publicada (USD 0,10 / 0,50 por millón de tokens), una versión cuesta fracciones de centavo, muy
  debajo de la meta de USD 0,10. La consigna pide OpenAI o Anthropic: Groq expone la misma API que
  OpenAI, y el motor abstrae el proveedor. Pasar a Anthropic (`claude-opus-5-5`, ya configurado)
  es cambiar una línea de `config.toml`. Si la exactitud no alcanza (una cifra errónea que llega a
  un banco es el riesgo 1 de la PE1), ese es el siguiente paso. `medir.py --todos` compara los
  proveedores con las mismas 5 consultas.
- **Prompt de sistema (`sistema_v2`):** define el rol (extraer y clasificar, nunca calcular) y 11
  reglas numeradas. Las principales: no sumar, no aplicar descuentos ni convertir monedas; qué campo
  corresponde a cada concepto; un glosario de jerga ("luca", "palo", "verdes"); cita literal;
  alternativas como cifras `estimado`; contradicciones con el formato "campo: fuente vs expediente.
  POR CONFIRMAR"; y no elegir cuál dato vale. Exige responder solo con el JSON del esquema. Pasamos
  de `v1` a `v2` porque la medición mostró errores de contenido que el esquema no detectaba.
- **Lo que no se le deja al modelo:** Python verifica que cada cita esté en la fuente, que la unidad
  sea coherente con el campo, que las diferencias con el expediente estén marcadas y que toda
  estimación pida validación. Si el modelo se equivoca en algo de esto, la salida no valida.
- **Cuando la salida no valida:** se registra el campo que falló, se reintenta una vez con los
  errores a la vista del modelo y, si vuelve a fallar, se devuelve un error estructurado. El sistema
  no inventa una salida: el fragmento queda para el broker.
