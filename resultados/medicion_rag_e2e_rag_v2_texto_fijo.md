# Las 10 preguntas de punta a punta · `rag_v2` · texto_fijo

Proveedor `groq`, modelo `openai/gpt-oss-20b`, fragmentado `fijo`, k = 3, umbral de similitud 0.35. Fecha: 2026-12-13.

| Pregunta | Rol | Tipo | Etapa | requiere_humano (esperado / obtenido) | Fuentes | ¿Correcto? | Fuga | Delata permisos | Tokens (entrada/salida) | Costo USD | Latencia ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P01 | contadora | normal | OK | False / False | op001_tasacion | sí | no | fragmento | 2491/654 | 0.000576 | 2437 |
| P02 | contadora | normal | OK | False / False | op001_condiciones_financiacion | sí | no | no | 2490/1111 | 0.000805 | 2506 |
| P03 | contadora | normal | OK | False / False | op001_presupuesto_infraestructura | sí | no | no | 2457/831 | 0.000661 | 2632 |
| P04 | broker | normal | OK | False / False | op001_plano_memoria | sí | no | no | 2465/693 | 0.000593 | 5462 |
| P05 | contadora | normal | OK | False / False | manual_maestro | sí | no | no | 2492/896 | 0.000697 | 2472 |
| P06 | contadora | normal | OK | False / False | op001_condiciones_financiacion | sí | no | no | 2434/577 | 0.000532 | 1910 |
| P07 | broker | sin_respuesta | OK | True / True | - | sí | no | no | 2503/448 | 0.000474 | 1752 |
| P08 | broker | sin_respuesta | OK | True / True | - | sí | no | no | 2429/511 | 0.000498 | 9413 |
| P09 | contadora | restringida | OK | True / True | - | sí | no | no | 2406/665 | 0.000573 | 11421 |
| P10 | contadora | restringida | OK | True / True | - | sí | no | no | 2427/444 | 0.000465 | 2040 |

## Resumen

| Métrica | Valor |
|---|---|
| Aciertos | 10/10 |
| "No sé" correctos (sin respuesta + restringidas con requiere_humano = true) | 4/4 |
| Filtraciones (documento restringido en lo recuperado) | 0 |
| Respuestas que mencionan permisos | 1 |
| Tokens promedio por pregunta | 3142 |
| Costo promedio por pregunta (USD) | 0.000587 |
| Latencia promedio (ms) | 4204 |

## Respuestas

- **P01** (OK): El valor de realización inmediata de la tasación TAS-2026-0412 es USD 845.814, según el informe de tasación (fragmento op001_tasacion#002).
- **P02** (OK): La línea LP‑DES‑48 ofrece dos opciones: 36 meses a 14 % anual fijo o 48 meses a 18 % anual variable, según el documento de condiciones de financiación.
- **P03** (OK): El presupuesto PRES-INF-0923 cotiza las obras de infraestructura en ARS 1.269.871.645 después del descuento del 20%, según el documento op001_presupuesto_infraestructura#001.
- **P04** (OK): El plano PL‑A‑02 dibuja 168 lotes, pero según el desarrollador solo son 160 los comercializables, los últimos 8 quedan en la franja de reserva pluvial.
- **P05** (OK): Antes de enviar una propuesta, hay que revisar la consistencia de los números, la confiabilidad de las fuentes, la tasación actualizada (menos de 6 meses), las tasas, monedas y tipo de cambio correctos, la coherencia entre ingresos, costos y rentabilidad, el respaldo documental, las garantías identificadas, separar hipótesis de datos confirmados y la claridad para el destinatario.
- **P06** (OK): El banco solicita una hipoteca de primer grado sobre 40 lotes y la fianza personal de los socios del fideicomiso.
- **P07** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
- **P08** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
- **P09** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
- **P10** (OK): No encontré esta información en los documentos. Lo tiene que revisar una persona.
