"""Ingesta: documentos del caso -> fragmentos con metadatos -> ChromaDB.

    uv run python src/ingesta.py                        con el fragmentado de config.toml
    uv run python src/ingesta.py --fragmentado fijo     con la otra configuración

Cada documento de documentos/ es un Markdown con un encabezado de metadatos (documento, título,
operación, categoría y roles que pueden leerlo). Una sección puede restringir más sus roles con
un comentario `<!-- roles: broker -->` debajo del título.

Cada fragmento se guarda con: documento, título, sección, operación, categoría, roles (lista),
fragmento_id y fragmentado. Ningún fragmento cruza el límite de una sección, así que nunca mezcla
texto con permisos distintos.
"""

import argparse
import re
import time
from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

from configuracion import CONFIG, RAIZ

CAMPOS_OBLIGATORIOS = ("documento", "titulo", "operacion", "categoria", "roles")


# --- 1. Leer y limpiar ---------------------------------------------------------
def leer_documento(ruta: Path) -> tuple[dict, str]:
    """Separa el encabezado de metadatos (entre ---) del cuerpo del documento."""
    texto = ruta.read_text(encoding="utf-8").replace("\r\n", "\n")
    coincidencia = re.match(r"^---\n(.*?)\n---\n(.*)$", texto, flags=re.S)
    if not coincidencia:
        raise ValueError(f"{ruta.name}: falta el encabezado de metadatos entre ---")
    metadatos = {}
    for linea in coincidencia.group(1).splitlines():
        clave, _, valor = linea.partition(":")
        metadatos[clave.strip()] = valor.strip()
    faltan = [c for c in CAMPOS_OBLIGATORIOS if not metadatos.get(c)]
    if faltan:
        raise ValueError(f"{ruta.name}: faltan metadatos {faltan}")
    metadatos["roles"] = leer_roles(metadatos["roles"])
    return metadatos, coincidencia.group(2)


def leer_roles(valor: str) -> list[str]:
    """'[broker, contadora]' -> ['broker', 'contadora']."""
    return [r.strip() for r in valor.strip("[] ").split(",") if r.strip()]


def limpiar(texto: str) -> str:
    """Saca marcas de Markdown y deja un solo espacio entre palabras."""
    texto = re.sub(r"\*\*|__|`", "", texto)
    texto = re.sub(r"(?<!\n)\n(?!\n)", " ", texto)  # une las líneas cortadas de un mismo párrafo
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def secciones(cuerpo: str, roles_documento: list[str]) -> list[dict]:
    """Corta el cuerpo por títulos ## y lee los roles propios de cada sección."""
    resultado = []
    for bloque in re.split(r"^## ", cuerpo, flags=re.M)[1:]:
        titulo, _, contenido = bloque.partition("\n")
        roles = roles_documento
        propio = re.search(r"<!--\s*roles:\s*(.*?)\s*-->", contenido)
        if propio:
            roles = leer_roles(propio.group(1))
            # Una sección puede restringir, nunca ampliar, los permisos del documento.
            if not set(roles) <= set(roles_documento):
                raise ValueError(f"la sección '{titulo}' amplía los roles del documento")
            contenido = contenido.replace(propio.group(0), "")
        texto = limpiar(contenido)
        if texto:
            resultado.append({"seccion": titulo.strip(), "texto": texto, "roles": roles})
    return resultado


# --- 2. Fragmentar: dos configuraciones ------------------------------------------
def fragmentar_por_secciones(texto: str, max_caracteres: int) -> list[str]:
    """Una sección entera; si se pasa del máximo, junta párrafos hasta llenarlo."""
    if len(texto) <= max_caracteres:
        return [texto]
    fragmentos, actual = [], ""
    for parrafo in texto.split("\n\n"):
        if actual and len(actual) + len(parrafo) + 2 > max_caracteres:
            fragmentos.append(actual)
            actual = parrafo
        else:
            actual = f"{actual}\n\n{parrafo}" if actual else parrafo
    if actual:
        fragmentos.append(actual)
    return fragmentos


def fragmentar_fijo(texto: str, max_caracteres: int, solapamiento: int) -> list[str]:
    """Ventanas de tamaño fijo con solapamiento, cortando siempre en un espacio."""
    texto = re.sub(r"\s+", " ", texto)
    fragmentos, inicio = [], 0
    while inicio < len(texto):
        fin = min(inicio + max_caracteres, len(texto))
        if fin < len(texto):
            espacio = texto.rfind(" ", inicio, fin)
            fin = espacio if espacio > inicio else fin
        fragmentos.append(texto[inicio:fin].strip())
        if fin >= len(texto):
            break
        siguiente = texto.rfind(" ", inicio, fin - solapamiento)
        inicio = siguiente + 1 if siguiente > inicio else fin
    return [f for f in fragmentos if f]


def fragmentar(texto: str, config: dict) -> list[str]:
    if config["modo"] == "secciones":
        return fragmentar_por_secciones(texto, config["max_caracteres"])
    if config["modo"] == "fijo":
        return fragmentar_fijo(texto, config["max_caracteres"], config["solapamiento"])
    raise ValueError(f"modo de fragmentado desconocido: {config['modo']}")


# --- 3. Guardar en ChromaDB --------------------------------------------------------
def nombre_coleccion(fragmentado: str) -> str:
    return f"documentos_{fragmentado}"


def cliente_chroma(ruta: Path | str | None = None):
    return chromadb.PersistentClient(path=str(ruta or RAIZ / CONFIG["rag"]["carpeta_chroma"]))


def abrir_coleccion(fragmentado: str | None = None, ruta_chroma: Path | str | None = None):
    """La colección ya ingerida (para buscar sin volver a ingerir)."""
    fragmentado = fragmentado or CONFIG["rag"]["fragmentado"]
    return cliente_chroma(ruta_chroma).get_collection(
        nombre_coleccion(fragmentado), embedding_function=DefaultEmbeddingFunction())


def ingestar(carpeta: Path | str | None = None, fragmentado: str | None = None,
             ruta_chroma: Path | str | None = None, verbose: bool = False):
    """Lee la carpeta de documentos y devuelve una colección de ChromaDB.

    Rehace la colección desde cero en cada corrida, así la base siempre refleja los documentos.
    """
    carpeta = Path(carpeta or RAIZ / CONFIG["rag"]["carpeta_documentos"])
    fragmentado = fragmentado or CONFIG["rag"]["fragmentado"]
    config = CONFIG["rag"]["fragmentados"][fragmentado]

    ids, textos, metadatos, resumen = [], [], [], []
    for ruta in sorted(carpeta.glob("*.md")):
        meta, cuerpo = leer_documento(ruta)
        n = 0
        for seccion in secciones(cuerpo, meta["roles"]):
            for texto in fragmentar(seccion["texto"], config):
                n += 1
                fragmento_id = f"{meta['documento']}#{n:03d}"
                ids.append(fragmento_id)
                # Encabezado de contexto: el título y la sección viajan con el texto, así un
                # fragmento suelto ("Valor de mercado: ...") sigue diciendo de qué tasación es.
                textos.append(f"{meta['titulo']} · {seccion['seccion']}\n{texto}")
                metadatos.append({
                    "documento": meta["documento"],
                    "titulo": meta["titulo"],
                    "seccion": seccion["seccion"],
                    "operacion": meta["operacion"],
                    "categoria": meta["categoria"],
                    "roles": seccion["roles"],
                    "fragmento_id": fragmento_id,
                    "fragmentado": fragmentado,
                })
        resumen.append((meta["documento"], meta["operacion"], ", ".join(meta["roles"]), n))

    cliente = cliente_chroma(ruta_chroma)
    nombre = nombre_coleccion(fragmentado)
    if nombre in [c.name for c in cliente.list_collections()]:
        cliente.delete_collection(nombre)
    coleccion = cliente.create_collection(
        nombre, embedding_function=DefaultEmbeddingFunction(),
        metadata={"hnsw:space": "cosine"})  # similitud coseno = 1 - distancia
    coleccion.add(ids=ids, documents=textos, metadatas=metadatos)

    if verbose:
        print(f"Fragmentado '{fragmentado}': {config}")
        print(f"{'Documento':<36} {'Operación':<9} {'Roles':<19} Fragmentos")
        for documento, operacion, roles, n in resumen:
            print(f"{documento:<36} {operacion:<9} {roles:<19} {n}")
        print(f"Total: {len(resumen)} documentos, {len(ids)} fragmentos -> colección "
              f"'{nombre}' en {ruta_chroma or CONFIG['rag']['carpeta_chroma']}/")
    return coleccion


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingesta de los documentos del caso en ChromaDB")
    parser.add_argument("--fragmentado", choices=list(CONFIG["rag"]["fragmentados"]),
                        help="por defecto, el de config.toml")
    parser.add_argument("--todos", action="store_true",
                        help="ingiere con las dos configuraciones de fragmentado")
    args = parser.parse_args()
    nombres = list(CONFIG["rag"]["fragmentados"]) if args.todos else [args.fragmentado]
    for nombre in nombres:
        inicio = time.perf_counter()
        ingestar(fragmentado=nombre, verbose=True)
        print(f"Listo en {time.perf_counter() - inicio:.1f} s\n")
