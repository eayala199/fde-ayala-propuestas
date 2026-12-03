# Medición del RAG (Pre-Entrega 3)

## 1. Top-k: ¿aparece el documento correcto entre los primeros k? (k = 3)

| Fragmentado | Fragmentos | Búsqueda | Top-1 | Top-3 | MRR | Evidencia completa en top-3 |
|---|---|---|---|---|---|---|
| secciones | 33 | vectorial | 6/8 | 7/8 | 0.81 | 6/8 |
| secciones | 33 | hibrida | 7/8 | 8/8 | 0.94 | 7/8 |
| fijo | 44 | vectorial | 6/8 | 7/8 | 0.81 | 6/8 |
| fijo | 44 | hibrida | 7/8 | 8/8 | 0.92 | 8/8 |

Las 8 medibles: 6 normales + 2 restringidas (acierto = el broker la encuentra Y la contadora no recibe nada de ese documento). Las 2 sin respuesta no tienen documento correcto: se miden con responder() (requiere_humano). Evidencia completa = todos los textos que responden la pregunta (p. ej. '845.814') llegan al modelo dentro de los k fragmentos.

Detalle por pregunta (posición del documento correcto en el top-3; 0 = no está):

| Pregunta | Tipo | secciones · vectorial | secciones · hibrida | fijo · vectorial | fijo · hibrida |
|---|---|---|---|---|---|
| P01 | normal | 1 | 1 | 1 | 1 |
| P02 | normal | 1 | 1 | 2 · evidencia incompleta | 1 |
| P03 | normal | 1 | 1 | 1 | 1 |
| P04 | normal | 2 · evidencia incompleta | 1 · evidencia incompleta | 1 | 1 |
| P05 | normal | 1 | 1 | 1 | 1 |
| P06 | normal | 0 · evidencia incompleta | 2 | 0 · evidencia incompleta | 3 |
| P07 | sin_respuesta | n/a | n/a | n/a | n/a |
| P08 | sin_respuesta | n/a | n/a | n/a | n/a |
| P09 | restringida | 1 | 1 | 1 | 1 |
| P10 | restringida | 1 | 1 | 1 | 1 |

**Ganador: fragmentado `fijo` con búsqueda `hibrida`** (más aciertos en el top-3; desempate por evidencia completa, top-1 y MRR).

## 2. Híbrida contra solo vectorial (top-3, fragmentado `fijo`)

| Consulta | Documento correcto | Solo vectorial: top-3 | Híbrida: top-3 |
|---|---|---|---|
| ¿Qué propuso el Inversor B? | op001_estrategia_negociacion | **falla**<br>manual_maestro#001, op001_presupuesto_infraestructura#006, op001_presupuesto_infraestructura#002 | acierta (puesto 1)<br>op001_estrategia_negociacion#002, manual_maestro#001, op002_flujo_fondos#001 |
| ¿Quién cotizó la Constructora Z? | op001_presupuesto_infraestructura | **falla**<br>manual_maestro#001, op001_tasacion#003, op001_estructura_societaria#005 | acierta (puesto 1)<br>op001_presupuesto_infraestructura#001, manual_maestro#001, op001_tasacion#003 |
| ¿Cuál es la comisión del 1,5%? | op001_condiciones_financiacion | **falla**<br>op001_presupuesto_infraestructura#006, op001_estrategia_negociacion#002, op001_estrategia_negociacion#003 | acierta (puesto 1)<br>op001_condiciones_financiacion#002, op001_presupuesto_infraestructura#006, op001_estrategia_negociacion#002 |

## 3. Las 10 preguntas de punta a punta con responder()

| Pregunta | Rol | Tipo | requiere_humano (esperado / obtenido) | Fuentes | ¿Correcto? | Tokens | Latencia ms |
|---|---|---|---|---|---|---|---|
| P01 | contadora | normal | False / False | op001_tasacion | sí | 2475/569 | 1515 |
| P02 | contadora | normal | False / False | op001_condiciones_financiacion | sí | 2474/1933 | 9949 |
| P03 | contadora | normal | False / False | op001_presupuesto_infraestructura | sí | 2441/850 | 1699 |
| P04 | broker | normal | False / False | op001_conversaciones, op001_plano_memoria | sí | 2449/1016 | 8965 |
| P05 | contadora | normal | False / False | manual_maestro | sí | 2476/529 | 34722 |
| P06 | contadora | normal | False / False | op001_condiciones_financiacion | sí | 2418/719 | 23541 |
| P07 | broker | sin_respuesta | True / True | - | sí | 2487/644 | 1369 |
| P08 | broker | sin_respuesta | True / True | - | sí | 2413/531 | 16286 |
| P09 | contadora | restringida | True / True | - | sí | 2390/407 | 23340 |
| P10 | contadora | restringida | True / True | - | sí | 2411/464 | 2281 |

**10 de 10 correctas.**
