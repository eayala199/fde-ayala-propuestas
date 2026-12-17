"""Cliente del servidor MCP del expediente (Pre-Entrega 4).

ConexionMCP es lo que usa el agente: lista las herramientas del servidor y las llama. Por
defecto lanza src/servidor_mcp.py como subproceso (stdio), igual que lo haría cualquier cliente
MCP. En las pruebas recibe el objeto del servidor y se conecta en el mismo proceso.

Como script, es la prueba del servidor: lista las herramientas (nombre, descripción, parámetros
y si son de solo lectura) y llama a una.

    uv run python src/cliente_mcp.py                  lista y llama a consultar_operacion
    uv run python src/cliente_mcp.py --guardar        además guarda la salida en resultados/
"""

import argparse
import asyncio
import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

from mcp import Client, StdioServerParameters

from configuracion import RAIZ

SERVIDOR = RAIZ / "src" / "servidor_mcp.py"


def resolver_refs(esquema: dict) -> dict:
    """Reemplaza los "$ref" a "$defs" por su definición (los Enum de campo y respaldo), así el
    modelo ve los valores permitidos al lado de cada parámetro."""
    definiciones = esquema.get("$defs", {})

    def resolver(nodo):
        if isinstance(nodo, dict):
            if "$ref" in nodo:
                base = definiciones[nodo["$ref"].split("/")[-1]]
                extra = {k: v for k, v in nodo.items() if k != "$ref"}
                return resolver({**base, **extra})
            return {k: resolver(v) for k, v in nodo.items() if k != "$defs"}
        if isinstance(nodo, list):
            return [resolver(v) for v in nodo]
        return nodo
    return resolver(esquema)


def a_json(texto: str):
    try:
        return json.loads(texto)
    except ValueError:
        return texto


class ConexionMCP:
    """Envoltorio síncrono: cada llamada abre una sesión, la usa y la cierra.

    Abrir una sesión por llamada cuesta un subproceso (~1 s), pero no deja procesos colgados si
    el grafo se pausa esperando una aprobación durante horas.
    """

    def __init__(self, servidor=None):
        self.servidor = servidor or StdioServerParameters(
            command=sys.executable, args=[str(SERVIDOR)], cwd=str(RAIZ),
            env={k: v for k, v in os.environ.items()
                 if k in ("BASE_CLIENTE", "PYTHONIOENCODING")})

    def _correr(self, funcion):
        async def principal():
            async with Client(self.servidor) as cliente:
                return await funcion(cliente)
        return asyncio.run(principal())

    def listar_herramientas(self) -> list[dict]:
        async def listar(cliente):
            return (await cliente.list_tools()).tools
        return [{
            "nombre": h.name,
            "descripcion": h.description or "",
            "parametros": resolver_refs(h.input_schema),
            "solo_lectura": bool(h.annotations and h.annotations.read_only_hint),
        } for h in self._correr(listar)]

    def llamar(self, nombre: str, argumentos: dict) -> dict:
        """Devuelve {"ok": bool, "resultado": ...}. Un error de la herramienta vuelve con ok=False
        y el mensaje, para que el modelo lo lea; no corta el agente."""
        async def llamar(cliente):
            return await cliente.call_tool(nombre, argumentos)
        r = self._correr(llamar)
        texto = "\n".join(getattr(c, "text", "") for c in r.content)
        resultado = r.structured_content if r.structured_content is not None else a_json(texto)
        return {"ok": not r.is_error, "resultado": resultado}


def probar(conexion: ConexionMCP) -> None:
    herramientas = conexion.listar_herramientas()
    print(f"== {len(herramientas)} herramientas del servidor {SERVIDOR.name} ==\n")
    for h in herramientas:
        tipo = "lectura" if h["solo_lectura"] else "ESCRITURA (pide aprobación)"
        print(f"- {h['nombre']}  [{tipo}]")
        print(f"  {' '.join(h['descripcion'].split())}")
        requeridos = set(h["parametros"].get("required", []))
        for nombre, p in h["parametros"].get("properties", {}).items():
            tipo_p = "enum: " + " | ".join(p["enum"]) if "enum" in p else p.get("type")
            print(f"    · {nombre} ({tipo_p}{', obligatorio' if nombre in requeridos else ''})"
                  f": {p.get('description', '')}")
        print()

    for nombre, argumentos in [
        ("consultar_operacion", {"id_operacion": "OP-001"}),
        ("consultar_operacion", {"id_operacion": "OP-009"}),   # error controlado
        ("consultar_operacion", {"id_operacion": "001"}),      # parámetro inválido
    ]:
        print(f"== Llamada: {nombre}({json.dumps(argumentos, ensure_ascii=False)}) ==")
        r = conexion.llamar(nombre, argumentos)
        resultado = r["resultado"]
        if isinstance(resultado, dict) and "supuestos" in resultado:
            resumen = {k: v for k, v in resultado.items() if k != "supuestos"}
            print(f"ok={r['ok']}  {json.dumps(resumen, ensure_ascii=False)}")
            for s in resultado["supuestos"]:
                print(f"    {s['campo']:<27} {s['valor']:>12,.0f} {s['unidad']:<12} "
                      f"{s['respaldo']:<12} {s['fuente']}")
        else:
            print(f"ok={r['ok']}  {' '.join(str(resultado).split())[:300]}")
        print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prueba del servidor MCP: listar y llamar")
    parser.add_argument("--guardar", action="store_true",
                        help="guarda la salida en resultados/cliente_mcp.txt")
    args = parser.parse_args()
    if not args.guardar:
        probar(ConexionMCP())
    else:
        salida = io.StringIO()
        with redirect_stdout(salida):
            probar(ConexionMCP())
        print(salida.getvalue())
        destino = RAIZ / "resultados" / "cliente_mcp.txt"
        destino.write_text(salida.getvalue(), encoding="utf-8")
        print(f"Guardado en {destino.relative_to(RAIZ)}")
