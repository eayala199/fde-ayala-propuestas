"""Motor LLM base del asistente de propuestas (Preentrega 2).

Recibe un fragmento de información sobre una operación (mensaje, mail, documento o reunión),
se lo pasa a un modelo real y devuelve las cifras extraídas y clasificadas, validadas con
Pydantic, junto con tokens, costo y latencia. El modelo NUNCA calcula: solo extrae y clasifica.

Correlo con:  uv run python src/motor.py
Otro proveedor: uv run python src/motor.py --proveedor anthropic
"""

import argparse
import json
import logging
import time

from pydantic import ValidationError

from configuracion import CONFIG, RAIZ
from contratos import Entrada, Salida
from proveedores import (
    PROVEEDORES,
    clasificar_error,
    datos_proveedor,
    falta_clave,
    llamar_modelo,
    proveedor_activo,
)

_consola = logging.StreamHandler()
_consola.setLevel(logging.WARNING)  # la consola sigue en WARNING aunque el logger "rag" acepte INFO
logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s", handlers=[_consola])
log = logging.getLogger("motor")


# --- 1. Prompt: vive en un archivo aparte, no dentro de la función ----------
def armar_prompt_sistema() -> str:
    plantilla = (RAIZ / CONFIG["prompt"]["archivo"]).read_text(encoding="utf-8")
    esquema = json.dumps(Salida.model_json_schema(), ensure_ascii=False, indent=2)
    return plantilla.replace("{esquema_json}", esquema)


# --- 2. Medición y errores ---------------------------------------------------
def calcular_costo(tokens_entrada: int, tokens_salida: int, proveedor: str) -> float:
    """Usa la tarifa paga del modelo. En un plan gratuito es lo que costaría pagando."""
    datos = datos_proveedor(proveedor)
    costo = (
        tokens_entrada / 1_000_000 * datos["precio_entrada"]
        + tokens_salida / 1_000_000 * datos["precio_salida"]
    )
    return round(costo, 6)


def describir_errores(error: ValidationError) -> list[dict]:
    """Convierte un ValidationError en una lista simple: qué campo y por qué.

    Las reglas de negocio de contratos.py empiezan su mensaje con "campo: ...": ese campo
    se suma a la ubicación para registrar exactamente cuál falló (p. ej. cifras.1.valor).
    """
    errores = []
    for e in error.errors():
        ubicacion = [str(parte) for parte in e["loc"]]
        problema = e["msg"]
        if e["type"] == "value_error":
            problema = problema.removeprefix("Value error, ")
            campo, separador, resto = problema.partition(": ")
            if separador and campo.isidentifier():
                ubicacion.append(campo)
                problema = resto
        errores.append({"campo": ".".join(ubicacion) or "(respuesta completa)",
                        "problema": problema})
    return errores


def extraer_json(texto: str) -> str:
    """Si el modelo envuelve el JSON en ```json ... ```, nos quedamos con el objeto."""
    inicio, fin = texto.find("{"), texto.rfind("}")
    return texto[inicio:fin + 1] if inicio != -1 and fin > inicio else texto


def armar_resultado(ok, etapa, proveedor, intentos, tokens_entrada, tokens_salida,
                    inicio, version_prompt=None, **datos):
    """Toda respuesta del motor, exitosa o no, lleva la misma medición."""
    conocido = proveedor in PROVEEDORES
    return {
        "ok": ok,
        "etapa": etapa,
        **datos,
        "intentos": intentos,
        "tokens_entrada": tokens_entrada,
        "tokens_salida": tokens_salida,
        "costo_usd": calcular_costo(tokens_entrada, tokens_salida, proveedor) if conocido else 0,
        "latencia_ms": int((time.perf_counter() - inicio) * 1000),
        "proveedor": proveedor,
        "modelo": datos_proveedor(proveedor)["modelo"] if conocido else None,
        "plan": datos_proveedor(proveedor)["plan"] if conocido else None,
        "version_prompt": version_prompt or CONFIG["prompt"]["version"],
    }


def llamar_y_validar(esquema, sistema: str, mensajes: list[dict], contexto: dict,
                     proveedor: str, llamar) -> dict:
    """Llama al modelo y valida su respuesta contra `esquema`. Si no valida, un reintento.

    Lo usan el motor de la PE2 (esquema Salida) y el RAG de la PE3 (esquema RespuestaRAG).
    Devuelve ok, etapa, el objeto validado o los errores, intentos y tokens.
    """
    max_intentos = 1 + CONFIG["motor"]["max_reintentos_validacion"]
    tokens_entrada = tokens_salida = 0
    errores: list[dict] = []
    intentos = 0
    for intentos in range(1, max_intentos + 1):
        try:
            texto, t_in, t_out = llamar(sistema, mensajes, proveedor)
        except Exception as error:
            # Atrapamos cualquier error, pero SOLO alrededor de la llamada al proveedor
            # y sin esconderlo: lo clasificamos y guardamos su tipo y su mensaje.
            etapa, problema = clasificar_error(error)
            log.error("Intento %d: error de API (%s): %s", intentos, etapa, problema)
            return {"ok": False, "etapa": etapa, "intentos": intentos,
                    "errores": [{"campo": "api", "problema": problema}],
                    "tokens_entrada": tokens_entrada, "tokens_salida": tokens_salida}

        tokens_entrada += t_in
        tokens_salida += t_out

        try:
            objeto = esquema.model_validate_json(extraer_json(texto), context=contexto)
            return {"ok": True, "etapa": "OK", "intentos": intentos, "objeto": objeto,
                    "tokens_entrada": tokens_entrada, "tokens_salida": tokens_salida}
        except ValidationError as error:
            errores = describir_errores(error)
            for e in errores:
                log.warning("Intento %d: falló el campo '%s': %s",
                            intentos, e["campo"], e["problema"])
            # Para el reintento, le mostramos al modelo su respuesta y qué corregir.
            mensajes.append({"role": "assistant", "content": texto or "(respuesta vacía)"})
            mensajes.append({"role": "user", "content":
                             "Tu respuesta no cumple el esquema. Corregí estos errores y "
                             "devolvé solo el JSON: " + json.dumps(errores, ensure_ascii=False)})

    # Falló la validación en todos los intentos: el sistema no inventa una salida.
    return {"ok": False, "etapa": "VALIDACION_SALIDA", "intentos": intentos, "errores": errores,
            "tokens_entrada": tokens_entrada, "tokens_salida": tokens_salida}


# --- 3. El motor -------------------------------------------------------------
def procesar(datos: dict, proveedor: str | None = None, llamar=None) -> dict:
    """llamar sirve para las pruebas: les pasamos un modelo simulado y no se usa ninguna API."""
    inicio = time.perf_counter()
    proveedor = proveedor_activo(proveedor)
    tokens_entrada = tokens_salida = 0
    intentos = 0

    # Etapa 1: validar la entrada ANTES de gastar tokens.
    try:
        entrada = Entrada(**datos)
    except ValidationError as error:
        log.warning("Entrada inválida: %s", describir_errores(error))
        return armar_resultado(False, "VALIDACION_ENTRADA", proveedor, 0, 0, 0, inicio,
                               errores=describir_errores(error))

    # Etapa 2: revisar que el proveedor exista y que su clave esté en .env.
    if proveedor not in PROVEEDORES:
        return armar_resultado(False, "CONFIGURACION", proveedor, 0, 0, 0, inicio,
                               errores=[{"campo": "proveedor", "problema":
                                         f"usá uno de estos: {', '.join(PROVEEDORES)}"}])
    if llamar is None:
        variable = falta_clave(proveedor)
        if variable:
            return armar_resultado(False, "CONFIGURACION", proveedor, 0, 0, 0, inicio,
                                   errores=[{"campo": variable,
                                             "problema": "falta la clave en el archivo .env"}])
        llamar = llamar_modelo

    sistema = armar_prompt_sistema()
    mensajes = [{"role": "user", "content": entrada.model_dump_json()}]
    # Lo que Python usa para validar la salida sin preguntarle al modelo: el texto original
    # (las citas tienen que estar ahí) y las cifras vigentes (para detectar contradicciones).
    contexto = {
        "texto": entrada.texto,
        "datos_vigentes": {campo.value: valor
                           for campo, valor in (entrada.datos_vigentes or {}).items()},
    }

    # Etapa 3: llamar al modelo y validar. Si falla la validación, un reintento. Si vuelve a
    # fallar, el fragmento queda para que lo revise el broker a mano.
    r = llamar_y_validar(Salida, sistema, mensajes, contexto, proveedor, llamar)
    datos = ({"salida": r["objeto"].model_dump(mode="json")} if r["ok"]
             else {"errores": r["errores"]})
    return armar_resultado(r["ok"], r["etapa"], proveedor, r["intentos"], r["tokens_entrada"],
                           r["tokens_salida"], inicio, **datos)


# --- 4. Prueba rápida: una ejecución exitosa y una con error -----------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prueba rápida del motor")
    parser.add_argument("--proveedor", choices=PROVEEDORES, help="por defecto, el de config.toml")
    proveedor = parser.parse_args().proveedor

    print("== Ejecución 1: el desarrollador corrige la cantidad de lotes ==")
    ok = procesar({"id_operacion": "OP-001", "tipo_fuente": "whatsapp",
                   "texto": "Confirmado, comercializables son 160 lotes, no 168 como figura "
                            "en el plano.",
                   "datos_vigentes": {"cantidad_lotes": 168}}, proveedor)
    print(json.dumps(ok, ensure_ascii=False, indent=2))

    print("\n== Ejecución 2: entrada inválida (no gasta tokens) ==")
    error = procesar({"id_operacion": "OP-1", "tipo_fuente": "telegram",
                      "texto": "160 lotes"}, proveedor)
    print(json.dumps(error, ensure_ascii=False, indent=2))
