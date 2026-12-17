"""Las 5 conversaciones de ejemplo de la Pre-Entrega 4, con su traza (necesita la clave de .env).

    1. Solo consulta (broker): expediente + documentos.
    2. Solo consulta (contadora): documentos + expediente, sin herramientas de escritura.
    3. Acción APROBADA, en tres procesos distintos con el mismo thread_id: el primero se pausa
       esperando la aprobación y termina; el segundo retoma y aprueba; el tercero hace una
       pregunta de seguimiento que necesita la conversación anterior.
    4. Acción RECHAZADA: no se ejecuta y se le cuenta al usuario.
    5. Llega al límite de pasos (max_pasos = 2).

Reinicia el expediente simulado antes de empezar, así la corrida es reproducible.

    uv run python src/demo_agente.py        guarda resultados/trazas_agente.md
"""

import os
import subprocess
import sys
import time
from datetime import datetime

from agente import (
    abrir_checkpointer,
    construir_agente,
    correr,
    costo,
    entrada_nueva,
    exportar_mermaid,
    retomar,
)
from configuracion import CONFIG, RAIZ
from proveedores import datos_proveedor, proveedor_activo
from usuarios import BROKER, CONTADORA
import sistema_cliente

PAUSA = CONFIG["medicion"]["pausa_segundos"]   # límite por minuto del plan gratuito de Groq
SALIDA = RAIZ / "resultados" / "trazas_agente.md"

CONVERSACIONES = [
    {"id": "pe4-c1", "titulo": "1. Solo consulta (broker)", "usuario": BROKER,
     "pregunta": "¿Cuántos lotes tiene cargados hoy el expediente de OP-001 y cuántos son "
                 "comercializables según los documentos?"},
    {"id": "pe4-c2", "titulo": "2. Solo consulta (contadora)", "usuario": CONTADORA,
     "pregunta": "¿Qué tasa y plazo ofrece la Entidad financiera X en la línea LP-DES-48, y qué "
                 "tasa tiene cargada hoy el expediente de OP-001?"},
    {"id": "pe4-c4", "titulo": "4. Acción rechazada (broker)", "usuario": BROKER,
     "pregunta": "En el audio del 10/10/2026 el desarrollador dijo que la tasa podría ser del 18% "
                 "anual. Cargá esa tasa en el expediente de OP-001.",
     "decision": (False, "Es una cifra de un audio, con dos alternativas: esperamos la propuesta "
                         "formal de la Entidad financiera X.")},
    {"id": "pe4-c5", "titulo": "5. Llega al límite de pasos (broker, max_pasos = 2)",
     "usuario": BROKER, "max_pasos": 2,
     "pregunta": "Compará cada supuesto del expediente de OP-001 con la tasación, el plano, el "
                 "presupuesto de infraestructura y las condiciones de financiación, y decime "
                 "cuáles no coinciden."},
]

RETOMADA = {
    "id": "pe4-c3", "titulo": "3. Acción aprobada, retomada desde otro proceso (broker)",
    "pregunta": "El desarrollador confirmó por WhatsApp el 02/10/2026 que los lotes "
                "comercializables son 160, no 168. Actualizá la cantidad de lotes en el "
                "expediente de OP-001.",
    "seguimiento": "¿Qué valor tenía antes la cantidad de lotes y en qué versión quedó el "
                   "expediente?",
}


def traza_md(traza: list[dict]) -> list[str]:
    filas = ["| Paso | Nodo | Detalle |", "|---|---|---|"]
    for t in traza:
        detalle = t["detalle"].replace("|", "\\|").replace("\n", " ")
        filas.append(f"| {t['paso']} | `{t['nodo']}` | {detalle} |")
    return filas


def resumen_md(estado: dict) -> str:
    return (f"Pasos: {estado.get('pasos')}/{estado.get('max_pasos')} · fin: `{estado.get('fin')}` · "
            f"tokens {estado.get('tokens_entrada', 0)} + {estado.get('tokens_salida', 0)} · "
            f"USD {costo(estado):.6f}")


def correr_conversacion(agente, c: dict) -> list[str]:
    print(f"\n== {c['titulo']} ==")
    r = correr(agente, c["id"], entrada_nueva(c["pregunta"], c["usuario"], c.get("max_pasos")))
    md = [f"## {c['titulo']}", "", f"`thread_id = {c['id']}` · usuario `{c['usuario'].id}`", "",
          f"> {c['pregunta']}", ""]
    if r["pausa"]:
        p = r["pausa"]
        md += ["**Pausa (interrupt)**: el grafo se detiene antes de escribir y muestra:", "",
               f"- Acción: {p['descripcion']}", f"- Herramienta: `{p['herramienta']}`",
               f"- Parámetros: `{p['argumentos']}`", ""]
        aprobada, comentario = c.get("decision", (True, ""))
        print(f"   pausa -> {'aprueba' if aprobada else 'rechaza'}")
        md += [f"**Decisión de la persona**: {'APROBADA' if aprobada else 'RECHAZADA'} por "
               f"`broker_titular`" + (f" ({comentario})" if comentario else ""), ""]
        r = retomar(agente, c["id"], aprobada, "broker_titular", comentario)
    estado = r["estado"]
    md += traza_md(estado["traza"]) + ["", f"**Respuesta final**: {estado['respuesta_final']}", "",
                                       resumen_md(estado), ""]
    print(f"   {estado['fin']}: {estado['respuesta_final'][:120]}")
    return md


def agente_cli(*argumentos: str) -> str:
    """Un proceso nuevo de src/agente.py: no comparte memoria con este, solo el checkpointer."""
    entorno = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, str(RAIZ / "src" / "agente.py"), *argumentos],
                       capture_output=True, text=True, encoding="utf-8", env=entorno, cwd=RAIZ)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return r.stdout.rstrip()


def correr_retomada(c: dict) -> list[str]:
    print(f"\n== {c['titulo']} ==")
    md = [f"## {c['titulo']}", "",
          f"Tres procesos distintos de `src/agente.py` con el mismo `thread_id = {c['id']}`. Entre "
          "uno y otro solo queda el estado guardado por el checkpointer SQLite "
          f"(`{CONFIG['agente']['checkpoints']}`).", ""]
    pasos = [
        ("Proceso 1: consulta nueva; se pausa esperando la aprobación y el proceso termina",
         ["--thread", c["id"], "--usuario", "broker", "--no-interactivo", c["pregunta"]]),
        ("Proceso 2: retoma la pausa con el mismo thread_id y la persona aprueba",
         ["--thread", c["id"], "--aprobar", "--aprobador", "broker_titular", "--comentario",
          "Confirmado con el plano: L-160 a L-168 quedan en la reserva pluvial"]),
        ("Proceso 3: pregunta de seguimiento en el mismo thread (usa la conversación anterior)",
         ["--thread", c["id"], "--usuario", "broker", "--no-interactivo", c["seguimiento"]]),
    ]
    for titulo, argumentos in pasos:
        print(f"   {titulo}")
        comando = "uv run python src/agente.py " + " ".join(
            f'"{a}"' if " " in a else a for a in argumentos)
        md += [f"**{titulo}**", "", "```text", f"$ {comando}", agente_cli(*argumentos), "```", ""]
        time.sleep(PAUSA)
    return md


def main() -> None:
    proveedor = proveedor_activo()
    base = sistema_cliente.reiniciar()
    print(f"Expediente reiniciado: {base.relative_to(RAIZ)}")
    md = ["# Pre-Entrega 4 · Trazas del agente", "",
          f"Corrida del {datetime.now():%d/%m/%Y %H:%M} con `{proveedor}` / "
          f"`{datos_proveedor(proveedor)['modelo']}`, prompt `{CONFIG['agente']['version_prompt']}`, "
          f"`max_pasos = {CONFIG['agente']['max_pasos']}` (salvo la 5). El expediente simulado se "
          "reinicia al empezar. Generado por `src/demo_agente.py`.", "",
          "## Grafo", "", "```mermaid", exportar_mermaid().strip(), "```", ""]

    with abrir_checkpointer() as checkpointer:
        for c in [*CONVERSACIONES, RETOMADA]:     # empezar cada thread de cero
            checkpointer.delete_thread(c["id"])
        agente = construir_agente(checkpointer=checkpointer)
        secciones = {}
        for c in CONVERSACIONES:
            secciones[c["id"]] = correr_conversacion(agente, c)
            time.sleep(PAUSA)
    # La 3 va en procesos aparte: el checkpointer de este proceso ya está cerrado.
    secciones[RETOMADA["id"]] = correr_retomada(RETOMADA)

    for id_ in ("pe4-c1", "pe4-c2", "pe4-c3", "pe4-c4", "pe4-c5"):
        md += secciones[id_]
    expediente = sistema_cliente.consultar_operacion("OP-001", incluir_historial=True)
    md += ["## Expediente OP-001 al terminar", "",
           f"Versión {expediente['version']}, estado `{expediente['estado']}`. Historial:", "",
           "| Versión | Campo | Anterior | Nuevo | Respaldo | Motivo | Origen | Responsable |",
           "|---|---|---|---|---|---|---|---|"]
    md += [f"| {h['version']} | {h['campo']} | {h['valor_anterior']} | {h['valor_nuevo']} | "
           f"{h['respaldo']} | {h['motivo']} | {h['origen']} | {h['responsable']} |"
           for h in expediente["historial"]]
    md += ["", "La tasa del 18 % (conversación 4, rechazada) no figura: el expediente sigue en 14 %."]
    SALIDA.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nGuardado en {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()
