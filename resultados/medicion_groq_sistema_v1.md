Proveedor: groq · modelo: openai/gpt-oss-20b · plan: gratis · prompt: sistema_v1

| # | Consulta | ¿Validó? | Tipo o error | ¿Lo esperado? | Tokens (entrada / salida) | Costo USD | Latencia ms | Intentos |
|---|---|---|---|---|---|---|---|---|
| 1 | Típica: corrección de lotes | Sí | contradiccion · 1 cifras · validar=sí | Sí | 1907 / 477 | 0.000429 | 2286 | 1 |
| 2 | Típica: tasación | Sí | actualizacion_supuesto · 3 cifras · validar=no | No | 1918 / 818 | 0.000601 | 1332 | 1 |
| 3 | Límite: ARS con descuento | Sí | actualizacion_supuesto · 3 cifras · validar=no | Sí | 1926 / 1482 | 0.000934 | 5220 | 1 |
| 4 | Confusa: audio transcripto | Sí | actualizacion_supuesto · 6 cifras · validar=no | No | 1931 / 1973 | 0.001180 | 24532 | 1 |
| 5 | Fuera de tema | Sí | fuera_de_alcance · 0 cifras · validar=sí | Sí | 1896 / 200 | 0.000290 | 3640 | 1 |
| | **Promedio** | | | | 1916 / 990 | 0.000687 | 7402 | |
| | **P95 / máximo** | | | | | 0.001180 | 24532 | |

- Consultas validadas contra `Salida`: 5 de 5
- Respuestas iguales a lo esperado (tipo, campos y validación): 3 de 5
- Meta de latencia (PE1): P95 < 60000 ms → P95 medido 24532 ms → cumple (con 5 muestras, el P95 es la latencia más alta)
- Meta de costo (PE1): < 0.1 USD por versión → promedio 0.000687, máximo 0.001180 → cumple
- Plan gratuito: no pagás, pero el costo se calcula con la tarifa paga para que la medición sirva para decidir.
