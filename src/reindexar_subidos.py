"""PDF subidos por la API: indexarlos en ChromaDB y volver a indexarlos después de una re-ingesta.

Cada PDF que sube el broker (POST /documentos) se guarda en CARPETA_DOCUMENTOS junto con un
`<archivo>.pdf.json` con sus metadatos de permiso (titulo, operacion, categoria, roles,
fecha_subida). Ese .json es la fuente de verdad de los permisos del PDF: sin él, el PDF no se
indexa (falla cerrada: un documento sin permisos conocidos no le llega a nadie).

`ingesta.py` reconstruye la colección solo con los Markdown, así que borra los fragmentos de los
PDF. Este script los vuelve a agregar:

    uv run python src/reindexar_subidos.py                 re-agrega los PDF a la colección
    uv run python src/reindexar_subidos.py --con-ingesta   primero los .md (ingesta) y después los PDF

No cambia la lógica del motor: fragmenta con las mismas funciones de ingesta.py (limpiar y
fragmentar, con el fragmentado de config.toml) y guarda los mismos metadatos que los Markdown, así
que el filtro de permisos de usuarios.py se aplica igual a los fragmentos de un PDF.
"""

import argparse
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from pydantic import BaseModel, Field, field_validator
from pypdf import PdfReader

from configuracion import CONFIG, RAIZ
from ingesta import cliente_chroma, fragmentar, ingestar, leer_roles, limpiar, nombre_coleccion
from usuarios import OPERACION_GENERAL, Rol

PREFIJO = "pdf_"  # los id de los PDF nunca chocan con los de los Markdown (op001_..., manual_...)


# --- Dónde viven los datos: configurable por .env, sin tocar código ------------------
def _ruta(variable: str, por_defecto: str) -> Path:
    ruta = Path(os.getenv(variable) or por_defecto)
    return ruta if ruta.is_absolute() else RAIZ / ruta


def carpeta_documentos() -> Path:
    return _ruta("CARPETA_DOCUMENTOS", "datos/documentos")


def carpeta_chroma() -> Path:
    return _ruta("CARPETA_CHROMA", "datos/chroma")


def coleccion_para_escribir(ruta_chroma: Path | str | None = None):
    """La colección del fragmentado activo; si no existe, la crea igual que ingesta.py."""
    return cliente_chroma(ruta_chroma or carpeta_chroma()).get_or_create_collection(
        nombre_coleccion(CONFIG["rag"]["fragmentado"]),
        embedding_function=DefaultEmbeddingFunction(),
        metadata={"hnsw:space": "cosine"})


# --- Metadatos de permiso de un PDF ------------------------------------------------------
class MetadatosPDF(BaseModel):
    titulo: str = Field(min_length=3, max_length=200)
    operacion: str = Field(pattern=rf"^(OP-\d{{3}}|{OPERACION_GENERAL})$")
    categoria: str = Field(min_length=1, max_length=50)
    roles: list[Rol] = Field(default_factory=lambda: [Rol.broker], min_length=1)
    fecha_subida: str | None = None

    @field_validator("roles", mode="before")
    @classmethod
    def separar_roles(cls, valor):
        """Acepta 'broker,contadora', '[broker, contadora]' o una lista."""
        if isinstance(valor, str):
            return leer_roles(valor)
        return valor


def id_documento(nombre_archivo: str) -> str:
    """'Tasación Final (v2).pdf' -> 'pdf_tasacion_final_v2'. También es el nombre en disco."""
    base = unicodedata.normalize("NFKD", Path(nombre_archivo).stem.lower())
    base = "".join(c for c in base if not unicodedata.combining(c))
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:80] or "documento"
    return PREFIJO + base


def ruta_metadatos(ruta_pdf: Path) -> Path:
    return ruta_pdf.with_name(ruta_pdf.name + ".json")


def guardar_metadatos(ruta_pdf: Path, meta: MetadatosPDF) -> Path:
    datos = meta.model_dump(mode="json")
    datos["fecha_subida"] = datos["fecha_subida"] or datetime.now(timezone.utc).isoformat(
        timespec="seconds")
    ruta = ruta_metadatos(ruta_pdf)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta


# --- Indexar: una sección por página --------------------------------------------------
def indexar_pdf(coleccion, ruta_pdf: Path, meta: MetadatosPDF) -> int:
    """Fragmenta el PDF (una sección por página) y lo guarda con sus metadatos de permiso.

    Si el documento ya estaba indexado, reemplaza sus fragmentos. Devuelve cuántos generó.
    """
    documento = ruta_pdf.stem
    fragmentado = CONFIG["rag"]["fragmentado"]
    config = CONFIG["rag"]["fragmentados"][fragmentado]
    roles = [r.value for r in meta.roles]

    ids, textos, metadatos = [], [], []
    for numero, pagina in enumerate(PdfReader(ruta_pdf).pages, start=1):
        texto = limpiar(pagina.extract_text() or "")
        if not texto:
            continue
        seccion = f"Página {numero}"
        for fragmento in fragmentar(texto, config):
            fragmento_id = f"{documento}#{len(ids) + 1:03d}"
            ids.append(fragmento_id)
            # El mismo encabezado de contexto que los Markdown: "título · sección".
            textos.append(f"{meta.titulo} · {seccion}\n{fragmento}")
            metadatos.append({
                "documento": documento,
                "titulo": meta.titulo,
                "seccion": seccion,
                "operacion": meta.operacion,
                "categoria": meta.categoria,
                "roles": roles,
                "fragmento_id": fragmento_id,
                "fragmentado": fragmentado,
            })

    coleccion.delete(where={"documento": documento})
    if ids:
        coleccion.add(ids=ids, documents=textos, metadatas=metadatos)
    return len(ids)


def reindexar(carpeta: Path | None = None, coleccion=None, verbose: bool = False) -> dict:
    """Vuelve a indexar todos los PDF de la carpeta a partir de sus .json.

    Devuelve {documento: fragmentos}. Un PDF sin .json (o con un .json inválido) se saltea.
    """
    carpeta = carpeta or carpeta_documentos()
    coleccion = coleccion or coleccion_para_escribir()
    resultado = {}
    for ruta_pdf in sorted(carpeta.glob("*.pdf")):
        ruta_json = ruta_metadatos(ruta_pdf)
        if not ruta_json.exists():
            if verbose:
                print(f"SALTEADO {ruta_pdf.name}: falta {ruta_json.name} (sin permisos, no se indexa)")
            continue
        try:
            meta = MetadatosPDF.model_validate_json(ruta_json.read_text(encoding="utf-8"))
        except ValueError as error:
            if verbose:
                print(f"SALTEADO {ruta_pdf.name}: {ruta_json.name} inválido: {error}")
            continue
        resultado[ruta_pdf.stem] = indexar_pdf(coleccion, ruta_pdf, meta)
        if verbose:
            print(f"{ruta_pdf.stem:<40} {meta.operacion:<8} {', '.join(r.value for r in meta.roles):<19}"
                  f" {resultado[ruta_pdf.stem]} fragmentos")
    return resultado


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Vuelve a indexar los PDF subidos por la API")
    parser.add_argument("--con-ingesta", action="store_true",
                        help="antes, ingiere los .md de CARPETA_DOCUMENTOS en CARPETA_CHROMA "
                             "(rehace la colección desde cero)")
    args = parser.parse_args()
    carpeta, chroma = carpeta_documentos(), carpeta_chroma()
    if not carpeta.exists():
        raise SystemExit(f"No existe la carpeta de documentos: {carpeta}")
    print(f"Documentos: {carpeta}\nChromaDB:   {chroma}\n")
    if args.con_ingesta:
        if any(carpeta.glob("*.md")):
            ingestar(carpeta=carpeta, ruta_chroma=chroma, verbose=True)
            print()
        else:
            print("No hay .md en la carpeta: se saltea la ingesta.\n")
    total = reindexar(carpeta, coleccion_para_escribir(chroma), verbose=True)
    print(f"\nListo: {len(total)} PDF, {sum(total.values())} fragmentos.")
