r"""Agente supervisado en LangGraph (Pre-Entrega 4).

    START -> decidir -> ejecutar_herramienta -> decidir -> ... -> responder -> END
                     \-> pedir_aprobacion (interrupt) -> ejecutar_herramienta | responder

- decidir: el modelo elige UNA acción por paso (usar una herramienta o responder). Su salida es un
  JSON validado con Pydantic (Decision), con un reintento si no valida, como en la PE2 y la PE3.
- ejecutar_herramienta: buscar_documentos (el RAG de la PE3, con los permisos del usuario) o una
  herramienta del servidor MCP (src/servidor_mcp.py). El resultado vuelve a decidir.
- pedir_aprobacion: antes de una herramienta de escritura, el grafo se pausa con interrupt() y
  muestra qué va a hacer y con qué parámetros. Solo sigue si una persona aprueba.
- responder: arma la respuesta final. Si se llegó al máximo de pasos o la acción fue rechazada, el
  texto lo escribe Python, no el modelo.

Estado persistente: con un checkpointer SQLite, una conversación pausada (por ejemplo, esperando
una aprobación) se retoma con el mismo thread_id, aunque sea desde otro proceso.

    uv run python src/agente.py --usuario broker --thread t1 "¿Cuántos lotes tiene OP-001?"
    uv run python src/agente.py --thread t1 --aprobar            retoma una pausa y aprueba
    uv run python src/agente.py --thread t1 --rechazar --comentario "Esperemos el mail formal"
    uv run python src/agente.py --mermaid                        exporta el diagrama del grafo
"""

import argparse
import json
import operator
import sqlite3
import sys
import time
from contextlib import contextmanager
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, ValidationInfo, model_validator

from busqueda import buscar
from cliente_mcp import ConexionMCP
from configuracion import CONFIG, RAIZ
from motor import calcular_costo, llamar_y_validar
from proveedores import PROVEEDORES, clasificar_error, falta_clave, llamar_modelo, proveedor_activo
from rag import evaluar_evidencia
from usuarios import BROKER, CONTADORA, Usuario

AGENTE = CONFIG["agente"]
USUARIOS = {"broker": BROKER, "contadora": CONTADORA}

# --- Herramienta local: el RAG de la PE3 --------------------------------------------------------
BUSCAR_DOCUMENTOS = {
    "nombre": "buscar_documentos",
    "descripcion": (
        "Busca en los DOCUMENTOS de las operaciones (tasación, plano y memoria técnica, presupuesto "
        "de infraestructura, condiciones de financiación, estructura societaria, conversaciones con "
        "el desarrollador, estrategia de negociación, flujo de fondos y el Manual Maestro) y "
        "devuelve los fragmentos más relevantes con su título y sección. Solo trae lo que el "
        "usuario puede ver. Usala para saber qué dice un documento; las cifras cargadas en el "
        "expediente se leen con consultar_operacion."),
    "parametros": {"type": "object", "required": ["consulta"], "properties": {
        "consulta": {"type": "string", "minLength": 3,
                     "description": "Qué buscar, en una frase concreta con códigos o nombres "
                                    "(por ejemplo: 'valor de realización tasación TAS-2026-0412')"}}},
    "solo_lectura": True,
}


def buscar_documentos(consulta: str, usuario: Usuario, coleccion=None) -> dict:
    """Los fragmentos permitidos para el usuario (el filtro va dentro de la consulta a ChromaDB)."""
    fragmentos = buscar(consulta, usuario, coleccion=coleccion)
    motivo = evaluar_evidencia(fragmentos)
    if motivo:
        return {"fragmentos": [], "aviso": "No encontré documentos sobre esto."}
    return {"fragmentos": [{"documento": f["titulo"], "seccion": f["seccion"], "texto": f["texto"]}
                           for f in fragmentos]}


# --- Estado del grafo ---------------------------------------------------------------------------
class Estado(TypedDict, total=False):
    messages: Annotated[list[dict], operator.add]   # toda la conversación, entre turnos
    usuario: dict                                   # id, rol y operaciones
    pasos: int                                      # decisiones del modelo en esta consulta
    max_pasos: int
    pendiente_aprobacion: dict | None               # la acción de escritura que espera a una persona
    decision: dict | None                           # la última decisión del modelo
    fin: str | None                                 # respuesta | limite | rechazada | error
    respuesta_final: str | None
    ejecutadas: list[dict]                          # herramientas ejecutadas en esta consulta
    rechazo: dict | None
    error: str | None
    tokens_entrada: int
    tokens_salida: int
    traza: Annotated[list[dict], operator.add]      # los pasos, para mostrar y auditar


# --- Decisión del modelo (validada con Pydantic) ------------------------------------------------
class Decision(BaseModel):
    accion: Literal["usar_herramienta", "responder"]
    herramienta: str | None = Field(default=None, description="Nombre exacto de la herramienta")
    argumentos: dict[str, Any] = Field(default_factory=dict)
    razon: str = Field(min_length=5, max_length=500, description="Por qué, en una oración")
    respuesta: str | None = Field(default=None, description="Texto final para el usuario")

    @model_validator(mode="after")
    def coherente(self, info: ValidationInfo):
        disponibles = (info.context or {}).get("herramientas", set())
        if self.accion == "usar_herramienta":
            if self.herramienta not in disponibles:
                raise ValueError(f"herramienta: '{self.herramienta}' no existe; usá una de "
                                 f"{sorted(disponibles)}")
        elif not (self.respuesta and len(self.respuesta.strip()) >= 10):
            raise ValueError("respuesta: para responder hace falta el texto para el usuario")
        return self


def validar_argumentos(esquema: dict, argumentos: dict) -> list[str]:
    """Chequeo previo al pedido de aprobación: que la persona no apruebe algo que el servidor va a
    rechazar. El servidor MCP vuelve a validar todo con sus tipos."""
    errores = []
    propiedades = esquema.get("properties", {})
    for nombre in esquema.get("required", []):
        if nombre not in argumentos:
            errores.append(f"falta el parámetro obligatorio '{nombre}'")
    for nombre, valor in argumentos.items():
        p = propiedades.get(nombre)
        if p is None:
            errores.append(f"el parámetro '{nombre}' no existe")
        elif "enum" in p and valor not in p["enum"]:
            errores.append(f"'{nombre}' tiene que ser uno de {p['enum']}")
        elif p.get("type") == "number" and (isinstance(valor, bool)
                                            or not isinstance(valor, (int, float))):
            errores.append(f"'{nombre}' tiene que ser un número")
        elif p.get("type") == "number" and "minimum" in p and valor < p["minimum"]:
            errores.append(f"'{nombre}' tiene que ser >= {p['minimum']}")
    return errores


def describir_accion(herramienta: str, argumentos: dict) -> str:
    """Lo que ve la persona que aprueba, en una oración."""
    if herramienta == "actualizar_supuesto":
        a = argumentos
        return (f"Cambiar en el expediente {a.get('id_operacion')} el supuesto '{a.get('campo')}' "
                f"a {cifra(a.get('valor_nuevo'))} (respaldo {a.get('respaldo')}, origen: "
                f"{a.get('origen')}). Motivo: {a.get('motivo')}")
    return f"Ejecutar {herramienta} con {json.dumps(argumentos, ensure_ascii=False)}"


def resumir(valor: Any, limite: int = 220) -> str:
    texto = valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False)
    texto = " ".join(texto.split())
    return texto if len(texto) <= limite else texto[:limite] + "…"


NATIVA = "pidió la herramienta con el formato nativo del proveedor; Python la convirtió"


def llamada_nativa(error: Exception) -> str | None:
    """Groq devuelve 400 tool_use_failed cuando el modelo (gpt-oss) emite una llamada a herramienta
    nativa ({"name", "arguments"}) en vez del JSON pedido. La intención está en failed_generation:
    se convierte a una Decision para no perder el paso. Devuelve None si no es ese caso."""
    detalle = (getattr(error, "body", None) or {})
    detalle = detalle.get("error", detalle) if isinstance(detalle, dict) else {}
    if not isinstance(detalle, dict) or detalle.get("code") != "tool_use_failed":
        return None
    try:
        generada = json.loads(detalle.get("failed_generation") or "")
        argumentos = generada.get("arguments", {})
        argumentos = json.loads(argumentos) if isinstance(argumentos, str) else argumentos
        return json.dumps({"accion": "usar_herramienta", "herramienta": generada["name"],
                           "argumentos": argumentos, "razon": NATIVA, "respuesta": None},
                          ensure_ascii=False)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def llamar_robusto(llamar, esperas=(20, 40)):
    """Envuelve llamar_modelo con dos arreglos para el plan gratuito de Groq:
    - 429 (tokens por minuto): espera y reintenta.
    - 400 tool_use_failed: convierte la llamada nativa en una Decision. Groq no informa los tokens
      de esa llamada fallida, así que se registran 0 (subestima un poco el costo)."""
    def envoltorio(sistema, mensajes, proveedor):
        for espera in (*esperas, None):
            try:
                return llamar(sistema, mensajes, proveedor)
            except Exception as error:
                convertida = llamada_nativa(error)
                if convertida:
                    return convertida, 0, 0
                if espera is None or clasificar_error(error)[0] != "API_LIMITE":
                    raise
                print(f"   (límite por minuto del proveedor: espero {espera} s)", file=sys.stderr)
                time.sleep(espera)
    return envoltorio


def cifra(valor) -> str:
    """160.0 -> 160 ; 14.5 -> 14.5"""
    return f"{valor:g}" if isinstance(valor, (int, float)) else str(valor)


# --- El grafo -----------------------------------------------------------------------------------
def construir_agente(conexion: ConexionMCP | None = None, llamar=None, checkpointer=None,
                     proveedor: str | None = None, coleccion=None):
    """conexion, llamar y coleccion sirven para las pruebas (servidor en proceso, modelo simulado,
    base temporal). Las herramientas del servidor se listan una vez, al construir el grafo."""
    conexion = conexion or ConexionMCP()
    proveedor = proveedor_activo(proveedor)
    if llamar is None:
        if proveedor not in PROVEEDORES:
            raise ValueError(f"Proveedor desconocido: {proveedor}")
        variable = falta_clave(proveedor)
        if variable:
            raise RuntimeError(f"Falta {variable} en el archivo .env")
        llamar = llamar_robusto(llamar_modelo)

    herramientas = {h["nombre"]: h for h in [BUSCAR_DOCUMENTOS, *conexion.listar_herramientas()]}
    plantilla = (RAIZ / AGENTE["prompt"]).read_text(encoding="utf-8")
    # Las reglas de escritura van entre <<escritura>> y <</escritura>>: solo para quien puede escribir.
    inicio, fin_bloque = plantilla.index("<<escritura>>"), plantilla.index("<</escritura>>")
    reglas_escritura = plantilla[inicio + len("<<escritura>>\n"):fin_bloque]
    plantilla = plantilla[:inicio] + "{reglas_escritura}" + plantilla[fin_bloque + len("<</escritura>>\n"):]
    SOLO_CONSULTA = ("2. Con este usuario solo consultás: no podés modificar el expediente. Si te "
                     "piden cargar o corregir una cifra,\n   respondé que el cambio lo tiene que "
                     "pedir el broker.\n")
    esquema_decision = json.dumps(Decision.model_json_schema(), ensure_ascii=False)

    def requiere_aprobacion(nombre: str) -> bool:
        # Por defecto se pide aprobación: alcanza con que el servidor no declare solo lectura.
        return nombre in AGENTE["requieren_aprobacion"] or not herramientas[nombre]["solo_lectura"]

    def visibles(usuario: Usuario) -> dict:
        """La contadora no ve las herramientas de escritura: ni siquiera se le ofrecen al modelo."""
        if usuario.rol.value in AGENTE["roles_escritura"]:
            return herramientas
        return {n: h for n, h in herramientas.items() if not requiere_aprobacion(n)}

    def mensajes_para_modelo(mensajes: list[dict]) -> list[dict]:
        convertidos = []
        for m in mensajes:
            if m["role"] == "herramienta":
                convertidos.append({"role": "user", "content":
                                    f"RESULTADO de {m['nombre']}: {m['content']}"})
            else:
                convertidos.append({"role": m["role"], "content": m["content"]})
        return convertidos

    # ---- Nodos ----
    def decidir(estado: Estado) -> dict:
        pasos, maximo = estado.get("pasos", 0), estado["max_pasos"]
        if pasos >= maximo:
            return {"fin": "limite", "traza": [{"paso": pasos, "nodo": "decidir",
                    "detalle": f"límite de {maximo} pasos alcanzado: no se llama al modelo"}]}
        usuario = Usuario(**estado["usuario"])
        disponibles = visibles(usuario)
        catalogo = [{"nombre": h["nombre"], "descripcion": " ".join(h["descripcion"].split()),
                     "requiere_aprobacion": requiere_aprobacion(h["nombre"]),
                     "parametros": h["parametros"]} for h in disponibles.values()]
        sistema = (plantilla
                   .replace("{reglas_escritura}", reglas_escritura
                            if usuario.rol.value in AGENTE["roles_escritura"] else SOLO_CONSULTA)
                   .replace("{usuario}", f"{usuario.id} (rol {usuario.rol.value})")
                   .replace("{herramientas}", json.dumps(catalogo, ensure_ascii=False, indent=1))
                   .replace("{pasos_restantes}", str(maximo - pasos))
                   .replace("{max_pasos}", str(maximo))
                   .replace("{esquema_json}", esquema_decision))
        r = llamar_y_validar(Decision, sistema, mensajes_para_modelo(estado["messages"]),
                             {"herramientas": set(disponibles)}, proveedor, llamar)
        uso = {"pasos": pasos + 1,
               "tokens_entrada": estado.get("tokens_entrada", 0) + r["tokens_entrada"],
               "tokens_salida": estado.get("tokens_salida", 0) + r["tokens_salida"]}
        if not r["ok"]:
            problema = "; ".join(f"{e['campo']}: {e['problema']}" for e in r["errores"])
            return {**uso, "fin": "error", "error": f"{r['etapa']}: {problema}",
                    "traza": [{"paso": pasos + 1, "nodo": "decidir",
                               "detalle": f"sin decisión válida ({r['etapa']})"}]}

        d: Decision = r["objeto"]
        reintento = " · validó en el reintento" if r["intentos"] > 1 else ""
        if d.razon == NATIVA:
            reintento += " · (llamada nativa convertida)"
        if d.accion == "responder":
            return {**uso, "decision": d.model_dump(), "fin": "respuesta",
                    "respuesta_final": d.respuesta,
                    "messages": [{"role": "assistant", "content": d.model_dump_json()}],
                    "traza": [{"paso": pasos + 1, "nodo": "decidir",
                               "detalle": f"responder ({d.razon}){reintento}"}]}

        argumentos = dict(d.argumentos)
        if d.herramienta == "actualizar_supuesto":
            argumentos["responsable"] = usuario.id   # lo pone el sistema, no el modelo
        traza = [{"paso": pasos + 1, "nodo": "decidir",
                  "detalle": f"{d.herramienta}({resumir(argumentos, 400)}) · {d.razon}{reintento}"}]
        mensaje = [{"role": "assistant", "content": json.dumps(
            {**d.model_dump(), "argumentos": argumentos}, ensure_ascii=False)}]
        repetida = next((e for e in estado.get("ejecutadas", [])
                         if e["herramienta"] == d.herramienta and e["argumentos"] == argumentos
                         and not e["escritura"]), None)
        if repetida:
            # Misma lectura, mismos parámetros: el resultado ya está en la conversación.
            return {**uso, "decision": None, "messages": mensaje + [{
                "role": "herramienta", "nombre": d.herramienta,
                "content": "No se repitió: ya hiciste esta llamada con los mismos parámetros y su "
                           "resultado está más arriba. Usalo o probá otra cosa."}],
                "traza": traza + [{"paso": pasos + 1, "nodo": "decidir",
                                   "detalle": "llamada repetida: no se ejecuta otra vez"}]}
        pendiente = None
        if requiere_aprobacion(d.herramienta):
            errores = validar_argumentos(herramientas[d.herramienta]["parametros"], argumentos)
            if errores:
                # No se molesta a una persona con un pedido que el servidor va a rechazar.
                return {**uso, "decision": None, "messages": mensaje + [{
                    "role": "herramienta", "nombre": d.herramienta,
                    "content": "ERROR, no se ejecutó: " + "; ".join(errores)}],
                    "traza": traza + [{"paso": pasos + 1, "nodo": "decidir",
                                       "detalle": "parámetros inválidos: " + "; ".join(errores)}]}
            pendiente = {"herramienta": d.herramienta, "argumentos": argumentos,
                         "razon": d.razon, "estado": "pendiente"}
        return {**uso, "decision": {**d.model_dump(), "argumentos": argumentos},
                "pendiente_aprobacion": pendiente, "messages": mensaje, "traza": traza}

    def pedir_aprobacion(estado: Estado) -> dict:
        accion = estado["pendiente_aprobacion"]
        # El grafo se pausa acá. Lo retoma Command(resume={"aprobada": ..., ...}).
        respuesta = interrupt({
            "tipo": "aprobacion",
            "herramienta": accion["herramienta"],
            "argumentos": accion["argumentos"],
            "descripcion": describir_accion(accion["herramienta"], accion["argumentos"]),
            "razon_del_agente": accion["razon"],
        })
        aprobada = bool(respuesta.get("aprobada")) if isinstance(respuesta, dict) else False
        quien = (respuesta or {}).get("aprobador") or "la persona que revisa"
        comentario = (respuesta or {}).get("comentario") or ""
        paso = estado.get("pasos", 0)
        if aprobada:
            return {"pendiente_aprobacion": {**accion, "estado": "aprobada", "aprobador": quien},
                    "traza": [{"paso": paso, "nodo": "pedir_aprobacion",
                               "detalle": f"APROBADA por {quien}" +
                                          (f": {comentario}" if comentario else "")}]}
        rechazo = {"herramienta": accion["herramienta"], "argumentos": accion["argumentos"],
                   "aprobador": quien, "comentario": comentario}
        return {"pendiente_aprobacion": None, "fin": "rechazada", "rechazo": rechazo,
                "messages": [{"role": "herramienta", "nombre": accion["herramienta"],
                              "content": f"RECHAZADA por {quien}, no se ejecutó. {comentario}"}],
                "traza": [{"paso": paso, "nodo": "pedir_aprobacion",
                           "detalle": f"RECHAZADA por {quien}" +
                                      (f": {comentario}" if comentario else "")}]}

    def ejecutar_herramienta(estado: Estado) -> dict:
        d = estado["decision"]
        nombre, argumentos = d["herramienta"], d["argumentos"]
        usuario = Usuario(**estado["usuario"])
        pendiente = estado.get("pendiente_aprobacion")
        paso = estado.get("pasos", 0)
        if requiere_aprobacion(nombre):
            # Segunda barrera: sin aprobación registrada para ESTA acción, no se ejecuta.
            aprobada = (pendiente and pendiente.get("estado") == "aprobada"
                        and pendiente["herramienta"] == nombre
                        and pendiente["argumentos"] == argumentos)
            permitido = usuario.rol.value in AGENTE["roles_escritura"]
            if not (aprobada and permitido):
                r = {"ok": False, "resultado": "no se ejecutó: falta la aprobación de una persona"
                     if permitido else "no se ejecutó: tu rol no puede modificar el expediente"}
            else:
                r = conexion.llamar(nombre, argumentos)
        elif nombre == "buscar_documentos":
            consulta = str(argumentos.get("consulta", "")).strip()
            r = ({"ok": True, "resultado": buscar_documentos(consulta, usuario, coleccion)}
                 if len(consulta) >= 3 else {"ok": False, "resultado": "falta 'consulta'"})
        else:
            r = conexion.llamar(nombre, argumentos)

        contenido = r["resultado"] if r["ok"] else f"ERROR: {r['resultado']}"
        contenido = contenido if isinstance(contenido, str) else json.dumps(contenido,
                                                                            ensure_ascii=False)
        ejecutada = {"herramienta": nombre, "argumentos": argumentos, "ok": r["ok"],
                     "escritura": requiere_aprobacion(nombre), "resultado": r["resultado"]}
        return {"pendiente_aprobacion": None, "decision": None,
                "ejecutadas": estado.get("ejecutadas", []) + [ejecutada],
                "messages": [{"role": "herramienta", "nombre": nombre, "content": contenido}],
                "traza": [{"paso": paso, "nodo": "ejecutar_herramienta",
                           "detalle": f"{nombre} -> {'ok' if r['ok'] else 'ERROR'}: "
                                      f"{resumir(r['resultado'])}"}]}

    def responder(estado: Estado) -> dict:
        fin = estado.get("fin") or "respuesta"
        ejecutadas = estado.get("ejecutadas", [])
        if fin == "limite":
            hechas = ", ".join(e["herramienta"] for e in ejecutadas) or "ninguna herramienta"
            texto = (f"Llegué al máximo de {estado['max_pasos']} pasos sin terminar la consulta. "
                     f"Alcancé a usar: {hechas}. No doy una respuesta a medias: hacé una pregunta "
                     f"más acotada o que la revise una persona.")
        elif fin == "rechazada":
            r = estado["rechazo"]
            a = r["argumentos"]
            accion = (f"no cambié {a.get('campo')} de {a.get('id_operacion')} a "
                      f"{cifra(a.get('valor_nuevo'))}" if r["herramienta"] == "actualizar_supuesto"
                      else f"no ejecuté {r['herramienta']}")
            texto = (f"La acción fue rechazada, así que {accion}. Lo decidió {r['aprobador']}"
                     + (f": {r['comentario'].rstrip('.')}" if r["comentario"] else "")
                     + ". El expediente quedó sin cambios.")
        elif fin == "error":
            texto = ("No pude completar la consulta por un error del modelo o del proveedor. "
                     "Lo tiene que revisar una persona.")
        else:
            texto = estado["respuesta_final"]
            # Lo que se modificó lo informa Python, aunque el modelo se olvide de decirlo.
            for e in ejecutadas:
                if e["escritura"] and e["ok"] and isinstance(e["resultado"], dict):
                    x = e["resultado"]
                    texto += (f"\n\nRegistro: {x['id_operacion']} · {x['campo']}: "
                              f"{cifra(x['valor_anterior'])} -> {cifra(x['valor_nuevo'])} {x['unidad']} "
                              f"(versión {x['version_nueva']}, estado {x['estado']}).")
        salida = {"fin": fin, "respuesta_final": texto,
                  "traza": [{"paso": estado.get("pasos", 0), "nodo": "responder",
                             "detalle": f"[{fin}] {resumir(texto, 160)}"}]}
        if fin != "respuesta":   # la del modelo ya está en messages como su decisión
            salida["messages"] = [{"role": "assistant", "content": texto}]
        return salida

    # ---- Aristas ----
    def despues_de_decidir(estado: Estado) -> str:
        if estado.get("fin"):
            return "responder"
        if estado.get("decision") is None:
            return "decidir"              # parámetros inválidos: el modelo vuelve a decidir
        pendiente = estado.get("pendiente_aprobacion")
        if pendiente and pendiente.get("estado") == "pendiente":
            return "pedir_aprobacion"
        return "ejecutar_herramienta"

    def despues_de_aprobar(estado: Estado) -> str:
        return "responder" if estado.get("fin") == "rechazada" else "ejecutar_herramienta"

    grafo = StateGraph(Estado)
    grafo.add_node("decidir", decidir)
    grafo.add_node("ejecutar_herramienta", ejecutar_herramienta)
    grafo.add_node("pedir_aprobacion", pedir_aprobacion)
    grafo.add_node("responder", responder)
    grafo.add_edge(START, "decidir")
    grafo.add_conditional_edges("decidir", despues_de_decidir,
                                ["ejecutar_herramienta", "pedir_aprobacion", "responder", "decidir"])
    grafo.add_conditional_edges("pedir_aprobacion", despues_de_aprobar,
                                ["ejecutar_herramienta", "responder"])
    grafo.add_edge("ejecutar_herramienta", "decidir")
    grafo.add_edge("responder", END)
    return grafo.compile(checkpointer=checkpointer)


# --- Uso: una consulta nueva, o retomar una pausa -----------------------------------------------
def entrada_nueva(pregunta: str, usuario: Usuario, max_pasos: int | None = None) -> dict:
    """Cada consulta reinicia los contadores; los mensajes se suman a los del mismo thread."""
    return {"messages": [{"role": "user", "content": pregunta}],
            "usuario": usuario.model_dump(mode="json"),
            "pasos": 0, "max_pasos": max_pasos or AGENTE["max_pasos"],
            "pendiente_aprobacion": None, "decision": None, "fin": None,
            "respuesta_final": None, "ejecutadas": [], "rechazo": None, "error": None,
            "tokens_entrada": 0, "tokens_salida": 0,
            "traza": [{"paso": 0, "nodo": "consulta",
                       "detalle": f"[{usuario.rol.value}] {pregunta}"}]}


def correr(agente, thread_id: str, entrada) -> dict:
    """Corre hasta terminar o hasta una pausa. Devuelve el estado y, si hay, la pausa."""
    config = {"configurable": {"thread_id": thread_id}}
    agente.invoke(entrada, config)
    estado = agente.get_state(config)
    pausa = estado.interrupts[0].value if estado.interrupts else None
    return {"estado": estado.values, "pausa": pausa, "siguiente": list(estado.next)}


def retomar(agente, thread_id: str, aprobada: bool, aprobador: str, comentario: str = "") -> dict:
    return correr(agente, thread_id, Command(resume={"aprobada": aprobada, "aprobador": aprobador,
                                                     "comentario": comentario}))


@contextmanager
def abrir_checkpointer(ruta=None):
    """El estado de las conversaciones en SQLite: sobrevive al proceso (retomar otro día)."""
    ruta = ruta or RAIZ / AGENTE["checkpoints"]
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta, check_same_thread=False)
    try:
        yield SqliteSaver(conexion)
    finally:
        conexion.close()


def costo(estado: dict, proveedor: str | None = None) -> float:
    return calcular_costo(estado.get("tokens_entrada", 0), estado.get("tokens_salida", 0),
                          proveedor_activo(proveedor))


def mostrar(resultado: dict, desde: int = 0) -> None:
    estado = resultado["estado"]
    for t in estado.get("traza", [])[desde:]:
        print(f"  [{t['paso']}] {t['nodo']:<20} {t['detalle']}")
    if resultado["pausa"]:
        p = resultado["pausa"]
        print("\n  ⏸  PAUSA: hace falta la aprobación de una persona")
        print(f"     Acción: {p['descripcion']}")
        print(f"     Herramienta: {p['herramienta']}")
        print(f"     Parámetros: {json.dumps(p['argumentos'], ensure_ascii=False)}")
    else:
        print(f"\n  Respuesta ({estado.get('fin')}):\n  {estado.get('respuesta_final')}")
    print(f"  pasos {estado.get('pasos')}/{estado.get('max_pasos')} · tokens "
          f"{estado.get('tokens_entrada', 0)}+{estado.get('tokens_salida', 0)} · "
          f"USD {costo(estado):.6f}")


def exportar_mermaid() -> str:
    """El diagrama no depende del modelo ni del servidor: se arma con dobles de prueba."""
    class SinServidor:
        def listar_herramientas(self):
            return []
    agente = construir_agente(SinServidor(), llamar=lambda *a: ("{}", 0, 0))
    return agente.get_graph().draw_mermaid()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Agente supervisado (LangGraph + MCP)")
    parser.add_argument("pregunta", nargs="?", help="consulta nueva (si no, retoma una pausa)")
    parser.add_argument("--usuario", choices=USUARIOS, default="broker")
    parser.add_argument("--thread", default="demo", help="thread_id de la conversación")
    parser.add_argument("--max-pasos", type=int, help=f"por defecto {AGENTE['max_pasos']}")
    parser.add_argument("--proveedor", choices=PROVEEDORES)
    decision = parser.add_mutually_exclusive_group()
    decision.add_argument("--aprobar", action="store_true", help="retoma la pausa y aprueba")
    decision.add_argument("--rechazar", action="store_true", help="retoma la pausa y rechaza")
    parser.add_argument("--aprobador", default="broker_titular")
    parser.add_argument("--comentario", default="")
    parser.add_argument("--no-interactivo", action="store_true",
                        help="ante una pausa, termina el proceso en vez de preguntar")
    parser.add_argument("--mermaid", action="store_true", help="exporta el grafo en Mermaid")
    args = parser.parse_args()

    if args.mermaid:
        codigo = exportar_mermaid()
        destino = RAIZ / "resultados" / "grafo_agente.mmd"
        destino.write_text(codigo, encoding="utf-8")
        print(codigo)
        print(f"Guardado en {destino.relative_to(RAIZ)}")
        sys.exit(0)

    with abrir_checkpointer() as checkpointer:
        agente = construir_agente(checkpointer=checkpointer, proveedor=args.proveedor)
        config = {"configurable": {"thread_id": args.thread}}
        previos = len(agente.get_state(config).values.get("traza", []))
        if args.pregunta:
            print(f"thread {args.thread} · {args.usuario}: {args.pregunta}")
            r = correr(agente, args.thread, entrada_nueva(args.pregunta, USUARIOS[args.usuario],
                                                          args.max_pasos))
        elif args.aprobar or args.rechazar:
            if not agente.get_state(config).interrupts:
                sys.exit(f"El thread {args.thread} no tiene ninguna acción esperando aprobación.")
            print(f"thread {args.thread} · retomo la pausa: "
                  f"{'APROBADA' if args.aprobar else 'RECHAZADA'} por {args.aprobador}")
            r = retomar(agente, args.thread, args.aprobar, args.aprobador, args.comentario)
        else:
            sys.exit("Pasá una pregunta, o --aprobar / --rechazar para retomar una pausa.")
        mostrar(r, previos)

        # Modo interactivo: la persona decide en la consola.
        while r["pausa"] and not args.no_interactivo:
            opcion = input("\n  ¿Aprobás? [s/n]: ").strip().lower()
            comentario = input("  Comentario (opcional): ").strip()
            previos = len(r["estado"].get("traza", []))
            r = retomar(agente, args.thread, opcion in ("s", "si", "sí", "y"), args.aprobador,
                        comentario)
            mostrar(r, previos)
        if r["pausa"]:
            print(f"\n  El estado quedó guardado. Retomá con:\n"
                  f"  uv run python src/agente.py --thread {args.thread} --aprobar   (o --rechazar)")
