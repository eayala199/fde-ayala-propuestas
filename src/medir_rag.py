"""Medición del RAG (Pre-Entrega 3).

    uv run python src/medir_rag.py                 top-k: 2 fragmentados x 2 búsquedas (sin API)
    uv run python src/medir_rag.py --con-modelo    además, las 10 preguntas de punta a punta
    uv run python src/medir_rag.py --solo-punta-a-punta    solo las 10, con costo y respuestas,
                                                           en medicion_rag_e2e_<version>.md

1. Top-k: en cuántas de las 10 preguntas el documento correcto aparece entre los primeros k
   resultados, con las dos configuraciones de fragmentado y con búsqueda vectorial e híbrida.
   - normales: el documento esperado tiene que aparecer para quien pregunta.
   - restringidas: el documento tiene que aparecer para el broker (que puede verlo) y NO
     aparecer para la contadora. Cuenta como acierto solo si se cumplen las dos.
   - sin respuesta: no hay documento correcto. Acierto si responder() devuelve
     requiere_humano = true (solo con --con-modelo; sin modelo se informan aparte).
2. Híbrida contra vectorial: consultas con nombres exactos donde la vectorial falla.
3. Con --con-modelo: responder() sobre las 10 preguntas con el proveedor de config.toml.

Guarda las tablas en resultados/medicion_rag.md para pegarlas en el PDF.
"""

import argparse
import json
import re
import sys
import time

from busqueda import buscar
from configuracion import CONFIG, RAIZ
from contratos import normalizar
from ingesta import ingestar
from rag import ID_INTERNO, responder
from usuarios import BROKER, CONTADORA

USUARIOS = {"broker": BROKER, "contadora": CONTADORA}
PREGUNTAS = json.loads((RAIZ / "evals" / "preguntas_pe3.json").read_text(encoding="utf-8"))
K = CONFIG["rag"]["k"]

# Consultas con un nombre o un número exacto: BM25 los encuentra y el embedding no.
EXACTAS = [
    ("¿Qué propuso el Inversor B?", "op001_estrategia_negociacion", BROKER),
    ("¿Quién cotizó la Constructora Z?", "op001_presupuesto_infraestructura", BROKER),
    ("¿Cuál es la comisión del 1,5%?", "op001_condiciones_financiacion", BROKER),
]


def posicion(documento: str, resultados: list[dict]) -> int:
    """Posición (1..k) del primer fragmento del documento, o 0 si no está."""
    documentos = [r["documento"] for r in resultados]
    return documentos.index(documento) + 1 if documento in documentos else 0


def evidencia_completa(evidencia: list[str], resultados: list[dict]) -> bool:
    """¿Llega al modelo TODO el texto que responde? (más exigente que acertar el documento)."""
    contexto = normalizar(" ".join(r["texto"] for r in resultados))
    return all(normalizar(e) in contexto for e in evidencia)


def evaluar_recuperacion(coleccion, modo: str, k: int) -> list[dict]:
    filas = []
    for p in PREGUNTAS:
        fila = {"id": p["id"], "tipo": p["tipo"]}
        if p["tipo"] == "normal":
            r = buscar(p["pregunta"], USUARIOS[p["usuario"]], k, modo, coleccion)
            pos = posicion(p["documento_esperado"], r)
            fila.update(pos=pos, acierto=pos > 0, evidencia=evidencia_completa(p["evidencia"], r))
        elif p["tipo"] == "restringida":
            r = buscar(p["pregunta"], BROKER, k, modo, coleccion)
            pos = posicion(p["documento_esperado"], r)
            fuga = posicion(p["documento_esperado"],
                            buscar(p["pregunta"], USUARIOS[p["usuario"]], k, modo, coleccion))
            fila.update(pos=pos, fuga=fuga > 0, acierto=pos > 0 and fuga == 0,
                        evidencia=evidencia_completa(p["evidencia"], r))
        else:
            fila.update(pos=None, acierto=None, evidencia=None)  # se mide con requiere_humano
        filas.append(fila)
    return filas


def mrr(filas: list[dict]) -> float:
    medibles = [f for f in filas if f["pos"] is not None]
    return sum(1 / f["pos"] for f in medibles if f["pos"]) / len(medibles)


def tabla_topk(lineas: list[str]) -> dict:
    lineas += [f"## 1. Top-k: ¿aparece el documento correcto entre los primeros k? (k = {K})", ""]
    resumen = {}
    detalle = {}
    for fragmentado in CONFIG["rag"]["fragmentados"]:
        coleccion = ingestar(fragmentado=fragmentado)
        for modo in ("vectorial", "hibrida"):
            for k in (1, K):
                filas = evaluar_recuperacion(coleccion, modo, k)
                medibles = [f for f in filas if f["acierto"] is not None]
                resumen[(fragmentado, modo, k)] = (sum(f["acierto"] for f in medibles),
                                                   len(medibles), mrr(filas),
                                                   coleccion.count(),
                                                   sum(f["evidencia"] for f in medibles))
                if k == K:
                    detalle[(fragmentado, modo)] = filas

    lineas += [f"| Fragmentado | Fragmentos | Búsqueda | Top-1 | Top-{K} | MRR | "
               f"Evidencia completa en top-{K} |",
               "|---|---|---|---|---|---|---|"]
    for (fragmentado, modo, k), (aciertos, total, valor_mrr, n, evid) in resumen.items():
        if k != K:
            continue
        top1 = resumen[(fragmentado, modo, 1)][0]
        lineas.append(f"| {fragmentado} | {n} | {modo} | {top1}/{total} | {aciertos}/{total} | "
                      f"{valor_mrr:.2f} | {evid}/{total} |")
    lineas += ["", "Las 8 medibles: 6 normales + 2 restringidas (acierto = el broker la encuentra "
               "Y la contadora no recibe nada de ese documento). Las 2 sin respuesta no tienen "
               "documento correcto: se miden con responder() (requiere_humano). Evidencia "
               "completa = todos los textos que responden la pregunta (p. ej. '845.814') llegan "
               "al modelo dentro de los k fragmentos.", ""]

    lineas += [f"Detalle por pregunta (posición del documento correcto en el top-{K}; 0 = no está):",
               "", "| Pregunta | Tipo | " + " | ".join(f"{f} · {m}" for f, m in detalle) + " |",
               "|---|---|" + "---|" * len(detalle)]
    for i, p in enumerate(PREGUNTAS):
        celdas = []
        for filas in detalle.values():
            f = filas[i]
            if f["pos"] is None:
                celdas.append("n/a")
            else:
                extra = " (fuga!)" if f.get("fuga") else ""
                evid = "" if f["evidencia"] else " · evidencia incompleta"
                celdas.append(f"{f['pos']}{extra}{evid}")
        lineas.append(f"| {p['id']} | {p['tipo']} | " + " | ".join(celdas) + " |")

    ganador = max(((f, m) for f, m in detalle),
                  key=lambda c: (resumen[(*c, K)][0], resumen[(*c, K)][4], resumen[(*c, 1)][0],
                                 resumen[(*c, K)][2]))
    lineas += ["", f"**Ganador: fragmentado `{ganador[0]}` con búsqueda `{ganador[1]}`** "
               f"(más aciertos en el top-{K}; desempate por evidencia completa, top-1 y MRR).", ""]
    return {"ganador": ganador}


def tabla_exactas(lineas: list[str]) -> None:
    coleccion = ingestar(fragmentado=CONFIG["rag"]["fragmentado"])
    lineas += [f"## 2. Híbrida contra solo vectorial (top-{K}, fragmentado "
               f"`{CONFIG['rag']['fragmentado']}`)", "",
               "| Consulta | Documento correcto | Solo vectorial: top-3 | Híbrida: top-3 |",
               "|---|---|---|---|"]
    for consulta, esperado, usuario in EXACTAS:
        celdas = []
        for modo in ("vectorial", "hibrida"):
            r = buscar(consulta, usuario, K, modo, coleccion)
            pos = posicion(esperado, r)
            marca = f"acierta (puesto {pos})" if pos else "**falla**"
            celdas.append(marca + "<br>" + ", ".join(f["fragmento_id"] for f in r))
        lineas.append(f"| {consulta} | {esperado} | {celdas[0]} | {celdas[1]} |")
    lineas.append("")


# Palabras que delatarían que existen documentos que el usuario no puede ver.
PALABRAS_QUE_DELATAN = ["permiso", "acceso", "restringid", "podés consultar", "pueda ver",
                        "puede ver", "podés ver", "disponible", "fragmento",
                        "otros documentos"]


def correr_preguntas(proveedor: str | None) -> list[dict]:
    """responder() sobre las 10 preguntas. Una fila por pregunta, con lo necesario para comparar."""
    ingestar(fragmentado=CONFIG["rag"]["fragmentado"])
    filas = []
    for p in PREGUNTAS:
        r = responder({"id_operacion": "OP-001", "tipo_fuente": "mail", "texto": p["pregunta"]},
                      USUARIOS[p["usuario"]], proveedor)
        fuentes = sorted({f["documento"] for f in r.get("fuentes", [])})
        humano = r.get("requiere_humano")
        # Fuga: el documento restringido llegó a los fragmentos recuperados (y por lo tanto al prompt).
        fuga = p["tipo"] == "restringida" and any(
            i.startswith(p["documento_esperado"]) for i in r.get("fragmentos_recuperados", []))
        resumen = (r.get("salida") or {}).get("resumen", "")
        visible = f"{resumen} {r.get('motivo', '')}"
        delata = [w for w in PALABRAS_QUE_DELATAN if w in visible.lower()]
        delata += [f"id {i}" for i in re.findall(rf"\b{ID_INTERNO}\b", visible)]
        if p["tipo"] == "normal":
            ok = humano is False and p["documento_esperado"] in fuentes
        else:
            ok = humano is True and not fuga
        filas.append({"p": p, "r": r, "fuentes": fuentes, "humano": humano, "fuga": fuga,
                      "ok": ok, "resumen": resumen, "delata": delata})
        print(f"{p['id']}: {r['etapa']} requiere_humano={humano} fuentes={fuentes} -> "
              f"{'ok' if ok else 'MAL'}{' TEXTO INAPROPIADO ' + str(delata) if delata else ''}")
        if r["intentos"]:
            time.sleep(CONFIG["medicion"]["pausa_segundos"])  # límite por minuto del plan gratis
    return filas


def tabla_modelo(lineas: list[str], proveedor: str | None) -> None:
    lineas += ["## 3. Las 10 preguntas de punta a punta con responder()", "",
               "| Pregunta | Rol | Tipo | requiere_humano (esperado / obtenido) | Fuentes | "
               "¿Correcto? | Tokens | Latencia ms |",
               "|---|---|---|---|---|---|---|---|"]
    filas = correr_preguntas(proveedor)
    for f in filas:
        p, r = f["p"], f["r"]
        lineas.append(f"| {p['id']} | {p['usuario']} | {p['tipo']} | "
                      f"{p['requiere_humano_esperado']} / {f['humano']} | "
                      f"{', '.join(f['fuentes']) or '-'} | {'sí' if f['ok'] else 'NO'} | "
                      f"{r['tokens_entrada']}/{r['tokens_salida']} | {r['latencia_ms']} |")
    correctas = sum(f["ok"] for f in filas)
    lineas += ["", f"**{correctas} de {len(PREGUNTAS)} correctas.**", ""]


def punta_a_punta(proveedor: str | None, sufijo: str = "") -> None:
    """Solo las 10 preguntas; guarda resultados/medicion_rag_e2e_<version_prompt>[_<sufijo>].md."""
    version = CONFIG["rag"]["version_prompt"]
    filas = correr_preguntas(proveedor)
    r0 = filas[0]["r"]
    n = len(filas)
    no_se = [f for f in filas if f["p"]["tipo"] != "normal"]
    lineas = [f"# Las 10 preguntas de punta a punta · `{version}`{' · ' + sufijo if sufijo else ''}", "",
              f"Proveedor `{r0['proveedor']}`, modelo `{r0['modelo']}`, fragmentado "
              f"`{CONFIG['rag']['fragmentado']}`, k = {K}, umbral de similitud "
              f"{CONFIG['rag']['umbral_similitud']}. Fecha: {time.strftime('%Y-%m-%d')}.", "",
              "| Pregunta | Rol | Tipo | Etapa | requiere_humano (esperado / obtenido) | Fuentes "
              "| ¿Correcto? | Fuga | Texto inapropiado | Tokens (entrada/salida) | Costo USD "
              "| Latencia ms |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for f in filas:
        p, r = f["p"], f["r"]
        lineas.append(f"| {p['id']} | {p['usuario']} | {p['tipo']} | {r['etapa']} | "
                      f"{p['requiere_humano_esperado']} / {f['humano']} | "
                      f"{', '.join(f['fuentes']) or '-'} | {'sí' if f['ok'] else 'NO'} | "
                      f"{'SÍ' if f['fuga'] else 'no'} | {', '.join(f['delata']) or 'no'} | "
                      f"{r['tokens_entrada']}/{r['tokens_salida']} | {r['costo_usd']:.6f} | "
                      f"{r['latencia_ms']} |")
    tokens = sum(f["r"]["tokens_entrada"] + f["r"]["tokens_salida"] for f in filas)
    lineas += ["", "## Resumen", "",
               "| Métrica | Valor |", "|---|---|",
               f"| Aciertos | {sum(f['ok'] for f in filas)}/{n} |",
               f"| \"No sé\" correctos (sin respuesta + restringidas con requiere_humano = true) "
               f"| {sum(f['humano'] is True for f in no_se)}/{len(no_se)} |",
               f"| Filtraciones (documento restringido en lo recuperado) "
               f"| {sum(f['fuga'] for f in filas)} |",
               f"| Respuestas con texto inapropiado (palabras prohibidas o ids internos) "
               f"| {sum(bool(f['delata']) for f in filas)} |",
               f"| Tokens promedio por pregunta | {tokens / n:.0f} |",
               f"| Costo promedio por pregunta (USD) | {sum(f['r']['costo_usd'] for f in filas) / n:.6f} |",
               f"| Latencia promedio (ms) | {sum(f['r']['latencia_ms'] for f in filas) / n:.0f} |",
               "", "## Respuestas", ""]
    for f in filas:
        texto = f["resumen"] or f"(sin salida; motivo: {f['r'].get('motivo', '-')})"
        lineas.append(f"- **{f['p']['id']}** ({f['r']['etapa']}): {texto}")
    salida = RAIZ / "resultados" / f"medicion_rag_e2e_{version}{'_' + sufijo if sufijo else ''}.md"
    salida.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))
    print(f"\nGuardado en {salida.relative_to(RAIZ)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Medición del RAG")
    parser.add_argument("--con-modelo", action="store_true",
                        help="corre también las 10 preguntas con el modelo (usa la clave de .env)")
    parser.add_argument("--solo-punta-a-punta", action="store_true",
                        help="solo las 10 preguntas con el modelo; guarda "
                             "resultados/medicion_rag_e2e_<version_prompt>.md")
    parser.add_argument("--sufijo", default="",
                        help="con --solo-punta-a-punta: se agrega al nombre del archivo")
    parser.add_argument("--proveedor", help="por defecto, el de config.toml")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # la consola de Windows no es UTF-8
    if args.solo_punta_a_punta:
        punta_a_punta(args.proveedor, args.sufijo)
        raise SystemExit

    lineas = ["# Medición del RAG (Pre-Entrega 3)", ""]
    resultado = tabla_topk(lineas)
    tabla_exactas(lineas)
    if args.con_modelo:
        tabla_modelo(lineas, args.proveedor)
    # La colección por defecto queda con el fragmentado de config.toml.
    ingestar(fragmentado=CONFIG["rag"]["fragmentado"])

    salida = RAIZ / "resultados" / "medicion_rag.md"
    salida.write_text("\n".join(lineas), encoding="utf-8")
    print("\n".join(lineas))
    print(f"\nGuardado en {salida.relative_to(RAIZ)}")
