"""Responder con fuentes (Pre-Entrega 3).

    responder(entrada, usuario) -> la Salida de la PE2 + fuentes + requiere_humano

Flujo:
1. Valida la Entrada de la PE2 (sin gastar tokens si es inválida).
2. Busca de forma híbrida SOLO entre los fragmentos que el usuario puede ver.
3. Si no hay evidencia (ningún fragmento permitido, o el mejor tiene una similitud menor al
   umbral), devuelve requiere_humano = true SIN llamar al modelo.
4. Si hay evidencia, el modelo responde solo con esos fragmentos, y Python valida que cada fuente
   citada haya sido recuperada y que cada cifra esté literal en un fragmento citado. Un reintento
   si no valida; si vuelve a fallar, requiere_humano = true.

    uv run python src/rag.py         tres consultas de ejemplo (necesita la clave de .env)
"""

import argparse
import json
import logging
import time

from pydantic import ValidationError

from busqueda import buscar
from configuracion import CONFIG, RAIZ
from contratos import Entrada, RespuestaRAG
from motor import armar_resultado, describir_errores, llamar_y_validar
from proveedores import PROVEEDORES, falta_clave, llamar_modelo, proveedor_activo
from usuarios import BROKER, CONTADORA, Usuario

RAG = CONFIG["rag"]
log = logging.getLogger("rag")

# Lo que ve el usuario cuando no hay evidencia. Es fijo a propósito: un texto escrito por el
# modelo puede insinuar que hay documentos que el usuario no puede ver ("en los fragmentos
# disponibles"). Este no dice nada de permisos, accesos ni de otros documentos.
TEXTO_SIN_EVIDENCIA = "No encontré esta información en los documentos. Lo tiene que revisar una persona."


def ocultar_resumen_sin_fuentes(resumen: str, hay_fuentes: bool, requiere_humano: bool) -> str:
    """Sin fuentes y derivada a una persona -> texto fijo. El original va solo al log interno."""
    if requiere_humano and not hay_fuentes:
        log.info("Resumen del modelo reemplazado por el texto fijo (sin fuentes): %r", resumen)
        return TEXTO_SIN_EVIDENCIA
    return resumen


def armar_prompt_rag() -> str:
    plantilla = (RAIZ / RAG["prompt"]).read_text(encoding="utf-8")
    esquema = json.dumps(RespuestaRAG.model_json_schema(), ensure_ascii=False, indent=2)
    return plantilla.replace("{esquema_json}", esquema)


def evaluar_evidencia(fragmentos: list[dict]) -> str | None:
    """Python decide si vale la pena llamar al modelo. Devuelve el motivo si NO hay evidencia."""
    if not fragmentos:
        return "ningún documento coincide con la consulta"
    similitudes = [f["similitud"] for f in fragmentos if f.get("similitud") is not None]
    mejor = max(similitudes, default=0.0)
    if mejor < RAG["umbral_similitud"]:
        return (f"la coincidencia más cercana tiene similitud {mejor:.2f}, "
                f"menor al umbral {RAG['umbral_similitud']}")
    return None


def describir_fuente(fragmento: dict) -> dict:
    return {"fragmento_id": fragmento["fragmento_id"], "documento": fragmento["documento"],
            "titulo": fragmento["titulo"], "seccion": fragmento["seccion"]}


def responder(entrada: dict | Entrada, usuario: Usuario, proveedor: str | None = None,
              llamar=None, coleccion=None, k: int | None = None) -> dict:
    """llamar y coleccion sirven para las pruebas (modelo simulado, base temporal)."""
    inicio = time.perf_counter()
    proveedor = proveedor_activo(proveedor)
    version = RAG["version_prompt"]

    # 1. Validar la entrada (la misma de la PE2) antes de buscar o gastar tokens.
    try:
        entrada = entrada if isinstance(entrada, Entrada) else Entrada(**entrada)
    except ValidationError as error:
        return armar_resultado(False, "VALIDACION_ENTRADA", proveedor, 0, 0, 0, inicio,
                               version, errores=describir_errores(error))

    # 2. Buscar: el filtro por rol viaja dentro de la consulta a ChromaDB.
    fragmentos = buscar(entrada.texto, usuario, k, coleccion=coleccion)
    base = {"usuario": usuario.id, "rol": usuario.rol.value,
            "fragmentos_recuperados": [f["fragmento_id"] for f in fragmentos]}

    # 3. Sin evidencia: no se llama al modelo, se deriva a una persona.
    motivo = evaluar_evidencia(fragmentos)
    if motivo:
        return armar_resultado(True, "SIN_EVIDENCIA", proveedor, 0, 0, 0, inicio, version,
                               **base, salida=None, fuentes=[], requiere_humano=True,
                               motivo=motivo)

    if proveedor not in PROVEEDORES:
        return armar_resultado(False, "CONFIGURACION", proveedor, 0, 0, 0, inicio, version,
                               errores=[{"campo": "proveedor", "problema":
                                         f"usá uno de estos: {', '.join(PROVEEDORES)}"}])
    if llamar is None:
        variable = falta_clave(proveedor)
        if variable:
            return armar_resultado(False, "CONFIGURACION", proveedor, 0, 0, 0, inicio, version,
                                   errores=[{"campo": variable,
                                             "problema": "falta la clave en el archivo .env"}])
        llamar = llamar_modelo

    # 4. El prompt lleva SOLO los fragmentos recuperados para este usuario.
    mensajes = [{"role": "user", "content": json.dumps({
        "rol_usuario": usuario.rol.value,
        "consulta": entrada.model_dump(mode="json"),
        "fragmentos": [{"fragmento_id": f["fragmento_id"], "documento": f["titulo"],
                        "seccion": f["seccion"], "texto": f["texto"]} for f in fragmentos],
    }, ensure_ascii=False)}]
    contexto = {
        "texto": "\n\n".join(f["texto"] for f in fragmentos),  # las citas tienen que estar acá
        "fragmentos": {f["fragmento_id"]: f["texto"] for f in fragmentos},
        "datos_vigentes": {campo.value: valor
                           for campo, valor in (entrada.datos_vigentes or {}).items()},
    }
    r = llamar_y_validar(RespuestaRAG, armar_prompt_rag(), mensajes, contexto, proveedor, llamar)

    if not r["ok"]:
        # Si el modelo no logra una respuesta válida, tampoco se inventa: decide una persona.
        return armar_resultado(False, r["etapa"], proveedor, r["intentos"], r["tokens_entrada"],
                               r["tokens_salida"], inicio, version, **base, salida=None,
                               fuentes=[], requiere_humano=True, errores=r["errores"])

    respuesta: RespuestaRAG = r["objeto"]
    por_id = {f["fragmento_id"]: f for f in fragmentos}
    salida = respuesta.model_dump(mode="json", exclude={"fuentes", "requiere_humano"})
    salida["resumen"] = ocultar_resumen_sin_fuentes(salida["resumen"], bool(respuesta.fuentes),
                                                    respuesta.requiere_humano)
    return armar_resultado(
        True, "OK", proveedor, r["intentos"], r["tokens_entrada"], r["tokens_salida"], inicio,
        version, **base,
        salida=salida,
        fuentes=[describir_fuente(por_id[f]) for f in respuesta.fuentes],
        requiere_humano=respuesta.requiere_humano)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Tres consultas de ejemplo al RAG")
    parser.add_argument("--proveedor", choices=PROVEEDORES, help="por defecto, el de config.toml")
    proveedor = parser.parse_args().proveedor

    ejemplos = [
        ("Respuesta con fuentes (contadora)", CONTADORA,
         "¿Cuál es el valor de realización de la tasación TAS-2026-0412?"),
        ("Sin respuesta en los documentos (broker)", BROKER,
         "¿Cuál es el precio de venta por lote en el Proyecto C de Salta?"),
        ("Documento restringido (contadora pide la estrategia)", CONTADORA,
         "¿Cuál es el precio piso por lote del Proyecto A?"),
    ]
    for titulo, usuario, pregunta in ejemplos:
        print(f"\n== {titulo} ==\n> {pregunta}")
        resultado = responder({"id_operacion": "OP-001", "tipo_fuente": "mail",
                               "texto": pregunta}, usuario, proveedor)
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
