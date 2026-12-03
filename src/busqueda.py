"""Búsqueda híbrida con permisos: vectorial (ChromaDB) + BM25, fusionadas con RRF.

    buscar(consulta, usuario, k) -> [{documento, fragmento_id, texto, puntaje, ...}]

El filtro por rol se aplica EN la consulta a la base (el `where` de ChromaDB), tanto para la
búsqueda vectorial como para armar el índice BM25. Un fragmento que el usuario no puede ver nunca
sale de la base: no hay un "filtrar después" que se pueda olvidar.
"""

import re
import unicodedata

from rank_bm25 import BM25Okapi

from configuracion import CONFIG
from ingesta import abrir_coleccion
from usuarios import Usuario, filtro_permisos

MODOS = ("hibrida", "vectorial", "bm25")

# Palabras que no ayudan a distinguir documentos (BM25 trabaja con palabras exactas).
VACIAS = set("""a al ante con de del el en es la las lo los o para por que se sin su sus un una
y cual cuales cuanto cuanta como donde quien que hay tiene tienen esta este son fue ser me le
les mi tu""".split())


def tokenizar(texto: str) -> list[str]:
    """Minúsculas, sin acentos. Los códigos (LP-DES-48) quedan enteros y también por partes."""
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    tokens = []
    for palabra in re.findall(r"[a-z0-9]+(?:[-.][a-z0-9]+)*", texto):
        if "-" in palabra:
            tokens.append(palabra)                # el código completo: coincidencia exacta
            tokens.extend(palabra.split("-"))     # y sus partes
        else:
            tokens.append(palabra.replace(".", ""))  # 939.793 -> 939793
    return [t for t in tokens if t not in VACIAS]


def _fragmento(fragmento_id: str, texto: str, meta: dict) -> dict:
    return {"documento": meta["documento"], "fragmento_id": fragmento_id, "texto": texto,
            "seccion": meta["seccion"], "titulo": meta["titulo"],
            "operacion": meta["operacion"], "roles": meta["roles"]}


def ranking_vectorial(coleccion, consulta: str, filtro: dict, n: int) -> list[dict]:
    """Los n fragmentos permitidos más cercanos por embedding (similitud coseno)."""
    r = coleccion.query(query_texts=[consulta], n_results=n, where=filtro)
    return [{**_fragmento(i, t, m), "similitud": round(1 - d, 4)}
            for i, t, m, d in zip(r["ids"][0], r["documents"][0], r["metadatas"][0],
                                  r["distances"][0])]


def ranking_bm25(coleccion, consulta: str, filtro: dict, n: int) -> list[dict]:
    """BM25 sobre los fragmentos permitidos: el índice se arma con lo que el `where` deja pasar."""
    r = coleccion.get(where=filtro)
    if not r["ids"]:
        return []
    indice = BM25Okapi([tokenizar(t) for t in r["documents"]])
    puntajes = indice.get_scores(tokenizar(consulta))
    orden = sorted(range(len(r["ids"])), key=lambda i: puntajes[i], reverse=True)
    return [{**_fragmento(r["ids"][i], r["documents"][i], r["metadatas"][i]),
             "bm25": round(float(puntajes[i]), 4)}
            for i in orden[:n] if puntajes[i] > 0]  # sin ninguna palabra en común no cuenta


def fusionar_rrf(rankings: list[list[dict]], rrf_k: int) -> list[dict]:
    """Reciprocal Rank Fusion: puntaje = suma de 1 / (rrf_k + posición) en cada ranking.

    Usa posiciones, no puntajes: la similitud coseno y BM25 tienen escalas distintas y no se
    pueden sumar directamente.
    """
    fusion: dict[str, dict] = {}
    for ranking in rankings:
        for posicion, fragmento in enumerate(ranking, start=1):
            actual = fusion.setdefault(fragmento["fragmento_id"], {**fragmento, "puntaje": 0.0})
            actual.update({k: v for k, v in fragmento.items() if k in ("similitud", "bm25")})
            actual["puntaje"] += 1 / (rrf_k + posicion)
    return sorted(fusion.values(), key=lambda f: f["puntaje"], reverse=True)


def buscar(consulta: str, usuario: Usuario, k: int | None = None, modo: str = "hibrida",
           coleccion=None) -> list[dict]:
    """Los k fragmentos más relevantes que el usuario puede ver.

    Cada fragmento trae documento, fragmento_id, texto y puntaje (RRF en la híbrida; similitud o
    BM25 en los otros modos), más sección, título y la similitud vectorial si la tiene.
    """
    if modo not in MODOS:
        raise ValueError(f"modo desconocido: {modo} (usá {', '.join(MODOS)})")
    rag = CONFIG["rag"]
    k = k or rag["k"]
    coleccion = coleccion or abrir_coleccion()
    filtro = filtro_permisos(usuario)  # el permiso viaja DENTRO de la consulta
    n = rag["candidatos"]

    if modo == "vectorial":
        resultado = [{**f, "puntaje": f["similitud"]}
                     for f in ranking_vectorial(coleccion, consulta, filtro, n)]
    elif modo == "bm25":
        resultado = [{**f, "puntaje": f["bm25"]}
                     for f in ranking_bm25(coleccion, consulta, filtro, n)]
    else:
        vectorial = ranking_vectorial(coleccion, consulta, filtro, n)
        lexico = ranking_bm25(coleccion, consulta, filtro, n)
        resultado = fusionar_rrf([vectorial, lexico], rag["rrf_k"])
        # La similitud vectorial sirve como medida absoluta de evidencia (RRF es relativo).
        similitudes = {f["fragmento_id"]: f["similitud"] for f in vectorial}
        for f in resultado:
            f["similitud"] = similitudes.get(f["fragmento_id"], f.get("similitud"))
            f["puntaje"] = round(f["puntaje"], 5)
    return resultado[:k]
