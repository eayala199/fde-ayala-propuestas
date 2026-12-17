"""Contrato del servidor MCP, probado como se usa de verdad: subproceso por stdio.

El contrato (nombres, si son de solo lectura, parámetros obligatorios, tipos y valores permitidos)
queda fijado en tests/contrato_mcp.json. En la Pre-Entrega 5 se reemplaza el SQLite simulado por el
sistema legacy: si ese cambio altera el contrato, esta prueba falla antes de que lo note el agente.

Para actualizar el contrato a propósito:
    uv run python tests/test_contrato_mcp.py --regenerar
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cliente_mcp import ConexionMCP  # noqa: E402

CONTRATO = Path(__file__).with_name("contrato_mcp.json")


def contrato_actual(conexion: ConexionMCP) -> dict:
    """Lo que no puede cambiar sin avisar. Las descripciones quedan fuera: se pueden mejorar."""
    contrato = {}
    for h in conexion.listar_herramientas():
        props = h["parametros"].get("properties", {})
        contrato[h["nombre"]] = {
            "solo_lectura": h["solo_lectura"],
            "obligatorios": sorted(h["parametros"].get("required", [])),
            "parametros": {n: {k: p[k] for k in ("type", "enum", "pattern", "minimum")
                               if k in p} for n, p in sorted(props.items())},
        }
    return dict(sorted(contrato.items()))


@pytest.fixture(scope="module")
def stdio(tmp_path_factory):
    """El servidor real, lanzado como subproceso, sobre una base temporal."""
    base = tmp_path_factory.mktemp("contrato") / "expediente.sqlite"
    mp = pytest.MonkeyPatch()
    mp.setenv("BASE_CLIENTE", str(base))
    conexion = ConexionMCP()          # sin argumentos: StdioServerParameters, como el agente
    yield conexion, base
    mp.undo()


def test_el_contrato_no_cambio(stdio):
    conexion, _ = stdio
    esperado = json.loads(CONTRATO.read_text(encoding="utf-8"))
    assert contrato_actual(conexion) == esperado


def test_ida_y_vuelta_por_stdio_escribe_en_la_base(stdio):
    conexion, base = stdio
    leido = conexion.llamar("consultar_operacion", {"id_operacion": "OP-001"})
    assert leido["ok"] and leido["resultado"]["version"] == 3

    escrito = conexion.llamar("actualizar_supuesto", {
        "id_operacion": "OP-001", "campo": "plazo_meses", "valor_nuevo": 48,
        "respaldo": "documentado", "motivo": "Alternativa de 48 meses de la línea LP-DES-48",
        "origen": "Condiciones de financiación LP-DES-48", "responsable": "broker_titular"})
    assert escrito["ok"] and escrito["resultado"]["version_nueva"] == 4

    # Se verifica en la base, sin pasar por el servidor.
    with sqlite3.connect(base) as conexion_sql:
        valor = conexion_sql.execute("SELECT valor FROM supuestos WHERE id_operacion = 'OP-001' "
                                     "AND campo = 'plazo_meses'").fetchone()[0]
        versiones = conexion_sql.execute("SELECT COUNT(*) FROM versiones").fetchone()[0]
    assert valor == 48 and versiones == 1


def test_parametros_invalidos_vuelven_en_espanol_y_sin_url(stdio):
    conexion, _ = stdio
    r = conexion.llamar("consultar_operacion", {"id_operacion": "001"})
    assert not r["ok"]
    assert r["resultado"] == ("Parámetros inválidos para consultar_operacion: 'id_operacion' "
                              "tiene que tener la forma OP-001 (recibí '001').")
    r = conexion.llamar("actualizar_supuesto", {"id_operacion": "OP-001", "campo": "lotes"})
    assert "'campo' tiene que ser uno de:" in r["resultado"] and " o 'tipo_cambio_ars_usd'" in r["resultado"]
    assert "falta el parámetro obligatorio 'valor_nuevo'" in r["resultado"]
    assert "pydantic.dev" not in r["resultado"]


if __name__ == "__main__" and "--regenerar" in sys.argv:
    CONTRATO.write_text(json.dumps(contrato_actual(ConexionMCP()), ensure_ascii=False, indent=2)
                        + "\n", encoding="utf-8")
    print(f"Contrato guardado en {CONTRATO}")
