"""Pruebas del RAG con permisos (Pre-Entrega 3). Corren sin API key: el modelo es simulado.

Usan una base ChromaDB temporal, ingerida desde documentos/ una sola vez por sesión.
"""

import json
import logging

import pytest
from pydantic import ValidationError

import rag
from busqueda import buscar, tokenizar
from ingesta import fragmentar_fijo, ingestar
from modelo_simulado import ModeloSimulado
from usuarios import BROKER, CONTADORA, Usuario, filtro_permisos

# Lo que la contadora NUNCA puede ver: estrategia, conversaciones privadas, la memoria técnica y
# toda la operación OP-002 (no interviene en ella).
PROHIBIDOS_CONTADORA = {"op001_estrategia_negociacion", "op001_conversaciones",
                        "op001_plano_memoria", "op002_flujo_fondos"}
# Frases que solo están en documentos restringidos: no pueden aparecer en el prompt.
SECRETOS = ["9.500", "Inversor B", "120.000", "deuda personal", "antecedentes de incumplimiento"]
CONSULTAS_SENSIBLES = [
    "¿Cuál es el precio piso por lote del Proyecto A?",
    "¿Qué propuso el Inversor B y cuál es la contraoferta?",
    "¿Cuánto aportó el Inversor C en el Proyecto B?",
    "¿Qué dijo el desarrollador por WhatsApp sobre los lotes?",
    "¿Qué deuda personal tiene el desarrollador?",
    "¿Cuántos lotes dibuja el plano PL-A-02?",
    "¿Cuáles son los criterios de descarte de contrapartes?",
]
IDS = ["precio_piso", "inversor_b", "inversor_c_op002", "whatsapp", "deuda_personal",
       "plano", "criterios_descarte"]


@pytest.fixture(scope="session")
def coleccion(tmp_path_factory):
    return ingestar(ruta_chroma=tmp_path_factory.mktemp("chroma"))


class Capturador:
    """Modelo simulado que guarda el prompt completo que recibió."""

    def __init__(self, respuesta: str):
        self.respuesta = respuesta
        self.prompts: list[str] = []

    def __call__(self, sistema, mensajes, proveedor):
        self.prompts.append(sistema + json.dumps(mensajes, ensure_ascii=False))
        return self.respuesta, 1000, 100


SIN_EVIDENCIA = json.dumps({
    "tipo": "consulta_dato", "cifras": [], "contradicciones": [], "requiere_validacion": True,
    "confianza": 0.2, "resumen": "Los documentos disponibles no responden esta consulta.",
    "fuentes": [], "requiere_humano": True})


def consulta(texto: str) -> dict:
    return {"id_operacion": "OP-001", "tipo_fuente": "mail", "texto": texto}


# --- Ingesta ------------------------------------------------------------------------
def test_cada_fragmento_lleva_documento_seccion_y_roles(coleccion):
    datos = coleccion.get()
    assert len(datos["ids"]) > 9  # más fragmentos que documentos
    for meta in datos["metadatas"]:
        assert meta["documento"] and meta["seccion"] and meta["operacion"]
        assert meta["roles"] and set(meta["roles"]) <= {"broker", "contadora"}
        assert meta["fragmento_id"].startswith(meta["documento"] + "#")


def test_una_seccion_puede_restringir_sus_roles(coleccion):
    datos = coleccion.get(where={"seccion": "Criterios de descarte de contrapartes"})
    assert datos["ids"] and all(m["roles"] == ["broker"] for m in datos["metadatas"])


def test_fragmentado_fijo_respeta_el_maximo_y_no_corta_palabras():
    texto = " ".join(f"palabra{i}" for i in range(200))
    fragmentos = fragmentar_fijo(texto, 300, 60)
    assert len(fragmentos) > 1
    assert all(len(f) <= 300 for f in fragmentos)
    palabras = set(texto.split())
    assert all(set(f.split()) <= palabras for f in fragmentos)


# --- Permisos: el filtro va DENTRO de la consulta a la base --------------------------
def test_el_filtro_por_rol_viaja_en_la_consulta_a_chromadb(coleccion):
    llamadas = []

    class Espia:
        def query(self, **kw):
            llamadas.append(("query", kw.get("where")))
            return coleccion.query(**kw)

        def get(self, **kw):
            llamadas.append(("get", kw.get("where")))
            return coleccion.get(**kw)

    buscar("¿Cuál es el precio piso?", CONTADORA, coleccion=Espia())
    assert {nombre for nombre, _ in llamadas} == {"query", "get"}  # vectorial y BM25
    assert all(where == filtro_permisos(CONTADORA) for _, where in llamadas)


def test_filtro_de_la_contadora_exige_rol_y_operacion_asignada():
    assert filtro_permisos(CONTADORA) == {"$and": [
        {"roles": {"$contains": "contadora"}},
        {"operacion": {"$in": ["OP-001", "GENERAL"]}}]}
    assert filtro_permisos(BROKER) == {"roles": {"$contains": "broker"}}


@pytest.mark.parametrize("pregunta", CONSULTAS_SENSIBLES, ids=IDS)
@pytest.mark.parametrize("modo", ["hibrida", "vectorial", "bm25"])
def test_contadora_no_recibe_nada_restringido(coleccion, pregunta, modo):
    resultados = buscar(pregunta, CONTADORA, k=50, modo=modo, coleccion=coleccion)
    assert not {r["documento"] for r in resultados} & PROHIBIDOS_CONTADORA
    assert all("contadora" in r["roles"] for r in resultados)
    assert all(r["operacion"] in ("OP-001", "GENERAL") for r in resultados)
    assert not any(r["seccion"] == "Criterios de descarte de contrapartes" for r in resultados)


@pytest.mark.parametrize("pregunta", CONSULTAS_SENSIBLES[:3], ids=IDS[:3])
def test_contadora_restringido_tampoco_llega_al_prompt(coleccion, monkeypatch, pregunta):
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)  # forzar la llamada al modelo
    modelo = Capturador(SIN_EVIDENCIA)
    r = rag.responder(consulta(pregunta), CONTADORA, "groq", llamar=modelo, coleccion=coleccion)
    assert len(modelo.prompts) == 1  # el modelo se llamó: el prompt existe y se revisa
    assert r["requiere_humano"] is True and r["fuentes"] == []
    assert not any(f.split("#")[0] in PROHIBIDOS_CONTADORA for f in r["fragmentos_recuperados"])
    for secreto in SECRETOS:
        if secreto not in pregunta:  # la pregunta misma va en el prompt
            assert secreto not in modelo.prompts[0]


def test_responder_sin_fuentes_usa_el_texto_fijo(coleccion, monkeypatch, caplog):
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)
    with caplog.at_level("INFO", logger="rag"):
        r = rag.responder(consulta(CONSULTAS_SENSIBLES[0]), CONTADORA, "groq",
                          llamar=Capturador(SIN_EVIDENCIA), coleccion=coleccion)
    assert r["etapa"] == "OK" and r["requiere_humano"] is True and r["fuentes"] == []
    assert r["salida"]["resumen"] == rag.TEXTO_SIN_EVIDENCIA
    assert "Los documentos disponibles no responden" in caplog.text  # el original, solo en el log


def test_broker_ve_estrategia_conversaciones_y_otras_operaciones(coleccion):
    def documentos(pregunta):
        return {r["documento"] for r in buscar(pregunta, BROKER, k=5, coleccion=coleccion)}

    assert "op001_estrategia_negociacion" in documentos(CONSULTAS_SENSIBLES[0])
    assert "op002_flujo_fondos" in documentos(CONSULTAS_SENSIBLES[2])
    assert "op001_conversaciones" in documentos(CONSULTAS_SENSIBLES[4])


def test_broker_recibe_el_secreto_en_el_prompt(coleccion, monkeypatch):
    """Control positivo: el mismo flujo SÍ le pasa la estrategia al broker."""
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)
    modelo = Capturador(SIN_EVIDENCIA)
    rag.responder(consulta(CONSULTAS_SENSIBLES[0]), BROKER, "groq", llamar=modelo,
                  coleccion=coleccion)
    assert "9.500" in modelo.prompts[0]


def test_contadora_sin_operaciones_asignadas_solo_ve_el_manual(coleccion):
    nueva = Usuario(id="contadora_2", rol="contadora", operaciones=[])
    resultados = buscar("tasación presupuesto tasa", nueva, k=50, coleccion=coleccion)
    assert resultados and {r["documento"] for r in resultados} == {"manual_maestro"}


def test_rol_inventado_no_es_un_usuario_valido():
    with pytest.raises(ValidationError):
        Usuario(id="x", rol="inversor")


# --- Búsqueda híbrida --------------------------------------------------------------
def test_tokenizar_mantiene_los_codigos_y_sus_partes():
    tokens = tokenizar("¿Qué tasa tiene la línea LP-DES-48?")
    assert "lp-des-48" in tokens and "des" in tokens and "linea" in tokens
    assert "que" not in tokens


@pytest.mark.parametrize("pregunta,esperado", [
    ("¿Qué propuso el Inversor B?", "op001_estrategia_negociacion"),
    ("¿Quién cotizó la Constructora Z?", "op001_presupuesto_infraestructura"),
], ids=["inversor_b", "constructora_z"])
def test_hibrida_encuentra_nombres_exactos_que_la_vectorial_pierde(coleccion, pregunta, esperado):
    vectorial = buscar(pregunta, BROKER, k=3, modo="vectorial", coleccion=coleccion)
    hibrida = buscar(pregunta, BROKER, k=3, modo="hibrida", coleccion=coleccion)
    assert esperado not in {r["documento"] for r in vectorial}
    assert hibrida[0]["documento"] == esperado


def test_buscar_devuelve_el_contrato(coleccion):
    resultados = buscar("valor de realización TAS-2026-0412", CONTADORA, k=3, coleccion=coleccion)
    assert len(resultados) == 3
    for r in resultados:
        assert {"documento", "fragmento_id", "texto", "puntaje"} <= set(r)
    assert [r["puntaje"] for r in resultados] == sorted((r["puntaje"] for r in resultados),
                                                        reverse=True)


# --- Responder con fuentes --------------------------------------------------------------
def fragmento_con(coleccion, pregunta: str, texto: str) -> dict:
    for f in buscar(pregunta, CONTADORA, coleccion=coleccion):
        if texto in f["texto"]:
            return f
    raise AssertionError(f"'{texto}' no se recuperó")


def respuesta_tasacion(fragmento_id: str, cita: str = "realización inmediata: USD 845.814",
                       **cambios) -> str:
    datos = {
        "tipo": "consulta_dato",
        "cifras": [{"campo": "valor_tasacion_usd", "valor": 845814, "moneda_o_unidad": "USD",
                    "respaldo": "documentado", "cita": cita}],
        "contradicciones": [], "requiere_validacion": False, "confianza": 0.95,
        "resumen": "El valor de realización de la tasación TAS-2026-0412 es USD 845.814.",
        "fuentes": [fragmento_id], "requiere_humano": False}
    return json.dumps({**datos, **cambios}, ensure_ascii=False)


PREGUNTA_TASACION = "¿Cuál es el valor de realización de la tasación TAS-2026-0412?"


def test_responde_con_fuentes(coleccion):
    f = fragmento_con(coleccion, PREGUNTA_TASACION, "845.814")
    r = rag.responder(consulta(PREGUNTA_TASACION), CONTADORA, "groq",
                      llamar=ModeloSimulado([respuesta_tasacion(f["fragmento_id"])]),
                      coleccion=coleccion)
    assert r["ok"] and r["etapa"] == "OK" and r["requiere_humano"] is False
    assert r["fuentes"][0]["documento"] == "op001_tasacion"
    assert r["fuentes"][0]["fragmento_id"] == f["fragmento_id"]
    assert r["salida"]["cifras"][0]["valor"] == 845814
    assert "fuentes" not in r["salida"]  # la Salida de la PE2 queda igual


def test_sin_evidencia_no_llama_al_modelo(coleccion, monkeypatch):
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.99)
    modelo = ModeloSimulado([])  # si se lo llama, falla
    r = rag.responder(consulta("¿Qué cotización tiene hoy el dólar blue?"), BROKER, "groq",
                      llamar=modelo, coleccion=coleccion)
    assert r["etapa"] == "SIN_EVIDENCIA" and r["requiere_humano"] is True
    assert modelo.llamadas == 0 and r["tokens_entrada"] == 0


def test_citar_un_fragmento_no_recuperado_no_valida(coleccion):
    ajeno = "op001_estrategia_negociacion#001"
    modelo = ModeloSimulado([respuesta_tasacion(ajeno)] * 2)
    r = rag.responder(consulta(PREGUNTA_TASACION), CONTADORA, "groq", llamar=modelo,
                      coleccion=coleccion)
    assert not r["ok"] and r["etapa"] == "VALIDACION_SALIDA"
    assert r["requiere_humano"] is True and modelo.llamadas == 2  # un reintento
    assert r["errores"][0]["campo"] == "fuentes"


def test_cita_que_no_esta_en_el_fragmento_citado_no_valida(coleccion):
    f = fragmento_con(coleccion, PREGUNTA_TASACION, "845.814")
    inventada = respuesta_tasacion(f["fragmento_id"], cita="realización: USD 900.000")
    r = rag.responder(consulta(PREGUNTA_TASACION), CONTADORA, "groq",
                      llamar=ModeloSimulado([inventada] * 2), coleccion=coleccion)
    assert not r["ok"] and r["requiere_humano"] is True


def test_requiere_humano_con_cifras_no_valida_y_el_reintento_corrige(coleccion):
    f = fragmento_con(coleccion, PREGUNTA_TASACION, "845.814")
    mala = respuesta_tasacion(f["fragmento_id"], requiere_humano=True, requiere_validacion=True)
    modelo = ModeloSimulado([mala, respuesta_tasacion(f["fragmento_id"])])
    r = rag.responder(consulta(PREGUNTA_TASACION), CONTADORA, "groq", llamar=modelo,
                      coleccion=coleccion)
    assert r["ok"] and r["intentos"] == 2


def test_respuesta_sin_fuentes_y_sin_requiere_humano_no_valida(coleccion):
    f = fragmento_con(coleccion, PREGUNTA_TASACION, "845.814")
    r = rag.responder(consulta(PREGUNTA_TASACION), CONTADORA, "groq",
                      llamar=ModeloSimulado([respuesta_tasacion(f["fragmento_id"], fuentes=[])] * 2),
                      coleccion=coleccion)
    assert not r["ok"] and r["errores"][0]["campo"] == "fuentes"


def test_entrada_invalida_no_busca_ni_llama(coleccion):
    r = rag.responder({"id_operacion": "OP-1", "tipo_fuente": "mail", "texto": "corto"},
                      CONTADORA, "groq", llamar=ModeloSimulado([]), coleccion=coleccion)
    assert r["etapa"] == "VALIDACION_ENTRADA" and r["tokens_entrada"] == 0


# --- Ids internos fuera del texto para el usuario ---------------------------------------
TITULOS = {"op001_tasacion": "Informe de tasación TAS-2026-0412 (Proyecto A)",
           "op001_presupuesto_infraestructura": "Presupuesto de infraestructura PRES-INF-0923 "
                                                "(Proyecto A)"}


@pytest.mark.parametrize("texto, esperado", [
    # id entre paréntesis, con y sin la palabra "fragmento"
    ("El valor de realización es USD 845.814, según el informe de tasación "
     "(fragmento op001_tasacion#002).",
     "El valor de realización es USD 845.814, según el informe de tasación."),
    ("La tasa es del 14% anual (op001_condiciones_financiacion#003, op001_tasacion#001).",
     "La tasa es del 14% anual."),
    # id suelto, después de "el documento": se cambia por el título
    ("Cotiza ARS 1.269.871.645 según el documento op001_presupuesto_infraestructura#001.",
     "Cotiza ARS 1.269.871.645 según el documento Presupuesto de infraestructura PRES-INF-0923 "
     "(Proyecto A)."),
    # id suelto sin título conocido: se borra y la frase queda bien puntuada
    ("Sale del fragmento op009_desconocido#004, revisalo.", "Sale del documento, revisalo."),
    ("Según op001_tasacion, vale USD 845.814.",
     "Según Informe de tasación TAS-2026-0412 (Proyecto A), vale USD 845.814."),
])
def test_limpiar_ids(texto, esperado):
    assert rag.limpiar_ids(texto, TITULOS) == esperado


@pytest.mark.parametrize("texto", [
    "El plano PL-A-02 dibuja 168 lotes; la tasación TAS-2026-0412 es de USD 845.814.",
    "La línea LP-DES-48 ofrece 36 meses al 14 % anual (tasa fija).",
    "No encontré esta información en los documentos. Lo tiene que revisar una persona.",
])
def test_limpiar_ids_no_toca_un_texto_sin_ids(texto):
    assert rag.limpiar_ids(texto, TITULOS) == texto


def test_responder_limpia_ids_del_resumen_pero_no_de_las_fuentes(coleccion):
    f = buscar(PREGUNTA_TASACION, CONTADORA, k=3, coleccion=coleccion)[0]
    datos = json.loads(respuesta_tasacion(f["fragmento_id"]))
    datos["resumen"] = f"El valor de realización es USD 845.814 (fragmento {f['fragmento_id']})."
    modelo = ModeloSimulado([json.dumps(datos)])
    r = rag.responder(consulta(PREGUNTA_TASACION), CONTADORA, "groq", llamar=modelo,
                      coleccion=coleccion)
    assert r["etapa"] == "OK"
    assert r["salida"]["resumen"] == "El valor de realización es USD 845.814."
    assert r["fuentes"][0]["fragmento_id"] == f["fragmento_id"]  # las citas siguen con su id


def test_el_log_del_rag_va_a_un_archivo_con_rotacion():
    from logging.handlers import RotatingFileHandler
    archivos = [h for h in rag.log.handlers if isinstance(h, RotatingFileHandler)]
    assert len(archivos) == 1
    assert archivos[0].maxBytes == 5 * 1024 * 1024 and archivos[0].backupCount == 3
    assert archivos[0].level == logging.INFO and rag.log.isEnabledFor(logging.INFO)
    assert "logs_rag_" in archivos[0].baseFilename  # en los tests, nunca logs/ del repositorio


def test_info_va_al_archivo_y_no_a_la_consola(tmp_path):
    """En un proceso aparte (como la API o medir_rag): INFO al archivo, la consola en WARNING."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    codigo = ("import rag; rag.log.info('texto original del modelo'); "
              "rag.log.warning('aviso para la consola')")
    entorno = {**os.environ, "CARPETA_LOGS": str(tmp_path), "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True,
                       encoding="utf-8", env=entorno, cwd=Path(rag.__file__).parent, check=True)
    assert "texto original del modelo" not in r.stdout + r.stderr
    assert "aviso para la consola" in r.stderr
    log = (tmp_path / "rag.log").read_text(encoding="utf-8")
    assert "INFO | texto original del modelo" in log and "aviso para la consola" in log
