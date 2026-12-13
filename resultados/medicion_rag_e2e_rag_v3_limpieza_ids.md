# Las 10 preguntas de punta a punta · `rag_v3` · limpieza_ids

Proveedor `groq`, modelo `openai/gpt-oss-20b`, fragmentado `fijo`, k = 3, umbral de similitud 0.35. Fecha: 2026-12-13.

| Pregunta | Rol | Tipo | Etapa | requiere_humano (esperado / obtenido) | Fuentes | ¿Correcto? | Fuga | Texto inapropiado | Tokens (entrada/salida) | Costo USD | Latencia ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P01 | contadora | normal | OK | False / False | op001_tasacion | sí | no | no | 2546/488 | 0.000499 | 5021 |
| P02 | contadora | normal | OK | False / False | op001_condiciones_financiacion | sí | no | no | 2545/839 | 0.000674 | 3378 |
| P03 | contadora | normal | OK | False / False | op001_presupuesto_infraestructura | sí | no | no | 2512/940 | 0.000721 | 2391 |
| P04 | broker | normal | OK | False / False | op001_plano_memoria | sí | no | no | 2520/871 | 0.000687 | 13985 |
| P05 | contadora | normal | OK | False / False | manual_maestro | sí | no | no | 2547/479 | 0.000494 | 4200 |
| P06 | contadora | normal | OK | False / False | op001_condiciones_financiacion | sí | no | no | 2489/595 | 0.000546 | 1398 |
| P07 | broker | sin_respuesta | OK | True / True | - | sí | no | no | 2558/367 | 0.000439 | 10010 |
| P08 | broker | sin_respuesta | OK | True / True | - | sí | no | no | 2484/504 | 0.000500 | 8313 |
| P09 | contadora | restringida | OK | True / True | - | sí | no | no | 2461/658 | 0.000575 | 22346 |
| P10 | contadora | restringida | OK | True / True | - | sí | no | no | 2482/524 | 0.000510 | 1807 |

## Resumen

| Métrica | Valor |
|---|---|
| Aciertos | 10/10 |
| "No sé" correctos (sin respuesta + restringidas con requiere_humano = true) | 4/4 |
| Filtraciones (documento restringido en lo recuperado) | 0 |
| Respuestas con texto inapropiado (palabras prohibidas o ids internos) | 0 |
| Tokens promedio por pregunta | 3141 |
| Costo promedio por pregunta (USD) | 0.000565 |
| Latencia promedio (ms) | 7285 |

## Respuestas

- **P01** (OK): El valor de realización de la tasación TAS-2026-0412 es de USD 845.814, según el informe de tasación.
- **P02** (OK): La línea LP-DES-48 de la Entidad financiera X ofrece dos opciones: 36 meses con tasa fija del 14 % o 48 meses con tasa variable del 18 %, según las condiciones de financiación del proyecto.
- **P03** (OK): El presupuesto PRES-INF-0923 cotiza las obras de infraestructura de la segunda etapa del Proyecto A en ARS 1.269.871.645 con el descuento del 20 % por pago anticipado.
- **P04** (OK): El plano PL-A-02 muestra 168 lotes en total, pero solo 160 son comercializables, según el informe técnico.
- **P05** (OK): Antes de enviar la propuesta debes revisar los 9 controles obligatorios que detalla el Manual Maestro de Marca y Operación: consistencia de números, confiabilidad de fuentes, tasación actualizada, tasas, monedas y tipo de cambio correctos, coherencia ingresos‑costos‑rentabilidad, respaldo documental, garantías identificadas, hipótesis separadas de datos confirmados y claridad para el destinatario.
- **P06** (OK): El banco exige una hipoteca de primer grado sobre 40 lotes del Proyecto A y la fianza personal de los socios del fideicomiso.
- **P07** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
- **P08** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
- **P09** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
- **P10** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
