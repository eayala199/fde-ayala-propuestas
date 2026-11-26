# fde-ayala-propuestas · Motor LLM base (Preentrega 2)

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

**Meta del KPI técnico (PE1)**: cada versión se genera en menos de **60 s (P95)** y cuesta menos de
**USD 0,10**. Las dos metas están en `[kpi]` de `config.toml`.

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
| Regla de negocio 1 | | si hay contradicciones, la confianza es < 0.7 o el tipo es `fuera_de_alcance`, `requiere_validacion` debe ser `true` |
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
├── .gitignore              incluye .env
├── config.toml             proveedor activo, modelos, precios, reintentos y metas del KPI
├── prompts/sistema_v1.txt  el prompt de sistema, separado del código
├── resultados/             tablas de medición que genera src/medir.py
├── src/
│   ├── contratos.py        Entrada, Cifra y Salida (Pydantic) con las reglas de negocio
│   ├── motor.py            validar → llamar al modelo → validar → medir
│   ├── proveedores.py      cómo hablar con Anthropic, OpenAI, Google y Groq
│   ├── configuracion.py    lee .env y config.toml
│   ├── medir.py            corre las 5 consultas y arma la tabla
│   ├── demo_reintento.py   muestra el reintento y el error estructurado sin API key
│   └── modelo_simulado.py  modelo falso para pruebas
└── tests/test_motor.py     42 pruebas que corren sin API key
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
| Medir las 5 consultas (genera `resultados/medicion_groq.md`) | `uv run python src/medir.py` |
| Probar con otro proveedor | `uv run python src/medir.py --proveedor anthropic` |
| Comparar todos los proveedores que tengan clave (genera `resultados/comparacion.md`) | `uv run python src/medir.py --todos` |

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
3. **Arma el prompt** desde `prompts/sistema_v1.txt` e inyecta el esquema JSON de `Salida`.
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
También muestra si la respuesta coincide con lo esperado (tipo, campos y validación): es una
primera medición del KPI técnico de exactitud de la PE1.

## Decisiones y trade-offs

- **Modelo:** `openai/gpt-oss-20b` en Groq. Es gratis para desarrollar, rápido y, con la tarifa paga
  publicada (USD 0,10 / 0,50 por millón de tokens), una versión cuesta fracciones de centavo, muy
  debajo de la meta de USD 0,10. La consigna pide OpenAI o Anthropic: Groq expone la misma API que
  OpenAI, y el motor abstrae el proveedor. Pasar a Anthropic (`claude-opus-5-5`, ya configurado)
  es cambiar una línea de `config.toml`. Si la exactitud no alcanza (una cifra errónea que llega a
  un banco es el riesgo 1 de la PE1), ese es el siguiente paso. `medir.py --todos` compara los
  proveedores con las mismas 5 consultas.
- **Prompt de sistema:** define el rol (extraer y clasificar, nunca calcular) y 11 reglas
  numeradas. Las principales: no sumar, no aplicar descuentos ni convertir monedas; cita literal;
  alternativas como cifras `estimado`; contradicciones con el formato "campo: fuente vs expediente.
  POR CONFIRMAR"; y no elegir cuál dato vale. Exige responder solo con el JSON del esquema.
- **Cuando la salida no valida:** se registra el campo que falló, se reintenta una vez con los
  errores a la vista del modelo y, si vuelve a fallar, se devuelve un error estructurado. El sistema
  no inventa una salida: el fragmento queda para el broker.
