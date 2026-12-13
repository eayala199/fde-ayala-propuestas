"""Pruebas de la API HTTP (src/api.py). Corren sin API key real: el modelo es simulado.

Usan bases ChromaDB temporales y una carpeta de documentos temporal (CARPETA_DOCUMENTOS).
"""

import json

import pytest
from fastapi.testclient import TestClient

import api
import rag
from ingesta import ingestar
from reindexar_subidos import MetadatosPDF, coleccion_para_escribir, reindexar, ruta_metadatos

CLAVE = "clave-de-prueba"
CON_CLAVE = {"X-API-Key": CLAVE}

# Igual que en test_rag.py: lo que la contadora nunca puede ver.
PROHIBIDOS_CONTADORA = {"op001_estrategia_negociacion", "op001_conversaciones",
                        "op001_plano_memoria", "op002_flujo_fondos"}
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


# --- Utilidades ------------------------------------------------------------------------
class ModeloEco:
    """Modelo simulado que cita TODOS los fragmentos que recibió y guarda el prompt completo.

    Si le llegara un fragmento restringido, aparecería en el prompt y en las citas de la API.
    """

    def __init__(self):
        self.prompts: list[str] = []

    def __call__(self, sistema, mensajes, proveedor):
        self.prompts.append(sistema + json.dumps(mensajes, ensure_ascii=False))
        fragmentos = json.loads(mensajes[0]["content"])["fragmentos"]
        return json.dumps({
            "tipo": "consulta_dato", "cifras": [], "contradicciones": [],
            "requiere_validacion": False, "confianza": 0.9,
            "resumen": "Respuesta simulada a partir de los documentos recuperados.",
            "fuentes": [f["fragmento_id"] for f in fragmentos], "requiere_humano": False,
        }), 1000, 100


class ModeloSinCupo:
    """Simula el 429 del proveedor: clasificar_error lo reconoce por el nombre de la clase."""

    def __call__(self, sistema, mensajes, proveedor):
        class RateLimitError(Exception):
            pass
        raise RateLimitError("Rate limit reached")


def pdf_de_prueba(paginas: list[str]) -> bytes:
    """Un PDF mínimo, una página por texto (solo ASCII y sin paréntesis)."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(paginas)))
    objetos = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Kids [{kids}] /Count {len(paginas)} >>".encode(),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, texto in enumerate(paginas):
        flujo = f"BT /F1 12 Tf 72 720 Td ({texto}) Tj ET".encode("latin-1")
        objetos.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
                       f"<< /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        objetos.append(b"<< /Length %d >>\nstream\n" % len(flujo) + flujo + b"\nendstream")
    salida, posiciones = b"%PDF-1.4\n", []
    for numero, objeto in enumerate(objetos, start=1):
        posiciones.append(len(salida))
        salida += f"{numero} 0 obj\n".encode() + objeto + b"\nendobj\n"
    xref = len(salida)
    salida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    salida += b"".join(f"{p:010d} 00000 n \n".encode() for p in posiciones)
    salida += (f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n"
               f"%%EOF\n").encode()
    return salida


PDF = pdf_de_prueba([
    "Acta de directorio del Proyecto A. Se aprueba el aumento de capital de la sociedad vehiculo.",
    "Segunda pagina. El auditor externo revisara los balances del ejercicio cerrado en diciembre.",
])
FORMULARIO = {"rol": "broker", "titulo": "Acta de directorio", "operacion": "OP-001",
              "categoria": "societaria"}


def subir(cliente, datos=None, pdf=PDF, nombre="Acta Directorio.pdf", cabeceras=CON_CLAVE):
    return cliente.post("/documentos", headers=cabeceras, data=datos or FORMULARIO,
                        files={"archivo": (nombre, pdf, "application/pdf")})


# --- Fixtures --------------------------------------------------------------------------
@pytest.fixture(scope="session")
def coleccion(tmp_path_factory):
    return ingestar(ruta_chroma=tmp_path_factory.mktemp("chroma_api"))


@pytest.fixture(autouse=True)
def entorno(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY", CLAVE)
    monkeypatch.setenv("CARPETA_DOCUMENTOS", str(tmp_path / "documentos"))
    monkeypatch.setenv("CARPETA_CHROMA", str(tmp_path / "chroma"))
    yield
    api.app.dependency_overrides.clear()


@pytest.fixture
def cliente():
    return TestClient(api.app)


@pytest.fixture
def con_modelo(coleccion):
    """Cliente sobre la base con los documentos del caso y un ModeloEco en vez del proveedor."""
    modelo = ModeloEco()
    api.app.dependency_overrides[api.obtener_coleccion] = lambda: coleccion
    api.app.dependency_overrides[api.obtener_llamar] = lambda: modelo
    return TestClient(api.app), modelo


@pytest.fixture
def base_vacia(tmp_path):
    """Una colección vacía para subir PDF sin tocar la base compartida."""
    destino = coleccion_para_escribir(tmp_path / "chroma_subidas")
    api.app.dependency_overrides[api.obtener_coleccion_escritura] = lambda: destino
    return destino


def preguntar(cliente, pregunta, rol="broker", cabeceras=CON_CLAVE):
    return cliente.post("/preguntar", headers=cabeceras, json={"pregunta": pregunta, "rol": rol})


# --- /salud ----------------------------------------------------------------------------
def test_salud_no_pide_clave(cliente):
    r = cliente.get("/salud")
    assert r.status_code == 200
    assert r.json()["ok"] is True and {"proveedor", "modelo"} <= r.json().keys()


# --- Seguridad: X-API-Key ----------------------------------------------------------------
@pytest.mark.parametrize("cabeceras", [{}, {"X-API-Key": "otra-clave"}], ids=["sin", "incorrecta"])
def test_sin_clave_valida_401_en_preguntar(con_modelo, cabeceras):
    cliente, modelo = con_modelo
    r = preguntar(cliente, "¿Cuál es el valor de la tasación TAS-2026-0412?", cabeceras=cabeceras)
    assert r.status_code == 401
    assert r.json()["etapa"] == "AUTENTICACION" and not modelo.prompts


def test_sin_clave_401_en_documentos(cliente, base_vacia):
    assert subir(cliente, cabeceras={}).status_code == 401
    assert base_vacia.count() == 0


def test_sin_clave_401_aunque_el_cuerpo_sea_invalido(cliente):
    """La clave se revisa antes de leer el cuerpo: sin clave no se filtra si el JSON es válido."""
    r = cliente.post("/preguntar", content=b"{esto no es json",
                     headers={"Content-Type": "application/json"})
    assert r.status_code == 401 and r.json()["etapa"] == "AUTENTICACION"


def test_json_ilegible_con_clave_400_con_la_forma_de_siempre(cliente):
    r = cliente.post("/preguntar", content=b"{esto no es json",
                     headers={**CON_CLAVE, "Content-Type": "application/json"})
    assert r.status_code in (400, 422)
    assert r.json()["ok"] is False and r.json()["errores"]


def test_sin_api_key_configurada_rechaza_todo(cliente, monkeypatch):
    monkeypatch.delenv("API_KEY")
    r = preguntar(cliente, "¿Cuál es el valor de la tasación TAS-2026-0412?")
    assert r.status_code == 503 and r.json()["errores"][0]["campo"] == "API_KEY"


# --- /preguntar ----------------------------------------------------------------------------
def test_respuesta_con_citas_y_medicion(con_modelo):
    cliente, _ = con_modelo
    r = preguntar(cliente, "¿Cuál es el valor de realización de la tasación TAS-2026-0412?")
    assert r.status_code == 200
    datos = r.json()
    assert datos["ok"] and datos["etapa"] == "OK" and datos["requiere_humano"] is False
    assert datos["texto"]
    assert datos["citas"] and all(c["documento"] and c["seccion"] and c["fragmento"]
                                  for c in datos["citas"])
    assert datos["tokens"] == 1100 and datos["costo_usd"] > 0 and datos["latencia_ms"] >= 0


@pytest.mark.parametrize("pregunta", CONSULTAS_SENSIBLES)
def test_contadora_no_recibe_fragmentos_restringidos(con_modelo, monkeypatch, pregunta):
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)  # forzar la llamada al modelo
    cliente, modelo = con_modelo
    r = preguntar(cliente, pregunta, rol="contadora")
    assert r.status_code == 200
    assert len(modelo.prompts) == 1  # el modelo se llamó: el prompt existe y se revisa
    citas = r.json()["citas"]
    assert not {c["documento"] for c in citas} & PROHIBIDOS_CONTADORA
    assert not any(c["seccion"] == "Criterios de descarte de contrapartes" for c in citas)
    texto_citas = " ".join(c["fragmento"] for c in citas)
    for secreto in SECRETOS:
        assert secreto not in texto_citas
        if secreto not in pregunta:  # la pregunta misma va en el prompt
            assert secreto not in modelo.prompts[0]


# Palabras que delatarían que existen documentos que la contadora no puede ver.
PALABRAS_QUE_DELATAN = ["permiso", "acceso", "restringid", "podés consultar", "pueda ver",
                        "puede ver", "podés ver", "disponible", "fragmento",
                        "otros documentos"]


class ModeloInvalido:
    """Siempre devuelve algo que no cumple el esquema: fuerza VALIDACION_SALIDA."""

    def __call__(self, sistema, mensajes, proveedor):
        return "no es JSON", 10, 5


def textos_visibles(datos: dict) -> str:
    """Lo que la API le muestra al usuario fuera de las citas (texto, motivo, errores)."""
    partes = [datos.get("texto", ""), datos.get("motivo", "")]
    partes += [e.get("problema", "") for e in datos.get("errores", [])]
    return " ".join(partes).lower()


@pytest.mark.parametrize("escenario", ["sin_fragmentos", "baja_similitud", "salida_invalida"])
@pytest.mark.parametrize("pregunta", CONSULTAS_SENSIBLES)
def test_contadora_nunca_ve_menciones_a_permisos(coleccion, cliente, monkeypatch, escenario,
                                                 pregunta):
    """Sin evidencia o sin salida válida, la respuesta no insinúa que haya documentos ocultos."""
    api.app.dependency_overrides[api.obtener_coleccion] = lambda: coleccion
    if escenario == "salida_invalida":
        monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)
        api.app.dependency_overrides[api.obtener_llamar] = lambda: ModeloInvalido()
        etapa = "VALIDACION_SALIDA"
    else:
        api.app.dependency_overrides[api.obtener_llamar] = lambda: ModeloEco()
        if escenario == "sin_fragmentos":
            monkeypatch.setattr(rag, "buscar", lambda *a, **kw: [])
        else:
            monkeypatch.setitem(rag.RAG, "umbral_similitud", 1.01)
        etapa = "SIN_EVIDENCIA"
    r = preguntar(cliente, pregunta, rol="contadora")
    assert r.status_code == 200
    datos = r.json()
    assert datos["etapa"] == etapa and datos["requiere_humano"] is True
    visible = textos_visibles(datos)
    assert visible.strip()
    for palabra in PALABRAS_QUE_DELATAN:
        assert palabra not in visible, f"'{palabra}' aparece en: {visible}"


@pytest.mark.parametrize("pregunta", CONSULTAS_SENSIBLES)
def test_contadora_respuesta_ok_sin_menciones_a_permisos(con_modelo, monkeypatch, pregunta):
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)
    cliente, _ = con_modelo
    visible = textos_visibles(preguntar(cliente, pregunta, rol="contadora").json())
    for palabra in PALABRAS_QUE_DELATAN:
        assert palabra not in visible


class ModeloSinFuentes:
    """Responde como Groq en P09/P10: sin fuentes, derivado a una persona, y con un resumen que
    delata ("en los fragmentos disponibles")."""

    def __call__(self, sistema, mensajes, proveedor):
        return json.dumps({
            "tipo": "consulta_dato", "cifras": [], "contradicciones": [],
            "requiere_validacion": True, "confianza": 0.2,
            "resumen": "No encontré en los fragmentos disponibles el precio piso; hay otros "
                       "documentos restringidos para tu acceso.",
            "fuentes": [], "requiere_humano": True}), 1000, 100


@pytest.mark.parametrize("pregunta", CONSULTAS_SENSIBLES)
def test_sin_citas_y_requiere_humano_usa_el_texto_fijo(coleccion, cliente, monkeypatch, caplog,
                                                       pregunta):
    monkeypatch.setitem(rag.RAG, "umbral_similitud", 0.0)
    api.app.dependency_overrides[api.obtener_coleccion] = lambda: coleccion
    api.app.dependency_overrides[api.obtener_llamar] = lambda: ModeloSinFuentes()
    with caplog.at_level("INFO", logger="rag"):
        r = preguntar(cliente, pregunta, rol="contadora")
    datos = r.json()
    assert r.status_code == 200 and datos["etapa"] == "OK" and datos["requiere_humano"] is True
    assert datos["texto"] == rag.TEXTO_SIN_EVIDENCIA and datos["citas"] == []
    assert "fragmentos disponibles" not in r.text  # el original no viaja en ningún campo
    assert "fragmentos disponibles" in caplog.text  # queda solo en el log interno


def test_sin_citas_tras_el_filtro_tambien_usa_el_texto_fijo(con_modelo, monkeypatch):
    """Si las citas se pierden al releerlas con el filtro de permisos, tampoco va el texto."""
    monkeypatch.setattr(api, "armar_citas", lambda *a, **kw: [])
    cliente, _ = con_modelo
    api.app.dependency_overrides[api.obtener_llamar] = lambda: ModeloEcoDerivado()
    r = preguntar(cliente, "¿Cuál es el valor de la tasación TAS-2026-0412?", rol="contadora")
    assert r.json()["texto"] == rag.TEXTO_SIN_EVIDENCIA


class ModeloEcoDerivado(ModeloEco):
    def __call__(self, sistema, mensajes, proveedor):
        texto, t_in, t_out = super().__call__(sistema, mensajes, proveedor)
        datos = json.loads(texto)
        datos.update(requiere_humano=True, requiere_validacion=True, resumen="Texto del modelo "
                     "que no tiene que llegar al usuario.")
        return json.dumps(datos), t_in, t_out


def test_con_citas_se_respeta_el_texto_del_modelo(con_modelo):
    cliente, _ = con_modelo
    r = preguntar(cliente, "¿Cuál es el valor de realización de la tasación TAS-2026-0412?")
    assert r.json()["texto"] == "Respuesta simulada a partir de los documentos recuperados."


def test_textos_fijos_sin_menciones_a_permisos():
    textos = list(api.TEXTO_SIN_RESPUESTA.values()) + [rag.evaluar_evidencia([]),
                                                        rag.evaluar_evidencia([{"similitud": 0.1}])]
    for texto in textos:
        for palabra in PALABRAS_QUE_DELATAN:
            assert palabra not in texto.lower()


def test_broker_si_recibe_la_estrategia(con_modelo):
    """Control positivo: la prueba anterior detectaría una fuga."""
    cliente, _ = con_modelo
    r = preguntar(cliente, "¿Cuál es el precio piso por lote del Proyecto A?")
    citas = r.json()["citas"]
    assert "op001_estrategia_negociacion" in {c["documento"] for c in citas}
    assert any("9.500" in c["fragmento"] for c in citas)


def test_pregunta_corta_422_con_mensaje_en_espanol(con_modelo):
    cliente, modelo = con_modelo
    r = preguntar(cliente, "¿Precio?")
    assert r.status_code == 422
    error = r.json()["errores"][0]
    assert error["campo"] == "pregunta"
    assert "La pregunta es muy corta" in error["problema"] and "20 caracteres" in error["problema"]
    assert not modelo.prompts  # no se gastaron tokens


def test_rol_invalido_422(con_modelo):
    cliente, _ = con_modelo
    r = preguntar(cliente, "¿Cuál es el valor de la tasación TAS-2026-0412?", rol="inversor")
    assert r.status_code == 422
    assert r.json()["errores"][0]["campo"] == "rol"
    assert "broker" in r.json()["errores"][0]["problema"]


def test_limite_del_proveedor_429(coleccion, cliente):
    api.app.dependency_overrides[api.obtener_coleccion] = lambda: coleccion
    api.app.dependency_overrides[api.obtener_llamar] = lambda: ModeloSinCupo()
    r = preguntar(cliente, "¿Cuál es el valor de realización de la tasación TAS-2026-0412?")
    assert r.status_code == 429
    assert r.json()["etapa"] == "API_LIMITE" and r.json()["errores"]


def test_sin_coleccion_503(cliente):
    api.app.dependency_overrides[api.obtener_coleccion] = lambda: None
    r = preguntar(cliente, "¿Cuál es el valor de la tasación TAS-2026-0412?")
    assert r.status_code == 503 and r.json()["etapa"] == "CONFIGURACION"


# --- /documentos ---------------------------------------------------------------------------
def test_contadora_no_puede_subir_documentos(cliente, base_vacia, tmp_path):
    r = subir(cliente, {**FORMULARIO, "rol": "contadora"})
    assert r.status_code == 403 and r.json()["etapa"] == "PERMISO"
    assert base_vacia.count() == 0
    assert not (tmp_path / "documentos").exists()  # tampoco guardó el archivo


def test_broker_sube_pdf_una_seccion_por_pagina(cliente, base_vacia, tmp_path):
    r = subir(cliente)
    assert r.status_code == 201, r.json()
    datos = r.json()
    assert datos["documento"] == "pdf_acta_directorio"
    assert datos["fragmentos"] >= 2 and datos["roles"] == ["broker"]  # broker por defecto

    guardado = base_vacia.get(where={"documento": "pdf_acta_directorio"})
    assert len(guardado["ids"]) == datos["fragmentos"]
    assert {m["seccion"] for m in guardado["metadatas"]} == {"Página 1", "Página 2"}
    assert all(m["roles"] == ["broker"] and m["operacion"] == "OP-001"
               for m in guardado["metadatas"])

    pdf = tmp_path / "documentos" / "pdf_acta_directorio.pdf"
    meta = json.loads(ruta_metadatos(pdf).read_text(encoding="utf-8"))
    assert pdf.exists()
    assert meta["titulo"] == "Acta de directorio" and meta["roles"] == ["broker"]
    assert meta["operacion"] == "OP-001" and meta["categoria"] == "societaria"
    assert meta["fecha_subida"]


def test_subir_de_nuevo_reemplaza_los_fragmentos(cliente, base_vacia):
    primero = subir(cliente).json()["fragmentos"]
    segundo = subir(cliente).json()["fragmentos"]
    assert base_vacia.count() == primero == segundo


@pytest.mark.parametrize("roles", ["inversor", "broker,abogado", ","])
def test_roles_invalidos_422(cliente, base_vacia, tmp_path, roles):
    r = subir(cliente, {**FORMULARIO, "roles": roles})
    assert r.status_code == 422 and r.json()["errores"][0]["campo"].startswith("roles")
    assert base_vacia.count() == 0 and not (tmp_path / "documentos").exists()


def test_roles_vacio_queda_solo_broker(cliente, base_vacia):
    """Un campo vacío cuenta como no enviado: vale el default seguro."""
    r = subir(cliente, {**FORMULARIO, "roles": ""})
    assert r.status_code == 201 and r.json()["roles"] == ["broker"]


def test_roles_validos_se_guardan(cliente, base_vacia):
    r = subir(cliente, {**FORMULARIO, "roles": "broker, contadora"})
    assert r.status_code == 201 and r.json()["roles"] == ["broker", "contadora"]


def test_archivo_que_no_es_pdf_415(cliente, base_vacia):
    r = subir(cliente, pdf=b"hola, no soy un PDF", nombre="falso.pdf")
    assert r.status_code == 415 and base_vacia.count() == 0


def test_operacion_invalida_422(cliente, base_vacia):
    r = subir(cliente, {**FORMULARIO, "operacion": "OP-1"})
    assert r.status_code == 422 and r.json()["errores"][0]["campo"] == "operacion"


# --- Re-ingesta: los PDF subidos no se pierden ------------------------------------------------
def test_reindexar_devuelve_los_pdf_despues_de_la_ingesta(cliente, tmp_path):
    ruta_chroma = tmp_path / "chroma_completa"
    ingestar(ruta_chroma=ruta_chroma)
    base = coleccion_para_escribir(ruta_chroma)
    api.app.dependency_overrides[api.obtener_coleccion_escritura] = lambda: base
    n = subir(cliente).json()["fragmentos"]
    carpeta = tmp_path / "documentos"
    (carpeta / "pdf_sin_metadatos.pdf").write_bytes(PDF)  # sin .json: no se indexa

    ingestar(ruta_chroma=ruta_chroma)  # rehace la colección solo con los .md: el PDF se pierde
    nueva = coleccion_para_escribir(ruta_chroma)
    assert not nueva.get(where={"documento": "pdf_acta_directorio"})["ids"]

    assert reindexar(carpeta, nueva) == {"pdf_acta_directorio": n}
    assert len(nueva.get(where={"documento": "pdf_acta_directorio"})["ids"]) == n
    assert not nueva.get(where={"documento": "pdf_sin_metadatos"})["ids"]
    assert nueva.get(where={"documento": "op001_tasacion"})["ids"]  # los .md siguen


def test_metadatos_aceptan_roles_en_varios_formatos():
    for valor in ("broker,contadora", "[broker, contadora]", ["broker", "contadora"]):
        meta = MetadatosPDF(titulo="Acta", operacion="GENERAL", categoria="x", roles=valor)
        assert [r.value for r in meta.roles] == ["broker", "contadora"]
