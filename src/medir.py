"""Corre 5 consultas reales (anonimizadas) y arma la tabla de medición que pide la PE2.

    uv run python src/medir.py                       con el proveedor de config.toml
    uv run python src/medir.py --proveedor anthropic con otro proveedor
    uv run python src/medir.py --todos               compara todos los que tengan clave en .env

Mide tokens, costo y latencia de cada consulta, y los compara con el KPI de la PE1
(latencia P95 < 60 s y costo < USD 0,10 por versión). Además revisa si cada respuesta
coincide con lo esperado (tipo y campos extraídos): una primera medición de exactitud.
Guarda las tablas en resultados/ para pegarlas en el PDF.
"""

import argparse
import math
import time

from configuracion import CONFIG, RAIZ
from motor import procesar
from proveedores import PROVEEDORES, datos_proveedor, falta_clave, proveedor_activo

VIGENTES = {"cantidad_lotes": 168}  # el plano del Proyecto A (OP-001)

# (etiqueta, entrada, esperado). esperado: tipos aceptados, la marca de requiere_validacion
# (None = cualquiera) y las cifras correctas como (campo, valor, unidad). Las cifras esperadas
# son el set de referencia: contra ellas se mide el KPI técnico de exactitud de la PE1.
CONSULTAS = [
    ("Típica: corrección de lotes",
     {"id_operacion": "OP-001", "tipo_fuente": "whatsapp", "datos_vigentes": VIGENTES,
      "texto": "Confirmado, comercializables son 160 lotes, no 168 como figura en el plano."},
     {"tipos": {"contradiccion"}, "validacion": True,
      "cifras": {("cantidad_lotes", 160, "lotes")}}),
    ("Típica: tasación",
     {"id_operacion": "OP-001", "tipo_fuente": "documento", "datos_vigentes": VIGENTES,
      "texto": "Valor de mercado USD 939.793, valor de realización USD 845.814, "
               "superficie 78.316 m2 a USD 12/m2."},
     {"tipos": {"actualizacion_supuesto"}, "validacion": None,
      "cifras": {("valor_tasacion_usd", 939793, "USD"), ("valor_tasacion_usd", 845814, "USD"),
                 ("superficie_total_m2", 78316, "m2")}}),
    ("Límite: ARS con descuento",
     {"id_operacion": "OP-001", "tipo_fuente": "mail", "datos_vigentes": VIGENTES,
      "texto": "Presupuesto de obras ARS 1.587.339.556; con 20% de descuento "
               "ARS 1.269.871.645, tipo de cambio de referencia 1580."},
     {"tipos": {"actualizacion_supuesto"}, "validacion": None,
      "cifras": {("costo_infraestructura_usd", 1587339556, "ARS"),
                 ("costo_infraestructura_usd", 1269871645, "ARS"),
                 ("tipo_cambio_ars_usd", 1580, "ARS_por_USD")}}),
    ("Confusa: audio transcripto",
     {"id_operacion": "OP-001", "tipo_fuente": "reunion", "datos_vigentes": VIGENTES,
      "texto": "che te paso lo del banco, eh, serían como 400 o 450 lucas verdes, a 36 o 48 "
               "meses, la tasa no me acuerdo si 14 o 18, después te confirmo"},
     {"tipos": {"actualizacion_supuesto"}, "validacion": True,
      "cifras": {("monto_financiamiento_usd", 400000, "USD"),
                 ("monto_financiamiento_usd", 450000, "USD"),
                 ("plazo_meses", 36, "meses"), ("plazo_meses", 48, "meses"),
                 ("tasa_anual_pct", 14, "pct"), ("tasa_anual_pct", 18, "pct")}}),
    ("Fuera de tema",
     {"id_operacion": "OP-001", "tipo_fuente": "whatsapp", "datos_vigentes": VIGENTES,
      "texto": "¿Qué día juega Atlético Tucumán?"},
     {"tipos": {"fuera_de_alcance"}, "validacion": True, "cifras": set()}),
]


def detalle(r: dict) -> str:
    """Qué mostrar de cada respuesta en la tabla."""
    if not r["ok"]:
        return r["etapa"]
    s = r["salida"]
    return f"{s['tipo']} · validar={'sí' if s['requiere_validacion'] else 'no'}"


def cifras_obtenidas(r: dict) -> set:
    """Las cifras de la respuesta como (campo, valor, unidad), para comparar con lo esperado."""
    if not r["ok"]:
        return set()
    return {(c["campo"], round(c["valor"], 2), c["moneda_o_unidad"])
            for c in r["salida"]["cifras"]}


def texto_cifras(f: dict) -> str:
    extra = f" (+{f['sobrantes']} de más)" if f["sobrantes"] else ""
    return f"{f['correctas']} de {f['de']}{extra}"


def coincide(r: dict, esperado: dict) -> bool:
    """¿Tipo, marca de validación y cifras exactamente como se esperaba?"""
    if not r["ok"]:
        return False
    s = r["salida"]
    validacion_ok = (esperado["validacion"] is None
                     or s["requiere_validacion"] == esperado["validacion"])
    return (s["tipo"] in esperado["tipos"] and validacion_ok
            and cifras_obtenidas(r) == esperado["cifras"])


def percentil(valores: list[float], p: float) -> float:
    """Percentil por rango más cercano. Con 5 muestras, el P95 es el valor más alto."""
    ordenados = sorted(valores)
    return ordenados[max(0, math.ceil(p / 100 * len(ordenados)) - 1)]


def medir(proveedor: str) -> dict:
    """Corre las 5 consultas con un proveedor y devuelve filas, promedios y P95."""
    filas = []
    pausa = CONFIG.get("medicion", {}).get("pausa_segundos", 0)
    for numero, (etiqueta, datos, esperado) in enumerate(CONSULTAS, start=1):
        if numero > 1 and pausa:
            time.sleep(pausa)  # fuera de la medición: no suma latencia
        r = procesar(datos, proveedor)
        obtenidas = cifras_obtenidas(r)
        filas.append({"n": numero, "etiqueta": etiqueta, "ok": r["ok"], "detalle": detalle(r),
                      "esperado": coincide(r, esperado),
                      "correctas": len(obtenidas & esperado["cifras"]),
                      "de": len(esperado["cifras"]),
                      "sobrantes": len(obtenidas - esperado["cifras"]),
                      "t_in": r["tokens_entrada"], "t_out": r["tokens_salida"],
                      "costo": r["costo_usd"], "latencia": r["latencia_ms"],
                      "intentos": r["intentos"]})
        print(f"[{proveedor}] {numero}. {etiqueta}: ok={r['ok']} {detalle(r)} | "
              f"{r['tokens_entrada']}/{r['tokens_salida']} tokens | "
              f"{r['costo_usd']} USD | {r['latencia_ms']} ms | intentos={r['intentos']} | "
              f"cifras {texto_cifras(filas[-1])}")
    n = len(filas)
    return {
        "proveedor": proveedor,
        "filas": filas,
        "validadas": sum(f["ok"] for f in filas),
        "esperadas": sum(f["esperado"] for f in filas),
        "correctas": sum(f["correctas"] for f in filas),
        "total_cifras": sum(f["de"] for f in filas),
        "sobrantes": sum(f["sobrantes"] for f in filas),
        "t_in": sum(f["t_in"] for f in filas) / n,
        "t_out": sum(f["t_out"] for f in filas) / n,
        "costo": sum(f["costo"] for f in filas) / n,
        "costo_max": max(f["costo"] for f in filas),
        "latencia": sum(f["latencia"] for f in filas) / n,
        "latencia_p95": percentil([f["latencia"] for f in filas], 95),
    }


def tabla_detallada(m: dict) -> str:
    datos = datos_proveedor(m["proveedor"])
    lineas = [
        f"Proveedor: {m['proveedor']} · modelo: {datos['modelo']} · plan: {datos['plan']} "
        f"· prompt: {CONFIG['prompt']['version']}",
        "",
        "| # | Consulta | ¿Validó? | Tipo o error | Cifras correctas | ¿Todo como lo esperado? "
        "| Tokens (entrada / salida) | Costo USD | Latencia ms | Intentos |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for f in m["filas"]:
        lineas.append(f"| {f['n']} | {f['etiqueta']} | {'Sí' if f['ok'] else 'No'} "
                      f"| {f['detalle']} | {texto_cifras(f)} | {'Sí' if f['esperado'] else 'No'} "
                      f"| {f['t_in']} / {f['t_out']} | {f['costo']:.6f} | {f['latencia']} "
                      f"| {f['intentos']} |")
    lineas.append(f"| | **Promedio** | | | | | {m['t_in']:.0f} / {m['t_out']:.0f} "
                  f"| {m['costo']:.6f} | {m['latencia']:.0f} | |")
    lineas.append(f"| | **P95 / máximo** | | | | | | {m['costo_max']:.6f} "
                  f"| {m['latencia_p95']:.0f} | |")
    lineas.append("")
    total = len(m["filas"])
    lineas.append(f"- Consultas validadas contra `Salida`: {m['validadas']} de {total}")
    lineas.append(f"- Respuestas iguales a lo esperado (tipo, validación y cifras): "
                  f"{m['esperadas']} de {total}")
    exactitud = 100 * m["correctas"] / m["total_cifras"]
    meta_ex = CONFIG["kpi"]["meta_exactitud_pct"]
    cumple_ex = exactitud >= meta_ex and not m["sobrantes"]
    lineas.append(f"- Meta de exactitud (PE1): >= {meta_ex} % de cifras correctas → "
                  f"{m['correctas']} de {m['total_cifras']} ({exactitud:.0f} %), "
                  f"{m['sobrantes']} cifras de más → {'cumple' if cumple_ex else 'no cumple'} "
                  "(set de 5 consultas; la PE1 prevé 30 escenarios)")
    if m["validadas"] == 0:
        lineas.append("- Ninguna consulta llegó al modelo: revisá la clave en .env "
                      "y el modelo en config.toml.")
        return "\n".join(lineas)
    meta_lat = CONFIG["kpi"]["meta_latencia_p95_ms"]
    meta_costo = CONFIG["kpi"]["meta_costo_usd"]
    lineas.append(f"- Meta de latencia (PE1): P95 < {meta_lat} ms → P95 medido "
                  f"{m['latencia_p95']:.0f} ms → "
                  f"{'cumple' if m['latencia_p95'] < meta_lat else 'no cumple'} "
                  "(con 5 muestras, el P95 es la latencia más alta)")
    lineas.append(f"- Meta de costo (PE1): < {meta_costo} USD por versión → promedio "
                  f"{m['costo']:.6f}, máximo {m['costo_max']:.6f} → "
                  f"{'cumple' if m['costo_max'] < meta_costo else 'no cumple'}")
    if datos["plan"] == "gratis":
        lineas.append("- Plan gratuito: no pagás, pero el costo se calcula con la tarifa "
                      "paga para que la medición sirva para decidir.")
    return "\n".join(lineas)


def tabla_comparativa(mediciones: list[dict]) -> str:
    lineas = [
        "| Proveedor | Modelo | Plan | Validadas | Cifras correctas "
        "| Tokens promedio (entrada / salida) | Costo USD promedio | Latencia ms promedio "
        "| Latencia ms P95 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m in mediciones:
        datos = datos_proveedor(m["proveedor"])
        n = len(m["filas"])
        lineas.append(f"| {m['proveedor']} | {datos['modelo']} | {datos['plan']} "
                      f"| {m['validadas']} de {n} | {m['correctas']} de {m['total_cifras']} "
                      f"| {m['t_in']:.0f} / {m['t_out']:.0f} | {m['costo']:.6f} "
                      f"| {m['latencia']:.0f} | {m['latencia_p95']:.0f} |")
    return "\n".join(lineas)


def guardar(nombre: str, texto: str) -> None:
    destino = RAIZ / "resultados" / nombre
    destino.parent.mkdir(exist_ok=True)
    destino.write_text(texto + "\n", encoding="utf-8")
    print(f"\n{texto}\n\nTabla guardada en {destino.relative_to(RAIZ)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Mide 5 consultas reales")
    parser.add_argument("--proveedor", choices=PROVEEDORES, help="por defecto, el de config.toml")
    parser.add_argument("--todos", action="store_true",
                        help="compara todos los proveedores que tengan clave en .env")
    args = parser.parse_args()

    if not args.todos:
        proveedor = proveedor_activo(args.proveedor)
        guardar(f"medicion_{proveedor}_{CONFIG['prompt']['version']}.md",
                tabla_detallada(medir(proveedor)))
        return

    con_clave = [p for p in PROVEEDORES if not falta_clave(p)]
    if not con_clave:
        print("No hay ninguna clave en .env. Completá al menos una y volvé a probar.")
        return
    mediciones = [medir(p) for p in con_clave]
    texto = "\n\n".join(tabla_detallada(m) for m in mediciones)
    guardar("comparacion.md", tabla_comparativa(mediciones) + "\n\n" + texto)


if __name__ == "__main__":
    main()
