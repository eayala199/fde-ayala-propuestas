"""Servidor MCP del expediente de operaciones (Pre-Entrega 4).

Expone el sistema del cliente (src/sistema_cliente.py) como herramientas MCP con parámetros
tipados. Dos de lectura y una de escritura:

    listar_operaciones()                         lectura
    consultar_operacion(id_operacion, ...)       lectura
    actualizar_supuesto(id_operacion, campo, valor_nuevo, respaldo, motivo, origen, responsable)
                                                 ESCRITURA: el agente la ejecuta solo si una
                                                 persona la aprueba

Este archivo es el CONTRATO: nombres, parámetros, tipos y descripciones. En la Pre-Entrega 5 se
cambia lo que hay detrás (el SQLite simulado por el sistema legacy) sin tocar nada de acá arriba.

Transporte stdio: lo lanza el cliente (src/cliente_mcp.py o el agente) como subproceso.
    uv run python src/servidor_mcp.py
"""

import sys
from pathlib import Path
from typing import Annotated

sys.path.insert(0, str(Path(__file__).resolve().parent))  # para correrlo como subproceso

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

import sistema_cliente
from contratos import CampoCifra, Respaldo

def explicar_error(e: dict) -> str:
    """Un error de Pydantic en una oración en español, sin la URL de errors.pydantic.dev."""
    campo = str(e["loc"][-1]) if e.get("loc") else "argumentos"
    recibido = e.get("input")
    ctx = e.get("ctx") or {}
    tipo = e["type"]
    if tipo == "missing":
        return f"falta el parámetro obligatorio '{campo}'"
    if tipo == "string_pattern_mismatch" and campo == "id_operacion":
        return f"'id_operacion' tiene que tener la forma OP-001 (recibí {recibido!r})"
    if tipo == "enum":
        return (f"'{campo}' tiene que ser uno de: {str(ctx.get('expected', '')).replace(' or ', ' o ')} "
                f"(recibí {recibido!r})")
    if tipo in ("greater_than_equal", "greater_than"):
        return f"'{campo}' tiene que ser >= {ctx.get('ge', ctx.get('gt'))} (recibí {recibido!r})"
    if tipo == "string_too_short":
        return f"'{campo}' tiene que tener al menos {ctx.get('min_length')} caracteres"
    if tipo == "string_too_long":
        return f"'{campo}' tiene que tener como máximo {ctx.get('max_length')} caracteres"
    if tipo.endswith("_parsing") or tipo.endswith("_type"):
        return f"'{campo}' tiene un tipo inválido (recibí {recibido!r})"
    return f"'{campo}': {e['msg']}"


class ServidorExpediente(MCPServer):
    """Igual que MCPServer, pero los parámetros inválidos vuelven como un mensaje corto en español
    que el modelo puede leer para corregirse. No cambia nombres, tipos ni esquemas."""

    async def call_tool(self, name, arguments, context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as error:
            causa = error.__cause__
            if isinstance(error, UnexpectedToolError) or not isinstance(causa, ValidationError):
                raise
            problemas = "; ".join(explicar_error(e) for e in causa.errors())
            raise ToolError(f"Parámetros inválidos para {name}: {problemas}.") from causa


servidor = ServidorExpediente(
    name="expediente-operaciones",
    log_level="WARNING",  # stdout es el canal MCP; los avisos van a stderr y solo si importan
    instructions=(
        "Expediente de las operaciones inmobiliarias del broker: supuestos vigentes (cifras con "
        "su respaldo y fuente) e historial de versiones. Las cifras de los documentos (tasación, "
        "plano, presupuesto) NO están acá: están en el buscador de documentos."),
)

IdOperacion = Annotated[str, Field(pattern=r"^OP-\d{3}$",
                                   description="Código del expediente, por ejemplo OP-001")]

SOLO_LECTURA = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
ESCRITURA = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)


def _error(error: Exception) -> ToolError:
    """Los errores del sistema vuelven como resultado de error (is_error), para que el modelo los
    lea y se corrija, en vez de cortar la conexión."""
    return ToolError(str(error))


@servidor.tool(annotations=SOLO_LECTURA)
def listar_operaciones() -> dict:
    """Lista las operaciones (expedientes) del broker: código, nombre, descripción, estado
    ("borrador" o "enviable") y número de versión. Usala cuando no sepas el código de la
    operación o te pregunten qué operaciones hay."""
    return {"operaciones": sistema_cliente.listar_operaciones()}


@servidor.tool(annotations=SOLO_LECTURA)
def consultar_operacion(
    id_operacion: IdOperacion,
    incluir_historial: Annotated[bool, Field(
        description="true para sumar las últimas 10 versiones (qué cambió, valor anterior, "
                    "motivo y responsable)")] = False,
) -> dict:
    """Devuelve el expediente de UNA operación: estado, versión y los supuestos VIGENTES que
    usa la propuesta (cantidad de lotes, superficies, precio de venta, tasación, costo de
    infraestructura, monto, tasa y plazo del financiamiento, tipo de cambio), cada uno con su
    unidad, respaldo (documentado, declarado o estimado) y fuente. Usala para saber qué cifra
    está cargada hoy, antes de proponer un cambio, o para comparar el expediente con un
    documento. No sirve para leer documentos: para eso está buscar_documentos."""
    try:
        return sistema_cliente.consultar_operacion(id_operacion, incluir_historial)
    except sistema_cliente.ErrorSistema as error:
        raise _error(error) from error


@servidor.tool(annotations=ESCRITURA)
def actualizar_supuesto(
    id_operacion: IdOperacion,
    campo: Annotated[CampoCifra, Field(description="Qué supuesto cambia")],
    valor_nuevo: Annotated[float, Field(
        ge=0, description="El valor nuevo en la unidad del expediente: los montos *_usd en USD, "
                          "superficies en m2, tasa en porcentaje (14 = 14 %), plazo en meses")],
    respaldo: Annotated[Respaldo, Field(
        description="documentado (tasación, plano, presupuesto, contrato), declarado (lo afirma "
                    "una persona por mensaje, mail o reunión) o estimado (aproximado o dudoso)")],
    motivo: Annotated[str, Field(min_length=10, max_length=300,
                                 description="Por qué cambia, en una oración")],
    origen: Annotated[str, Field(min_length=5, max_length=200, description=(
        "De dónde sale el dato: documento, mensaje o reunión, con su fecha si la tiene"))],
    responsable: Annotated[str, Field(min_length=1, max_length=60, description=(
        "Usuario que pide el cambio. Lo completa el sistema con el usuario de la conversación"))],
) -> dict:
    """MODIFICA el expediente: cambia UN supuesto de una operación y registra una versión nueva
    con el valor anterior, el nuevo, el motivo, el origen y el responsable. La operación vuelve a
    "borrador" y la propuesta necesita otra aprobación antes de enviarse. Usala solo cuando el
    usuario pide cargar o corregir una cifra del expediente; nunca para consultar. Requiere la
    aprobación de una persona antes de ejecutarse."""
    try:
        return sistema_cliente.actualizar_supuesto(
            id_operacion, campo.value, valor_nuevo, respaldo.value, motivo, origen, responsable)
    except sistema_cliente.ErrorSistema as error:
        raise _error(error) from error


if __name__ == "__main__":
    servidor.run("stdio")
