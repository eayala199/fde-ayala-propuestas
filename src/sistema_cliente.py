"""Sistema del cliente SIMULADO (Pre-Entrega 4): el expediente de cada operación en SQLite.

Es lo que el servidor MCP consulta y modifica. Sigue la regla del Manual Maestro: "cada cambio de
supuesto genera una nueva versión del expediente, con el valor anterior, el valor nuevo, el motivo,
el origen del dato y el responsable", y un cambio devuelve la operación a "borrador".

En la Pre-Entrega 5 este módulo se reemplaza por la integración con el sistema legacy. El servidor
MCP (src/servidor_mcp.py) no cambia su contrato: solo llama a estas cuatro funciones.

    uv run python src/sistema_cliente.py              muestra el expediente actual
    uv run python src/sistema_cliente.py --reiniciar  vuelve a los datos iniciales (ficticios)
"""

import argparse
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from configuracion import CONFIG, RAIZ
from contratos import UNIDAD_EXPEDIENTE, CampoCifra, Respaldo

ESQUEMA = """
CREATE TABLE operaciones (
    id_operacion TEXT PRIMARY KEY,
    nombre       TEXT NOT NULL,
    descripcion  TEXT NOT NULL,
    estado       TEXT NOT NULL CHECK (estado IN ('borrador', 'enviable')),
    version      INTEGER NOT NULL
);
CREATE TABLE supuestos (
    id_operacion TEXT NOT NULL REFERENCES operaciones(id_operacion),
    campo        TEXT NOT NULL,
    valor        REAL NOT NULL CHECK (valor >= 0),
    unidad       TEXT NOT NULL,
    respaldo     TEXT NOT NULL,
    fuente       TEXT NOT NULL,
    actualizado  TEXT NOT NULL,
    PRIMARY KEY (id_operacion, campo)
);
CREATE TABLE versiones (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    id_operacion   TEXT NOT NULL REFERENCES operaciones(id_operacion),
    version        INTEGER NOT NULL,
    campo          TEXT NOT NULL,
    valor_anterior REAL,
    valor_nuevo    REAL NOT NULL,
    respaldo       TEXT NOT NULL,
    motivo         TEXT NOT NULL,
    origen         TEXT NOT NULL,
    responsable    TEXT NOT NULL,
    fecha          TEXT NOT NULL
);
"""

# Datos ficticios, coherentes con los documentos de la PE3. El expediente de OP-001 todavía tiene
# los supuestos viejos: 168 lotes (el plano), el costo de infraestructura estimado a USD 12/m2 y
# las cifras del audio del desarrollador, que el broker no confirmó.
FECHA_INICIAL = "2026-10-15T10:00:00"
OPERACIONES = [
    ("OP-001", "Proyecto A", "Loteo de la segunda etapa en el Gran San Miguel de Tucumán",
     "enviable", 3),
    ("OP-002", "Proyecto B", "Edificio de 24 departamentos en Yerba Buena", "borrador", 1),
]
SUPUESTOS = [
    ("OP-001", "cantidad_lotes", 168, "documentado", "Plano PL-A-02 revisión 3"),
    ("OP-001", "superficie_total_m2", 78316, "documentado", "Tasación TAS-2026-0412"),
    ("OP-001", "superficie_lote_m2", 300, "documentado", "Plano PL-A-02 revisión 3"),
    ("OP-001", "precio_venta_usd", 12000, "declarado", "Precio de lista por lote del desarrollador"),
    ("OP-001", "valor_tasacion_usd", 939793, "documentado",
     "Tasación TAS-2026-0412, valor de mercado"),
    ("OP-001", "costo_infraestructura_usd", 939792, "estimado",
     "Excel de proyecciones v2: USD 12/m2 estimado por el desarrollador, sin presupuesto"),
    ("OP-001", "monto_financiamiento_usd", 400000, "estimado", "Audio del desarrollador del 10/10/2026"),
    ("OP-001", "tasa_anual_pct", 14, "estimado", "Audio del desarrollador del 10/10/2026"),
    ("OP-001", "plazo_meses", 36, "estimado", "Audio del desarrollador del 10/10/2026"),
    ("OP-001", "tipo_cambio_ars_usd", 1580, "documentado", "Presupuesto PRES-INF-0923"),
    ("OP-002", "tipo_cambio_ars_usd", 1580, "declarado", "Referencia del broker para el Proyecto B"),
]


class ErrorSistema(ValueError):
    """Un pedido que el sistema del cliente rechaza (operación inexistente, valor fuera de rango)."""


def ruta_base() -> Path:
    """BASE_CLIENTE en el entorno (los tests usan una temporal) o la de config.toml."""
    return Path(os.getenv("BASE_CLIENTE") or RAIZ / CONFIG["agente"]["base_cliente"])


def conectar(ruta: Path | None = None) -> sqlite3.Connection:
    """Abre la base; si no existe, la crea con los datos iniciales."""
    ruta = ruta or ruta_base()
    nueva = not ruta.exists()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta)
    conexion.row_factory = sqlite3.Row
    if nueva:
        cargar_datos_iniciales(conexion)
    return conexion


@contextmanager
def abrir():
    """Una conexión por operación: commit si todo salió bien, rollback si no, y siempre se cierra
    (en Windows un archivo SQLite abierto no se puede borrar ni reiniciar)."""
    conexion = conectar()
    try:
        yield conexion
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.close()


def cargar_datos_iniciales(conexion: sqlite3.Connection) -> None:
    conexion.executescript(ESQUEMA)
    conexion.executemany("INSERT INTO operaciones VALUES (?, ?, ?, ?, ?)", OPERACIONES)
    conexion.executemany(
        "INSERT INTO supuestos VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(op, campo, valor, UNIDAD_EXPEDIENTE[CampoCifra(campo)].value, respaldo, fuente,
          FECHA_INICIAL) for op, campo, valor, respaldo, fuente in SUPUESTOS])
    conexion.commit()


def reiniciar(ruta: Path | None = None) -> Path:
    ruta = ruta or ruta_base()
    ruta.unlink(missing_ok=True)
    conectar(ruta).close()
    return ruta


def _operacion(conexion, id_operacion: str) -> sqlite3.Row:
    fila = conexion.execute("SELECT * FROM operaciones WHERE id_operacion = ?",
                            (id_operacion,)).fetchone()
    if fila is None:
        existentes = [f[0] for f in conexion.execute("SELECT id_operacion FROM operaciones")]
        raise ErrorSistema(f"La operación {id_operacion} no existe. Existen: {', '.join(existentes)}")
    return fila


# --- Las cuatro funciones que usa el servidor MCP -----------------------------------------------
def listar_operaciones() -> list[dict]:
    with abrir() as conexion:
        return [dict(f) for f in conexion.execute(
            "SELECT id_operacion, nombre, descripcion, estado, version FROM operaciones "
            "ORDER BY id_operacion")]


def consultar_operacion(id_operacion: str, incluir_historial: bool = False) -> dict:
    with abrir() as conexion:
        operacion = dict(_operacion(conexion, id_operacion))
        operacion["supuestos"] = [dict(f) for f in conexion.execute(
            "SELECT campo, valor, unidad, respaldo, fuente, actualizado FROM supuestos "
            "WHERE id_operacion = ? ORDER BY rowid", (id_operacion,))]
        if incluir_historial:
            operacion["historial"] = historial(conexion, id_operacion)
        return operacion


def historial(conexion, id_operacion: str, limite: int = 10) -> list[dict]:
    return [dict(f) for f in conexion.execute(
        "SELECT version, campo, valor_anterior, valor_nuevo, respaldo, motivo, origen, "
        "responsable, fecha FROM versiones WHERE id_operacion = ? ORDER BY id DESC LIMIT ?",
        (id_operacion, limite))]


def actualizar_supuesto(id_operacion: str, campo: str, valor_nuevo: float, respaldo: str,
                        motivo: str, origen: str, responsable: str) -> dict:
    """Cambia un supuesto y registra una versión nueva. La operación vuelve a "borrador"."""
    campo = CampoCifra(campo)
    respaldo = Respaldo(respaldo)
    if valor_nuevo < 0:
        raise ErrorSistema("El valor no puede ser negativo.")
    if campo is CampoCifra.tasa_anual_pct and valor_nuevo > 300:
        raise ErrorSistema("La tasa anual tiene que estar entre 0 y 300.")
    ahora = datetime.now().isoformat(timespec="seconds")
    with abrir() as conexion:
        operacion = _operacion(conexion, id_operacion)
        fila = conexion.execute("SELECT valor FROM supuestos WHERE id_operacion = ? AND campo = ?",
                                (id_operacion, campo.value)).fetchone()
        anterior = fila["valor"] if fila else None
        if anterior == valor_nuevo:
            raise ErrorSistema(f"{campo.value} ya vale {valor_nuevo} en {id_operacion}: no hay cambio.")
        version = operacion["version"] + 1
        unidad = UNIDAD_EXPEDIENTE[campo].value
        conexion.execute(
            "INSERT INTO supuestos VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id_operacion, campo) "
            "DO UPDATE SET valor = excluded.valor, respaldo = excluded.respaldo, "
            "fuente = excluded.fuente, actualizado = excluded.actualizado",
            (id_operacion, campo.value, valor_nuevo, unidad, respaldo.value, origen, ahora))
        conexion.execute(
            "INSERT INTO versiones (id_operacion, version, campo, valor_anterior, valor_nuevo, "
            "respaldo, motivo, origen, responsable, fecha) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (id_operacion, version, campo.value, anterior, valor_nuevo, respaldo.value, motivo,
             origen, responsable, ahora))
        conexion.execute("UPDATE operaciones SET version = ?, estado = 'borrador' "
                         "WHERE id_operacion = ?", (version, id_operacion))
    return {"id_operacion": id_operacion, "version_nueva": version, "campo": campo.value,
            "valor_anterior": anterior, "valor_nuevo": valor_nuevo, "unidad": unidad,
            "respaldo": respaldo.value, "estado": "borrador",
            "nota": "La operación vuelve a borrador: la propuesta necesita una nueva aprobación "
                    "del broker antes de enviarse."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Expediente simulado del cliente (SQLite)")
    parser.add_argument("--reiniciar", action="store_true", help="vuelve a los datos iniciales")
    if parser.parse_args().reiniciar:
        print(f"Base reiniciada: {reiniciar()}")
    for op in listar_operaciones():
        print(json.dumps(consultar_operacion(op["id_operacion"], incluir_historial=True),
                         ensure_ascii=False, indent=2))
