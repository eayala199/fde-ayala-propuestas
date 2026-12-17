"""Pruebas de la Pre-Entrega 4, sin API key: servidor MCP, sistema del cliente y agente.

El servidor MCP corre en el mismo proceso (Client(servidor)) contra una base SQLite temporal, y el
modelo es un guion de decisiones. Así se prueba el grafo entero: el bucle con límite, la pausa con
interrupt, los dos caminos de la aprobación y el estado persistente entre "procesos".
"""

import json

import pytest

import agente as modulo_agente
import servidor_mcp
import sistema_cliente
from agente import (
    Decision,
    abrir_checkpointer,
    construir_agente,
    correr,
    entrada_nueva,
    exportar_mermaid,
    retomar,
    validar_argumentos,
)
from cliente_mcp import ConexionMCP
from contratos import UNIDAD_EXPEDIENTE, CampoCifra, Unidad
from langgraph.checkpoint.memory import InMemorySaver
from usuarios import BROKER, CONTADORA

ACTUALIZAR_160 = {"id_operacion": "OP-001", "campo": "cantidad_lotes", "valor_nuevo": 160,
                  "respaldo": "declarado", "motivo": "El desarrollador confirmó 160 comercializables",
                  "origen": "WhatsApp del desarrollador del 02/10/2026"}


@pytest.fixture(autouse=True)
def base_temporal(tmp_path, monkeypatch):
    """Cada prueba arranca con el expediente inicial en una base propia."""
    monkeypatch.setenv("BASE_CLIENTE", str(tmp_path / "expediente.sqlite"))
    sistema_cliente.reiniciar()
    # buscar_documentos sin ChromaDB: dos fragmentos fijos.
    monkeypatch.setattr(modulo_agente, "buscar_documentos", lambda consulta, usuario, col=None: {
        "fragmentos": [{"documento": "Plano PL-A-02", "seccion": "Lotes con restricciones",
                        "texto": "el desarrollador informa 160 lotes comercializables"}]})


@pytest.fixture
def conexion():
    return ConexionMCP(servidor_mcp.servidor)   # en el mismo proceso, sin subproceso


class Guion:
    """Modelo simulado: devuelve las decisiones en orden y guarda lo que recibió."""

    def __init__(self, *decisiones):
        self.decisiones = list(decisiones)
        self.llamadas: list[tuple[str, list]] = []

    def __call__(self, sistema, mensajes, proveedor):
        self.llamadas.append((sistema, [dict(m) for m in mensajes]))
        return json.dumps(self.decisiones.pop(0), ensure_ascii=False), 100, 20


def usar(herramienta, **argumentos):
    return {"accion": "usar_herramienta", "herramienta": herramienta, "argumentos": argumentos,
            "razon": f"necesito {herramienta}", "respuesta": None}


def responder(texto):
    return {"accion": "responder", "herramienta": None, "argumentos": {},
            "razon": "ya tengo lo necesario", "respuesta": texto}


def lotes_en_base() -> float:
    supuestos = sistema_cliente.consultar_operacion("OP-001")["supuestos"]
    return next(s["valor"] for s in supuestos if s["campo"] == "cantidad_lotes")


# --- Sistema del cliente y servidor MCP -----------------------------------------------------------
def test_servidor_lista_tres_herramientas_con_su_tipo(conexion):
    herramientas = {h["nombre"]: h for h in conexion.listar_herramientas()}
    assert set(herramientas) == {"listar_operaciones", "consultar_operacion", "actualizar_supuesto"}
    assert herramientas["consultar_operacion"]["solo_lectura"]
    assert not herramientas["actualizar_supuesto"]["solo_lectura"]
    parametros = herramientas["actualizar_supuesto"]["parametros"]
    # Los Enum llegan resueltos: el modelo ve los valores permitidos.
    assert "cantidad_lotes" in parametros["properties"]["campo"]["enum"]
    assert parametros["properties"]["respaldo"]["enum"] == ["documentado", "declarado", "estimado"]
    assert set(parametros["required"]) >= {"id_operacion", "campo", "valor_nuevo", "respaldo"}
    for h in herramientas.values():
        assert len(h["descripcion"]) > 80, "la descripción tiene que alcanzar para elegir bien"


def test_consultar_operacion_y_errores_controlados(conexion):
    ok = conexion.llamar("consultar_operacion", {"id_operacion": "OP-001"})
    assert ok["ok"] and ok["resultado"]["version"] == 3
    assert {s["campo"] for s in ok["resultado"]["supuestos"]} >= {"cantidad_lotes", "tasa_anual_pct"}
    inexistente = conexion.llamar("consultar_operacion", {"id_operacion": "OP-009"})
    assert not inexistente["ok"] and "no existe" in inexistente["resultado"]
    invalido = conexion.llamar("consultar_operacion", {"id_operacion": "001"})
    assert not invalido["ok"]


def test_actualizar_supuesto_registra_version_y_vuelve_a_borrador(conexion):
    r = conexion.llamar("actualizar_supuesto", {**ACTUALIZAR_160, "responsable": "broker_titular"})
    assert r["ok"], r
    assert r["resultado"]["valor_anterior"] == 168 and r["resultado"]["version_nueva"] == 4
    expediente = sistema_cliente.consultar_operacion("OP-001", incluir_historial=True)
    assert expediente["estado"] == "borrador" and expediente["version"] == 4
    assert expediente["historial"][0]["responsable"] == "broker_titular"
    assert lotes_en_base() == 160


@pytest.mark.parametrize("cambio, problema", [
    ({"campo": "tasa_anual_pct", "valor_nuevo": 350}, "entre 0 y 300"),
    ({"valor_nuevo": 168}, "no hay cambio"),
    ({"campo": "cantidad_de_lotes"}, "campo"),
    ({"valor_nuevo": -5}, "valor_nuevo"),
])
def test_actualizar_supuesto_rechaza_lo_invalido_sin_tocar_la_base(conexion, cambio, problema):
    r = conexion.llamar("actualizar_supuesto",
                        {**ACTUALIZAR_160, "responsable": "broker_titular", **cambio})
    assert not r["ok"] and problema in r["resultado"]
    assert sistema_cliente.consultar_operacion("OP-001")["version"] == 3


def test_tipo_de_cambio_se_guarda_en_ars_por_usd():
    # Antes salía USD porque el campo termina en "_usd".
    assert UNIDAD_EXPEDIENTE[CampoCifra.tipo_cambio_ars_usd] is Unidad.ARS_por_USD
    assert UNIDAD_EXPEDIENTE[CampoCifra.precio_venta_usd] is Unidad.USD


# --- Agente: decidir, actuar, pedir aprobación y responder ---------------------------------------
def test_consulta_solo_lectura_no_pausa(conexion):
    guion = Guion(usar("consultar_operacion", id_operacion="OP-001"),
                  usar("buscar_documentos", consulta="lotes comercializables"),
                  responder("El expediente tiene 168 lotes; el plano dice 160 comercializables."))
    agente = construir_agente(conexion, guion, InMemorySaver())
    r = correr(agente, "t1", entrada_nueva("¿Cuántos lotes tiene OP-001?", BROKER))
    assert r["pausa"] is None and r["estado"]["fin"] == "respuesta"
    assert [e["herramienta"] for e in r["estado"]["ejecutadas"]] == ["consultar_operacion",
                                                                     "buscar_documentos"]
    assert r["estado"]["pasos"] == 3
    # El resultado de cada herramienta le llega al modelo en el paso siguiente.
    assert "RESULTADO de consultar_operacion" in guion.llamadas[1][1][-1]["content"]
    assert lotes_en_base() == 168


def test_escritura_pausa_y_aprobada_ejecuta(conexion):
    guion = Guion(usar("actualizar_supuesto", **ACTUALIZAR_160, responsable="otro"),
                  responder("Actualicé la cantidad de lotes de OP-001 a 160."))
    agente = construir_agente(conexion, guion, InMemorySaver())
    r = correr(agente, "t2", entrada_nueva("Cargá 160 lotes en OP-001", BROKER))

    # 1. Pausa: muestra qué va a hacer y con qué parámetros. Todavía no tocó la base.
    assert r["siguiente"] == ["pedir_aprobacion"]
    assert r["pausa"]["herramienta"] == "actualizar_supuesto"
    assert r["pausa"]["argumentos"]["valor_nuevo"] == 160
    assert r["pausa"]["argumentos"]["responsable"] == "broker_titular"  # lo pone el sistema
    assert "cantidad_lotes" in r["pausa"]["descripcion"]
    assert lotes_en_base() == 168

    # 2. Aprobada: ejecuta y la respuesta incluye el registro del cambio.
    r = retomar(agente, "t2", True, "broker_titular")
    assert r["pausa"] is None and r["estado"]["fin"] == "respuesta"
    assert lotes_en_base() == 160
    assert "168 -> 160 lotes" in r["estado"]["respuesta_final"]
    assert any("APROBADA" in t["detalle"] for t in r["estado"]["traza"])


def test_escritura_rechazada_no_ejecuta_y_lo_cuenta(conexion):
    guion = Guion(usar("actualizar_supuesto", **{**ACTUALIZAR_160, "campo": "tasa_anual_pct",
                                                  "valor_nuevo": 18, "respaldo": "estimado"}))
    agente = construir_agente(conexion, guion, InMemorySaver())
    correr(agente, "t3", entrada_nueva("Cargá la tasa del 18 %", BROKER))
    r = retomar(agente, "t3", False, "broker_titular", "es un audio, esperemos el mail formal")
    assert r["estado"]["fin"] == "rechazada"
    texto = r["estado"]["respuesta_final"]
    assert "rechazada" in texto and "no cambié tasa_anual_pct de OP-001 a 18" in texto
    assert "esperemos el mail formal" in texto
    assert len(guion.llamadas) == 1          # después del rechazo no se le pregunta al modelo
    assert sistema_cliente.consultar_operacion("OP-001")["version"] == 3


def test_limite_de_pasos_termina_con_mensaje_claro(conexion):
    guion = Guion(*[usar("buscar_documentos", consulta=f"supuesto {i}") for i in range(5)])
    agente = construir_agente(conexion, guion, InMemorySaver())
    r = correr(agente, "t4", entrada_nueva("Revisá todo", BROKER, max_pasos=2))
    assert r["estado"]["fin"] == "limite"
    assert len(guion.llamadas) == 2
    assert "máximo de 2 pasos" in r["estado"]["respuesta_final"]


def test_estado_persistente_se_retoma_desde_otro_proceso(conexion, tmp_path):
    ruta = tmp_path / "checkpoints.sqlite"
    with abrir_checkpointer(ruta) as checkpointer:     # "proceso" 1: llega hasta la pausa
        agente = construir_agente(conexion, Guion(usar("actualizar_supuesto", **ACTUALIZAR_160)),
                                  checkpointer)
        assert correr(agente, "pe4", entrada_nueva("Cargá 160 lotes", BROKER))["pausa"]

    with abrir_checkpointer(ruta) as checkpointer:     # "proceso" 2: mismo thread_id
        agente = construir_agente(conexion, Guion(responder("Listo, quedaron 160 lotes.")),
                                  checkpointer)
        config = {"configurable": {"thread_id": "pe4"}}
        assert agente.get_state(config).interrupts       # la pausa sigue ahí
        r = retomar(agente, "pe4", True, "broker_titular")
        assert r["estado"]["fin"] == "respuesta" and lotes_en_base() == 160

        # Una consulta nueva en el mismo thread ve la conversación anterior.
        guion = Guion(responder("Antes había 168 lotes."))
        agente = construir_agente(conexion, guion, checkpointer)
        correr(agente, "pe4", entrada_nueva("¿Cuántos había antes?", BROKER))
        contenidos = [m["content"] for m in guion.llamadas[0][1]]
        assert contenidos[0] == "Cargá 160 lotes" and contenidos[-1] == "¿Cuántos había antes?"


def test_contadora_no_puede_escribir(conexion):
    # Ni se le ofrece la herramienta, y si el modelo la pide igual, la decisión no valida.
    guion = Guion(usar("actualizar_supuesto", **ACTUALIZAR_160),
                  usar("actualizar_supuesto", **ACTUALIZAR_160))
    agente = construir_agente(conexion, guion, InMemorySaver())
    r = correr(agente, "t5", entrada_nueva("Cargá 160 lotes", CONTADORA))
    assert "actualizar_supuesto" not in guion.llamadas[0][0]
    assert r["pausa"] is None and r["estado"]["fin"] == "error"
    assert lotes_en_base() == 168


def test_parametros_invalidos_no_llegan_a_la_persona(conexion):
    guion = Guion(usar("actualizar_supuesto", **{**ACTUALIZAR_160, "campo": "lotes"}),
                  responder("No pude: el campo no es válido."))
    agente = construir_agente(conexion, guion, InMemorySaver())
    r = correr(agente, "t6", entrada_nueva("Cargá 160 lotes", BROKER))
    assert r["pausa"] is None
    assert "ERROR, no se ejecutó" in guion.llamadas[1][1][-1]["content"]


class ErrorGroq(Exception):
    """Lo que levanta el SDK de Groq cuando el modelo emite una llamada nativa."""
    status_code = 400
    body = {"error": {"code": "tool_use_failed", "failed_generation":
                      '{"name": "buscar_documentos", "arguments": {"consulta": "tasa OP-001"}}'}}


def test_llamada_nativa_de_groq_se_convierte_en_decision(conexion):
    llamadas = []

    def modelo(sistema, mensajes, proveedor):
        llamadas.append(1)
        if len(llamadas) == 1:
            raise ErrorGroq("Tool choice is none, but model called a tool")
        return json.dumps(responder("La tasa cargada es 14 %.")), 10, 5

    agente = construir_agente(conexion, modulo_agente.llamar_robusto(modelo), InMemorySaver())
    r = correr(agente, "t7", entrada_nueva("¿Qué tasa tiene OP-001?", BROKER))
    assert r["estado"]["fin"] == "respuesta"
    assert r["estado"]["ejecutadas"][0]["herramienta"] == "buscar_documentos"
    assert any("llamada nativa convertida" in t["detalle"] for t in r["estado"]["traza"])


def test_otro_error_400_no_se_convierte():
    class Otro(Exception):
        body = {"error": {"code": "invalid_request_error"}}
    assert modulo_agente.llamada_nativa(Otro()) is None


def test_lectura_repetida_no_se_ejecuta_dos_veces(conexion):
    guion = Guion(usar("consultar_operacion", id_operacion="OP-001"),
                  usar("consultar_operacion", id_operacion="OP-001"),
                  responder("El expediente tiene 168 lotes."))
    agente = construir_agente(conexion, guion, InMemorySaver())
    r = correr(agente, "t8", entrada_nueva("¿Cuántos lotes tiene OP-001?", BROKER))
    assert len(r["estado"]["ejecutadas"]) == 1 and r["estado"]["fin"] == "respuesta"
    assert "No se repitió" in guion.llamadas[2][1][-1]["content"]


def test_decision_valida_la_herramienta():
    with pytest.raises(ValueError):
        Decision.model_validate(usar("borrar_todo"), context={"herramientas": {"buscar_documentos"}})
    with pytest.raises(ValueError):
        Decision.model_validate({**responder("x"), "respuesta": ""}, context={"herramientas": set()})


def test_validar_argumentos():
    esquema = {"required": ["a"], "properties": {"a": {"type": "number", "minimum": 0},
                                                  "b": {"enum": ["x", "y"]}}}
    assert validar_argumentos(esquema, {"a": 1, "b": "x"}) == []
    assert len(validar_argumentos(esquema, {"a": -1, "b": "z", "c": 1})) == 3


def test_mermaid_tiene_los_cuatro_nodos():
    codigo = exportar_mermaid()
    for nodo in ("decidir", "ejecutar_herramienta", "pedir_aprobacion", "responder"):
        assert nodo in codigo
