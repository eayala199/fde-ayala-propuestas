"""API HTTP sobre el motor: una capa encima de rag.responder(), sin cambiar su lógica.

    uv run uvicorn src.api:app --reload

    GET  /salud        sin clave           {"ok": true, "proveedor": ..., "modelo": ...}
    POST /preguntar    X-API-Key           {pregunta, rol, id_operacion?} -> respuesta con citas
    POST /documentos   X-API-Key, broker   PDF (multipart) -> guardado, indexado, n.º de fragmentos

Seguridad: todas las rutas salvo /salud exigen X-API-Key igual a API_KEY (.env). Sin API_KEY
configurada, la API rechaza todo. El rol lo manda el backend de la web, nunca el navegador: esta
API no se expone al público, la consume el servidor de Next.js con la clave.

Todo lo configurable va por .env: PROVEEDOR, API_KEY, CARPETA_DOCUMENTOS, CARPETA_CHROMA y
ORIGENES_CORS (ver .env.example).
"""

import sys
from pathlib import Path

# El motor importa sus módulos sin paquete (from configuracion import ...): con uvicorn
# src.api:app, src/ tiene que estar en el path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import os  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel, ValidationError, field_validator  # noqa: E402
from pypdf.errors import PdfReadError  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from ingesta import abrir_coleccion  # noqa: E402
from proveedores import PROVEEDORES, datos_proveedor, proveedor_activo  # noqa: E402
from rag import TEXTO_SIN_EVIDENCIA, ocultar_resumen_sin_fuentes, responder  # noqa: E402
from reindexar_subidos import (  # noqa: E402
    MetadatosPDF,
    carpeta_chroma,
    carpeta_documentos,
    coleccion_para_escribir,
    guardar_metadatos,
    id_documento,
    indexar_pdf,
    ruta_metadatos,
)
from usuarios import BROKER, CONTADORA, Rol, Usuario, filtro_permisos  # noqa: E402

MAX_PDF_MB = 20
TIPO_FUENTE = "mail"  # la Entrada del motor exige un canal; las preguntas de la web van como mail
USUARIOS = {Rol.broker: BROKER, Rol.contadora: CONTADORA}

# Etapa del motor -> código HTTP. Las que no están (OK, SIN_EVIDENCIA, VALIDACION_SALIDA) son 200:
# el motor respondió, aunque sea "esto lo tiene que revisar una persona" (requiere_humano).
HTTP_POR_ETAPA = {
    "VALIDACION_ENTRADA": 422,
    "CONFIGURACION": 503,
    "API_LIMITE": 429,
    "API_CONEXION": 504,
    "API_ERROR": 502,
}

app = FastAPI(title="Asistente de propuestas · API", version="0.4.0")

ORIGENES_CORS = [o.strip() for o in os.getenv("ORIGENES_CORS", "").split(",") if o.strip()]
if ORIGENES_CORS:
    app.add_middleware(CORSMiddleware, allow_origins=ORIGENES_CORS, allow_methods=["GET", "POST"],
                       allow_headers=["X-API-Key", "Content-Type"])


# --- Errores: siempre JSON con la misma forma ---------------------------------------
class ErrorAPI(Exception):
    def __init__(self, estado: int, etapa: str, campo: str, problema: str):
        self.estado, self.etapa = estado, etapa
        self.errores = [{"campo": campo, "problema": problema}]


def error_json(estado: int, etapa: str, errores: list[dict], **extra) -> JSONResponse:
    return JSONResponse(status_code=estado,
                        content={"ok": False, "etapa": etapa, "errores": errores, **extra})


@app.exception_handler(ErrorAPI)
async def _error_api(request: Request, error: ErrorAPI):
    return error_json(error.estado, error.etapa, error.errores)


def traducir_error(e: dict) -> dict:
    """Un error de Pydantic -> {campo, problema} en español, para mostrarlo en la web."""
    campo = ".".join(str(p) for p in e["loc"] if p not in ("body", "form")) or "(cuerpo)"
    ctx = e.get("ctx") or {}
    tipo = e["type"]
    if tipo == "value_error":
        problema = e["msg"].removeprefix("Value error, ")
    elif tipo == "missing":
        problema = "falta este campo"
    elif tipo == "string_too_short":
        problema = f"tiene que tener al menos {ctx.get('min_length')} caracteres"
    elif tipo == "string_too_long":
        problema = f"no puede tener más de {ctx.get('max_length')} caracteres"
    elif tipo == "string_pattern_mismatch":
        problema = "no tiene el formato esperado"
    elif tipo in ("enum", "literal_error"):
        problema = f"tiene que ser uno de estos: {str(ctx.get('expected', '')).replace(' or ', ', ')}"
    elif tipo == "too_short":
        problema = f"tiene que tener al menos {ctx.get('min_length')} elemento(s)"
    elif tipo in ("string_type", "str_type"):
        problema = "tiene que ser texto"
    elif tipo == "json_invalid":
        problema = "el cuerpo no es un JSON válido"
    else:
        problema = e["msg"]
    return {"campo": campo, "problema": problema}


@app.exception_handler(RequestValidationError)
async def _error_validacion(request: Request, error: RequestValidationError):
    return error_json(422, "VALIDACION_ENTRADA", [traducir_error(e) for e in error.errors()])


@app.exception_handler(StarletteHTTPException)
async def _error_http(request: Request, error: StarletteHTTPException):
    """404, 405, JSON ilegible (400)...: la misma forma que el resto de los errores."""
    problemas = {400: "el cuerpo del pedido no se pudo leer (¿JSON inválido o sin UTF-8?)",
                 404: "esa ruta no existe", 405: "esa ruta no acepta este método"}
    return error_json(error.status_code, "PEDIDO_INVALIDO",
                      [{"campo": "(pedido)", "problema": problemas.get(error.status_code,
                                                                       str(error.detail))}])


# --- Seguridad: la clave se revisa ANTES de leer el cuerpo ------------------------------
RUTAS_PUBLICAS = {"/salud"}


def revisar_clave(x_api_key: str | None) -> JSONResponse | None:
    """None si la clave es correcta; si no, la respuesta de error."""
    esperada = os.getenv("API_KEY")
    if not esperada:  # falla cerrada: sin clave configurada, nadie entra
        return error_json(503, "CONFIGURACION", [{"campo": "API_KEY", "problema":
                                                  "la API no tiene API_KEY configurada en .env"}])
    if not x_api_key or not secrets.compare_digest(x_api_key.encode(), esperada.encode()):
        return error_json(401, "AUTENTICACION", [{"campo": "X-API-Key", "problema":
                                                  "falta el header X-API-Key o es incorrecto"}])
    return None


@app.middleware("http")
async def exigir_clave(request: Request, call_next):
    # Un middleware y no una dependencia: así corre antes de que FastAPI lea el cuerpo, y un
    # pedido sin clave recibe 401 aunque el cuerpo sea inválido. Cubre también /docs y
    # /openapi.json. OPTIONS queda libre para el preflight de CORS.
    if request.url.path not in RUTAS_PUBLICAS and request.method != "OPTIONS":
        error = revisar_clave(request.headers.get("X-API-Key"))
        if error:
            return error
    return await call_next(request)


# --- Dependencias (los tests las reemplazan con dependency_overrides) -------------------


_colecciones: dict[str, object] = {}  # una por carpeta: abrirla carga el modelo de embeddings


def _coleccion(crear: bool):
    ruta = str(carpeta_chroma())
    if ruta not in _colecciones:
        try:
            _colecciones[ruta] = (coleccion_para_escribir(ruta) if crear
                                  else abrir_coleccion(ruta_chroma=ruta))
        except Exception:  # la colección todavía no existe: nadie ingirió
            return None
    return _colecciones[ruta]


def olvidar_colecciones() -> None:
    """Si alguien re-ingirió con la API andando, la colección vieja ya no existe."""
    _colecciones.clear()


def obtener_coleccion():
    return _coleccion(crear=False)


def obtener_coleccion_escritura():
    return _coleccion(crear=True)


def obtener_llamar():
    """None = el proveedor real de .env/config.toml. Los tests devuelven un modelo simulado."""
    return None


# --- GET /salud ----------------------------------------------------------------------
@app.get("/salud")
def salud():
    proveedor = proveedor_activo()
    modelo = datos_proveedor(proveedor)["modelo"] if proveedor in PROVEEDORES else None
    return {"ok": True, "proveedor": proveedor, "modelo": modelo}


# --- POST /preguntar -----------------------------------------------------------------
class Pregunta(BaseModel):
    pregunta: str
    rol: Rol
    id_operacion: str = "OP-001"

    # Mismas reglas que la Entrada del motor, pero con mensajes pensados para la web.
    @field_validator("pregunta")
    @classmethod
    def validar_pregunta(cls, valor: str) -> str:
        texto = valor.strip()
        if len(texto) < 20:
            raise ValueError(f"La pregunta es muy corta: escribí al menos 20 caracteres "
                             f"(tiene {len(texto)}).")
        if len(texto) > 3000:
            raise ValueError(f"La pregunta es muy larga: el máximo es 3000 caracteres "
                             f"(tiene {len(texto)}).")
        if not any(c.isalpha() for c in texto):
            raise ValueError("La pregunta tiene que incluir palabras, no solo números o símbolos.")
        return texto

    @field_validator("id_operacion")
    @classmethod
    def validar_operacion(cls, valor: str) -> str:
        if not re.fullmatch(r"OP-\d{3}", valor):
            raise ValueError("La operación tiene que tener el formato OP-001.")
        return valor


def quitar_encabezado(texto: str) -> str:
    """Los fragmentos se guardan con 'título · sección' en la primera línea."""
    return texto.partition("\n")[2] or texto


def armar_citas(fuentes: list[dict], usuario: Usuario, coleccion) -> list[dict]:
    """Documento, sección y texto de cada fuente citada.

    Los ids son los que responder() ya recuperó para este usuario; igual se leen con su filtro
    de permisos, así que una cita nunca puede traer texto que el usuario no puede ver.
    """
    if not fuentes:
        return []
    datos = coleccion.get(ids=[f["fragmento_id"] for f in fuentes], where=filtro_permisos(usuario))
    textos = dict(zip(datos["ids"], datos["documents"]))
    return [{"documento": f["documento"], "titulo": f["titulo"], "seccion": f["seccion"],
             "fragmento_id": f["fragmento_id"], "fragmento": quitar_encabezado(textos[f["fragmento_id"]])}
            for f in fuentes if f["fragmento_id"] in textos]


TEXTO_SIN_RESPUESTA = {
    "SIN_EVIDENCIA": TEXTO_SIN_EVIDENCIA,
    "VALIDACION_SALIDA": "No pude armar una respuesta verificable con los documentos. "
                         "Lo tiene que revisar una persona.",
}


@app.post("/preguntar")
def preguntar(cuerpo: Pregunta, coleccion=Depends(obtener_coleccion),
              llamar=Depends(obtener_llamar)):
    if coleccion is None:
        raise ErrorAPI(503, "CONFIGURACION", "CARPETA_CHROMA",
                       "no hay documentos indexados: corré la ingesta o subí un PDF")
    usuario = USUARIOS[cuerpo.rol]
    entrada = {"id_operacion": cuerpo.id_operacion, "tipo_fuente": TIPO_FUENTE,
               "texto": cuerpo.pregunta}
    try:
        r = responder(entrada, usuario, llamar=llamar, coleccion=coleccion)
    except Exception:
        # Lo más probable: re-ingirieron con la API andando. Un reintento con la colección nueva.
        olvidar_colecciones()
        coleccion = obtener_coleccion()
        if coleccion is None:
            raise ErrorAPI(503, "CONFIGURACION", "CARPETA_CHROMA",
                           "no hay documentos indexados: corré la ingesta o subí un PDF")
        r = responder(entrada, usuario, llamar=llamar, coleccion=coleccion)

    medicion = {"tokens": r["tokens_entrada"] + r["tokens_salida"],
                "tokens_entrada": r["tokens_entrada"], "tokens_salida": r["tokens_salida"],
                "costo_usd": r["costo_usd"], "latencia_ms": r["latencia_ms"],
                "proveedor": r["proveedor"], "modelo": r["modelo"]}

    estado = HTTP_POR_ETAPA.get(r["etapa"])
    if estado:
        errores = [{**e, "campo": "pregunta" if e["campo"] == "texto" else e["campo"]}
                   for e in r.get("errores", [])]
        return error_json(estado, r["etapa"], errores, **medicion)

    salida = r.get("salida")
    citas = armar_citas(r.get("fuentes", []), usuario, coleccion)
    requiere_humano = r.get("requiere_humano", True)
    if salida:
        # Las citas se releen con el filtro de permisos: si no queda ninguna, tampoco se muestra
        # el texto del modelo (responder() ya lo hace cuando el modelo no citó nada).
        texto = ocultar_resumen_sin_fuentes(salida["resumen"], bool(citas), requiere_humano)
    else:
        texto = TEXTO_SIN_RESPUESTA.get(r["etapa"], "")
    respuesta = {
        "ok": r["ok"],
        "etapa": r["etapa"],
        "texto": texto,
        "citas": citas,
        "cifras": salida["cifras"] if salida else [],
        "requiere_humano": requiere_humano,
        **medicion,
    }
    if r.get("motivo"):
        respuesta["motivo"] = r["motivo"]
    return respuesta


# --- POST /documentos ----------------------------------------------------------------
@app.post("/documentos", status_code=201)
async def subir_documento(
    rol: str | None = Form(None),
    titulo: str | None = Form(None),
    operacion: str | None = Form(None),
    categoria: str | None = Form(None),
    roles: str | None = Form(None, description="broker,contadora (por defecto: broker)"),
    archivo: UploadFile | None = File(None),
    coleccion=Depends(obtener_coleccion_escritura),
):
    # Todos los campos son opcionales para FastAPI: así el permiso (403) se revisa primero y un
    # formulario incompleto de la contadora no se confunde con un error de validación.
    try:
        rol_usuario = Rol(rol)
    except ValueError:
        raise ErrorAPI(422, "VALIDACION_ENTRADA", "rol", "tiene que ser broker o contadora")
    if rol_usuario != Rol.broker:
        raise ErrorAPI(403, "PERMISO", "rol", "solo el broker puede subir documentos")

    datos = {"titulo": titulo, "operacion": operacion, "categoria": categoria}
    if roles is not None:
        datos["roles"] = roles
    try:
        meta = MetadatosPDF(**datos)
    except ValidationError as error:
        return error_json(422, "VALIDACION_ENTRADA", [traducir_error(e) for e in error.errors()])

    if archivo is None:
        raise ErrorAPI(422, "VALIDACION_ENTRADA", "archivo", "falta el PDF")
    contenido = await archivo.read(MAX_PDF_MB * 1024 * 1024 + 1)
    if len(contenido) > MAX_PDF_MB * 1024 * 1024:
        raise ErrorAPI(413, "VALIDACION_ENTRADA", "archivo", f"el PDF supera los {MAX_PDF_MB} MB")
    if not contenido.startswith(b"%PDF-"):
        raise ErrorAPI(415, "VALIDACION_ENTRADA", "archivo", "el archivo no es un PDF")
    if coleccion is None:
        raise ErrorAPI(503, "CONFIGURACION", "CARPETA_CHROMA", "no se pudo abrir ChromaDB")

    carpeta = carpeta_documentos()
    carpeta.mkdir(parents=True, exist_ok=True)
    documento = id_documento(archivo.filename or "documento.pdf")
    ruta_pdf = carpeta / f"{documento}.pdf"  # nombre propio: nunca el que manda el cliente
    ruta_pdf.write_bytes(contenido)
    guardar_metadatos(ruta_pdf, meta)

    try:
        fragmentos = indexar_pdf(coleccion, ruta_pdf, meta)
        problema = None if fragmentos else "el PDF no tiene texto extraíble (¿es un escaneo?)"
    except (PdfReadError, ValueError) as error:
        problema = f"no se pudo leer el PDF: {error}"
    if problema:
        coleccion.delete(where={"documento": documento})
        ruta_pdf.unlink(missing_ok=True)
        ruta_metadatos(ruta_pdf).unlink(missing_ok=True)
        raise ErrorAPI(422, "VALIDACION_ENTRADA", "archivo", problema)

    return {"ok": True, "documento": documento, "fragmentos": fragmentos,
            "operacion": meta.operacion, "roles": [r.value for r in meta.roles]}
