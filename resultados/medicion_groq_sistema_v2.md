Proveedor: groq · modelo: openai/gpt-oss-20b · plan: gratis · prompt: sistema_v2

| # | Consulta | ¿Validó? | Tipo o error | Cifras correctas | ¿Todo como lo esperado? | Tokens (entrada / salida) | Costo USD | Latencia ms | Intentos |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Típica: corrección de lotes | Sí | contradiccion · validar=sí | 1 de 1 | Sí | 2118 / 398 | 0.000411 | 2228 | 1 |
| 2 | Típica: tasación | Sí | actualizacion_supuesto · validar=no | 3 de 3 | Sí | 2129 / 1637 | 0.001031 | 2116 | 1 |
| 3 | Límite: ARS con descuento | Sí | actualizacion_supuesto · validar=no | 3 de 3 | Sí | 2137 / 1144 | 0.000786 | 1758 | 1 |
| 4 | Confusa: audio transcripto | Sí | actualizacion_supuesto · validar=sí | 6 de 6 | Sí | 4432 / 3588 | 0.002237 | 27320 | 2 |
| 5 | Fuera de tema | Sí | fuera_de_alcance · validar=sí | 0 de 0 | Sí | 2107 / 421 | 0.000421 | 15199 | 1 |
| | **Promedio** | | | | | 2585 / 1438 | 0.000977 | 9724 | |
| | **P95 / máximo** | | | | | | 0.002237 | 27320 | |

- Consultas validadas contra `Salida`: 5 de 5
- Respuestas iguales a lo esperado (tipo, validación y cifras): 5 de 5
- Meta de exactitud (PE1): >= 98 % de cifras correctas → 13 de 13 (100 %), 0 cifras de más → cumple (set de 5 consultas; la PE1 prevé 30 escenarios)
- Meta de latencia (PE1): P95 < 60000 ms → P95 medido 27320 ms → cumple (con 5 muestras, el P95 es la latencia más alta)
- Meta de costo (PE1): < 0.1 USD por versión → promedio 0.000977, máximo 0.002237 → cumple
- Plan gratuito: no pagás, pero el costo se calcula con la tarifa paga para que la medición sirva para decidir.
