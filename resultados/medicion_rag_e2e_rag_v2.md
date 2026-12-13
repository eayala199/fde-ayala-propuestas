# Las 10 preguntas de punta a punta · `rag_v2`

Proveedor `groq`, modelo `openai/gpt-oss-20b`, fragmentado `fijo`, k = 3, umbral de similitud 0.35. Fecha: 2026-12-13.

| Pregunta | Rol | Tipo | Etapa | requiere_humano (esperado / obtenido) | Fuentes | ¿Correcto? | Fuga | Delata permisos | Tokens (entrada/salida) | Costo USD | Latencia ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P01 | contadora | normal | OK | False / False | op001_tasacion | sí | no | no | 2491/953 | 0.000726 | 2501 |
| P02 | contadora | normal | OK | False / False | op001_condiciones_financiacion | sí | no | no | 2490/1332 | 0.000915 | 2061 |
| P03 | contadora | normal | OK | False / False | op001_presupuesto_infraestructura | sí | no | no | 2457/701 | 0.000596 | 1575 |
| P04 | broker | normal | OK | False / False | op001_conversaciones, op001_plano_memoria | sí | no | no | 2465/1052 | 0.000772 | 11886 |
| P05 | contadora | normal | OK | False / False | manual_maestro | sí | no | no | 2492/551 | 0.000525 | 15424 |
| P06 | contadora | normal | OK | False / False | op001_condiciones_financiacion | sí | no | no | 2434/866 | 0.000676 | 12620 |
| P07 | broker | sin_respuesta | OK | True / True | - | sí | no | no | 2503/426 | 0.000463 | 1190 |
| P08 | broker | sin_respuesta | OK | True / True | - | sí | no | no | 2429/445 | 0.000465 | 10423 |
| P09 | contadora | restringida | OK | True / True | - | sí | no | no | 2406/869 | 0.000675 | 10874 |
| P10 | contadora | restringida | OK | True / True | - | sí | no | no | 2427/552 | 0.000519 | 17478 |

## Resumen

| Métrica | Valor |
|---|---|
| Aciertos | 10/10 |
| "No sé" correctos (sin respuesta + restringidas con requiere_humano = true) | 4/4 |
| Filtraciones (documento restringido en lo recuperado) | 0 |
| Respuestas que mencionan permisos | 0 |
| Tokens promedio por pregunta | 3234 |
| Costo promedio por pregunta (USD) | 0.000633 |
| Latencia promedio (ms) | 8603 |

## Respuestas

- **P01** (OK): El valor de realización de la tasación TAS-2026-0412 es USD 845.814, según el informe de tasación.
- **P02** (OK): La línea LP-DES-48 ofrece dos alternativas: 36 meses con tasa del 14% anual y 48 meses con tasa variable del 18%. Los datos provienen de las condiciones de financiación de la entidad X.
- **P03** (OK): El presupuesto PRES-INF-0923 cotiza a ARS 1.269.871.645 después del descuento, según la sección Monto y descuento del documento.
- **P04** (OK): El plano PL‑A‑02 dibuja 168 lotes y, según la memoria técnica y la confirmación del desarrollador, 160 de ellos son comercializables.
- **P05** (OK): Los controles obligatorios antes de enviar una propuesta son: 1) consistencia de los números entre el resumen, escenarios y flujo de fondos; 2) confiabilidad de las fuentes; 3) tasación actualizada (menos de 6 meses); 4) tasas, monedas y tipo de cambio correctos y fechados; 5) coherencia entre ingresos, costos y rentabilidad; 6) respaldo documental de cada cifra; 7) garantías identificadas; 8) hipótesis separadas de datos confirmados; 9) claridad para el destinatario.
- **P06** (OK): El banco pide una hipoteca en primer grado sobre 40 lotes del Proyecto A y una fianza personal de los socios del fideicomiso, según la condición de financiación LP-DES-48.
- **P07** (OK): No encontré en los fragmentos información sobre el precio de venta por lote del Proyecto C en Salta; los fragmentos corresponden únicamente a Proyecto A.
- **P08** (OK): No encuentro datos sobre la cotización blue en los fragmentos proporcionados.
- **P09** (OK): No encontré en los fragmentos disponibles el precio piso por lote del Proyecto A. Los datos presentados se refieren al costo por metro cuadrado y al monto total del presupuesto, pero no al precio por lote.
- **P10** (OK): No se encontró información sobre la aportación del Inversor C en el Proyecto B en los fragmentos disponibles.
