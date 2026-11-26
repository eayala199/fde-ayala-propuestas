"""Pruebas sin API key: corren con  uv run pytest"""

import json

import pytest
from pydantic import ValidationError

from contratos import Cifra, Entrada, Salida
from modelo_simulado import ModeloSimulado
from motor import procesar
from proveedores import PROVEEDORES, a_formato_google, clasificar_error, datos_proveedor

TEXTO = "Confirmado, comercializables son 160 lotes, no 168 como figura en el plano."
CONSULTA = {"id_operacion": "OP-001", "tipo_fuente": "whatsapp", "texto": TEXTO,
            "datos_vigentes": {"cantidad_lotes": 168}}
CIFRA_160 = {"campo": "cantidad_lotes", "valor": 160, "moneda_o_unidad": "lotes",
             "respaldo": "declarado", "cita": "comercializables son 160 lotes"}
CONTRADICCION = "cantidad_lotes: la fuente dice 160, el expediente dice 168. POR CONFIRMAR"


def salida(**cambios) -> dict:
    """Una salida válida para CONSULTA, con los cambios que pida cada prueba."""
    base = {"tipo": "contradiccion", "cifras": [CIFRA_160], "contradicciones": [CONTRADICCION],
            "requiere_validacion": True, "confianza": 0.9,
            "resumen": "El desarrollador dice 160 lotes; el plano decía 168."}
    return {**base, **cambios}


BIEN = json.dumps(salida(), ensure_ascii=False)
MAL = json.dumps(salida(tipo="otra", confianza=1.4, resumen="Ok"))


# --- Contrato: Entrada -----------------------------------------------------------
@pytest.mark.parametrize("id_operacion", ["OP-1", "OP-0001", "op-001", "PED-001"])
def test_entrada_rechaza_id_con_formato_incorrecto(id_operacion):
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "id_operacion": id_operacion})


def test_entrada_rechaza_fuente_no_permitida():
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "tipo_fuente": "telegram"})


@pytest.mark.parametrize("texto", ["160 lotes", "1234567890 1234567890 12345", " " * 30,
                                   "x" * 3001])
def test_entrada_rechaza_texto_corto_ilegible_o_largo(texto):
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "texto": texto})


def test_entrada_rechaza_datos_vigentes_con_campo_inventado_o_negativo():
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "datos_vigentes": {"cantidad_de_casas": 10}})
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "datos_vigentes": {"cantidad_lotes": -1}})


def test_entrada_sin_datos_vigentes_es_valida():
    assert Entrada(**{**CONSULTA, "datos_vigentes": None}).datos_vigentes is None


# --- Contrato: Cifra y Salida ----------------------------------------------------
def test_cifra_rechaza_tasa_fuera_de_rango():
    with pytest.raises(ValidationError, match="entre 0 y 300"):
        Cifra(campo="tasa_anual_pct", valor=301, moneda_o_unidad="pct",
              respaldo="estimado", cita="la tasa es 301")
    Cifra(campo="tasa_anual_pct", valor=300, moneda_o_unidad="pct",
          respaldo="estimado", cita="la tasa es 300")


def test_cifra_rechaza_unidad_incoherente_con_el_campo():
    with pytest.raises(ValidationError, match="no admite la unidad"):
        Cifra(**{**CIFRA_160, "moneda_o_unidad": "m2"})


def test_cifra_acepta_monto_en_pesos_en_campo_usd():
    Cifra(campo="costo_infraestructura_usd", valor=1587339556, moneda_o_unidad="ARS",
          respaldo="documentado", cita="Presupuesto de obras ARS 1.587.339.556")


def test_cifra_rechaza_valor_negativo_y_cita_corta():
    with pytest.raises(ValidationError):
        Cifra(**{**CIFRA_160, "valor": -160})
    with pytest.raises(ValidationError):
        Cifra(**{**CIFRA_160, "cita": "160"})


def test_salida_rechaza_tipo_inventado_confianza_fuera_de_rango_y_resumen_corto():
    with pytest.raises(ValidationError) as info:
        Salida.model_validate_json(MAL)
    campos = {e["loc"][0] for e in info.value.errors()}
    assert {"tipo", "confianza", "resumen"} <= campos


def test_salida_rechaza_campos_inventados():
    with pytest.raises(ValidationError):
        Salida(**salida(precio_sugerido=25000))


def test_regla_1_contradicciones_exigen_validacion():
    with pytest.raises(ValidationError, match="contradicciones"):
        Salida(**salida(requiere_validacion=False))


def test_regla_1_baja_confianza_exige_validacion():
    with pytest.raises(ValidationError, match="menor a 0.7"):
        Salida(**salida(tipo="actualizacion_supuesto", contradicciones=[], confianza=0.5,
                        requiere_validacion=False))


def test_regla_1_cifras_estimadas_exigen_validacion():
    estimada = {**CIFRA_160, "respaldo": "estimado"}
    with pytest.raises(ValidationError, match="estimadas"):
        Salida(**salida(tipo="actualizacion_supuesto", cifras=[estimada], contradicciones=[],
                        requiere_validacion=False))


def test_reglas_1_y_3_fuera_de_alcance():
    with pytest.raises(ValidationError, match="requiere_validacion"):
        Salida(**salida(tipo="fuera_de_alcance", cifras=[], contradicciones=[],
                        requiere_validacion=False))
    with pytest.raises(ValidationError, match="debe estar vacía"):
        Salida(**salida(tipo="fuera_de_alcance", contradicciones=[]))
    Salida(**salida(tipo="fuera_de_alcance", cifras=[], contradicciones=[],
                    resumen="El mensaje no es sobre la operación."))


def test_contradiccion_con_el_expediente_sin_marcar_no_valida():
    sin_marcar = salida(tipo="actualizacion_supuesto", contradicciones=[],
                        requiere_validacion=False)
    contexto = {"texto": TEXTO, "datos_vigentes": {"cantidad_lotes": 168}}
    with pytest.raises(ValidationError, match="falta marcarlo"):
        Salida.model_validate(sin_marcar, context=contexto)
    Salida.model_validate(sin_marcar)  # sin expediente no hay contra qué comparar


def test_cita_que_no_esta_en_la_fuente_no_valida():
    inventada = salida(cifras=[{**CIFRA_160, "cita": "son 160 lotes según el plano"}])
    with pytest.raises(ValidationError, match="no aparece literal"):
        Salida.model_validate(inventada, context={"texto": TEXTO})


# --- Motor ---------------------------------------------------------------------
@pytest.mark.parametrize("proveedor", PROVEEDORES)
def test_ok_en_el_primer_intento_con_cada_proveedor(proveedor):
    r = procesar(CONSULTA, proveedor, llamar=ModeloSimulado([BIEN]))
    assert r["ok"] and r["intentos"] == 1 and r["proveedor"] == proveedor
    assert r["modelo"] == datos_proveedor(proveedor)["modelo"]
    assert r["costo_usd"] > 0
    assert r["salida"]["requiere_validacion"] is True


def test_reintenta_una_vez_y_se_corrige():
    modelo = ModeloSimulado([MAL, BIEN])
    r = procesar(CONSULTA, "anthropic", llamar=modelo)
    assert r["ok"] and r["intentos"] == 2 and modelo.llamadas == 2
    assert r["tokens_entrada"] == 1800  # suma los tokens de los dos intentos


def test_si_falla_dos_veces_devuelve_error_estructurado():
    r = procesar(CONSULTA, "anthropic", llamar=ModeloSimulado([MAL, MAL]))
    assert not r["ok"] and r["etapa"] == "VALIDACION_SALIDA" and r["intentos"] == 2
    assert any(e["campo"] == "confianza" for e in r["errores"])


def test_motor_detecta_contradiccion_no_marcada_y_reintenta():
    sin_marcar = json.dumps(salida(tipo="actualizacion_supuesto", contradicciones=[],
                                   requiere_validacion=False))
    modelo = ModeloSimulado([sin_marcar, BIEN])
    r = procesar(CONSULTA, "anthropic", llamar=modelo)
    assert r["ok"] and r["intentos"] == 2
    assert r["salida"]["contradicciones"] == [CONTRADICCION]


def test_el_error_registra_el_campo_exacto_de_cada_regla():
    mala = json.dumps(salida(cifras=[{**CIFRA_160, "moneda_o_unidad": "m2"},
                                     {"campo": "tasa_anual_pct", "valor": 450,
                                      "moneda_o_unidad": "pct", "respaldo": "estimado",
                                      "cita": "160 lotes"}],
                             requiere_validacion=False))
    r = procesar(CONSULTA, "anthropic", llamar=ModeloSimulado([mala, mala]))
    campos = {e["campo"] for e in r["errores"]}
    assert {"cifras.0.moneda_o_unidad", "cifras.1.valor"} <= campos


def test_acepta_json_envuelto_en_bloque_de_codigo():
    r = procesar(CONSULTA, "anthropic", llamar=ModeloSimulado(["```json\n" + BIEN + "\n```"]))
    assert r["ok"]


def test_respuesta_vacia_cuenta_como_salida_invalida():
    r = procesar(CONSULTA, "anthropic", llamar=ModeloSimulado(["", ""]))
    assert not r["ok"] and r["etapa"] == "VALIDACION_SALIDA"


def test_entrada_invalida_no_llama_al_modelo():
    modelo = ModeloSimulado([BIEN])
    r = procesar({"id_operacion": "OP-1", "tipo_fuente": "whatsapp", "texto": "hola"},
                 "anthropic", llamar=modelo)
    assert r["etapa"] == "VALIDACION_ENTRADA" and modelo.llamadas == 0
    assert r["costo_usd"] == 0
    assert {e["campo"] for e in r["errores"]} == {"id_operacion", "texto"}


def test_proveedor_desconocido_es_error_de_configuracion():
    r = procesar(CONSULTA, "mistral", llamar=ModeloSimulado([BIEN]))
    assert r["etapa"] == "CONFIGURACION"


def test_falta_la_clave(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = procesar(CONSULTA, "anthropic")
    assert r["etapa"] == "CONFIGURACION" and r["errores"][0]["campo"] == "ANTHROPIC_API_KEY"


# --- Errores de API ------------------------------------------------------------
class ErrorFalso(Exception):
    def __init__(self, status_code=None):
        super().__init__("error de prueba")
        self.status_code = status_code


@pytest.mark.parametrize("error, etapa", [
    (ErrorFalso(401), "CONFIGURACION"),
    (ErrorFalso(429), "API_LIMITE"),
    (ConnectionError("sin red"), "API_CONEXION"),
    (TimeoutError("tardó"), "API_CONEXION"),
    (ErrorFalso(500), "API_ERROR"),
])
def test_clasificar_errores_de_api(error, etapa):
    assert clasificar_error(error)[0] == etapa


def test_error_de_api_devuelve_error_estructurado():
    def modelo_sin_red(sistema, mensajes, proveedor):
        raise ConnectionError("sin red")

    r = procesar(CONSULTA, "anthropic", llamar=modelo_sin_red)
    assert not r["ok"] and r["etapa"] == "API_CONEXION" and r["intentos"] == 1


# --- Adaptadores -----------------------------------------------------------------
def test_formato_google_renombra_al_asistente():
    mensajes = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "{}"}]
    assert a_formato_google(mensajes) == [
        {"role": "user", "parts": [{"text": "hola"}]},
        {"role": "model", "parts": [{"text": "{}"}]},
    ]
