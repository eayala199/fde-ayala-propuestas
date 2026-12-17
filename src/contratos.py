"""Contrato de datos del asistente de propuestas: qué entra al motor y qué tiene que salir.

Historia de usuario 1 (PE1):
    Como broker, quiero que, cuando cambie un supuesto de una operación, el asistente detecte
    qué cifras se ven afectadas y me prepare una nueva versión con los cambios marcados,
    para dejar de rehacer documentos a mano.

Principio de diseño (riesgo 1 de la PE1): el LLM NUNCA calcula. Solo extrae y clasifica.
Cada cifra lleva su cita literal y su nivel de respaldo; las contradicciones con el expediente
quedan POR CONFIRMAR y las valida el broker.
"""

import re
from enum import Enum
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)


# --- Valores permitidos (Enum): el modelo no puede inventarlos ---------------------
class TipoFuente(str, Enum):
    whatsapp = "whatsapp"
    mail = "mail"
    documento = "documento"
    reunion = "reunion"


class CampoCifra(str, Enum):
    """Las cifras que mueven una propuesta (hallazgo 2 de la PE1)."""

    cantidad_lotes = "cantidad_lotes"
    superficie_total_m2 = "superficie_total_m2"
    superficie_lote_m2 = "superficie_lote_m2"
    precio_venta_usd = "precio_venta_usd"
    valor_tasacion_usd = "valor_tasacion_usd"
    costo_infraestructura_usd = "costo_infraestructura_usd"
    monto_financiamiento_usd = "monto_financiamiento_usd"
    tasa_anual_pct = "tasa_anual_pct"
    plazo_meses = "plazo_meses"
    tipo_cambio_ars_usd = "tipo_cambio_ars_usd"


class Unidad(str, Enum):
    USD = "USD"
    ARS = "ARS"
    m2 = "m2"
    lotes = "lotes"
    pct = "pct"
    meses = "meses"
    ARS_por_USD = "ARS_por_USD"


class Respaldo(str, Enum):
    documentado = "documentado"  # tasación, plano, presupuesto, contrato
    declarado = "declarado"      # lo afirma una persona (mensaje, mail, reunión)
    estimado = "estimado"        # aproximado, rango o dudoso


class TipoSalida(str, Enum):
    actualizacion_supuesto = "actualizacion_supuesto"
    consulta_dato = "consulta_dato"
    contradiccion = "contradiccion"
    fuera_de_alcance = "fuera_de_alcance"


# Qué unidad acepta cada campo. Los montos *_usd aceptan ARS porque la fuente puede venir
# en pesos: el LLM no convierte, lo hace Python después con un tipo de cambio fechado.
UNIDADES_POR_CAMPO: dict[CampoCifra, set[Unidad]] = {
    CampoCifra.cantidad_lotes: {Unidad.lotes},
    CampoCifra.superficie_total_m2: {Unidad.m2},
    CampoCifra.superficie_lote_m2: {Unidad.m2},
    CampoCifra.precio_venta_usd: {Unidad.USD, Unidad.ARS},
    CampoCifra.valor_tasacion_usd: {Unidad.USD, Unidad.ARS},
    CampoCifra.costo_infraestructura_usd: {Unidad.USD, Unidad.ARS},
    CampoCifra.monto_financiamiento_usd: {Unidad.USD, Unidad.ARS},
    CampoCifra.tasa_anual_pct: {Unidad.pct},
    CampoCifra.plazo_meses: {Unidad.meses},
    CampoCifra.tipo_cambio_ars_usd: {Unidad.ARS_por_USD},
}

# La unidad en la que el expediente guarda cada campo (datos_vigentes). Los montos se guardan en
# USD; el resto, en su única unidad. Ojo: tipo_cambio_ars_usd también termina en "_usd" pero no es
# un monto (antes salía como USD y su contradicción con el expediente nunca se detectaba).
UNIDAD_EXPEDIENTE: dict[CampoCifra, Unidad] = {
    campo: (Unidad.USD if Unidad.USD in unidades else next(iter(unidades)))
    for campo, unidades in UNIDADES_POR_CAMPO.items()
}


# Los errores de las reglas que cruzan campos empiezan con "campo: ...". Así el motor
# puede registrar exactamente qué campo falló (ver describir_errores en motor.py).

def normalizar(texto: str) -> str:
    """Minúsculas y un solo espacio: para comparar una cita con la fuente."""
    return re.sub(r"\s+", " ", texto).strip().strip("\"'“”«»").strip().lower()


# --- Entrada ---------------------------------------------------------------------
class Entrada(BaseModel):
    """Un fragmento de información sobre una operación, tal como llegó."""

    # Regla 1 (formato con patrón): los expedientes se identifican como OP-001.
    id_operacion: str = Field(pattern=r"^OP-\d{3}$", description="Expediente, por ejemplo OP-001")
    # Regla 2 (valores permitidos): de dónde viene la información.
    tipo_fuente: TipoFuente = Field(description="Canal por el que llegó la información")
    # Regla 3 (largo mínimo y máximo): no pagamos tokens por mensajes vacíos ni gigantes.
    texto: str = Field(min_length=20, max_length=3000,
                       description="Mensaje, mail, párrafo de documento o audio transcripto")
    # Cifras actuales del expediente, para detectar contradicciones. Las claves se validan
    # contra CampoCifra y los valores tienen que ser >= 0.
    datos_vigentes: dict[CampoCifra, Annotated[float, Field(ge=0)]] | None = Field(
        default=None, description="Cifras vigentes del expediente, en su unidad canónica")

    # Regla 4 (contenido real): rechaza textos hechos de espacios, números o símbolos.
    @field_validator("texto")
    @classmethod
    def validar_texto_legible(cls, valor: str) -> str:
        texto = valor.strip()
        if len(texto) < 20:
            raise ValueError("el texto debe tener al menos 20 caracteres reales sin contar espacios")
        if not any(caracter.isalpha() for caracter in texto):
            raise ValueError("el texto debe incluir palabras legibles, no solo números o símbolos")
        return texto


# --- Salida ----------------------------------------------------------------------
class Cifra(BaseModel):
    """Una cifra extraída de la fuente. Nunca calculada por el modelo."""

    model_config = ConfigDict(extra="forbid")

    campo: CampoCifra
    valor: float = Field(ge=0, description="El número tal como está en la fuente, sin separadores")
    moneda_o_unidad: Unidad
    respaldo: Respaldo
    cita: str = Field(min_length=5, description="Fragmento literal de la fuente donde aparece la cifra")

    @model_validator(mode="after")
    def revisar_cifra(self, info: ValidationInfo) -> "Cifra":
        # Regla de negocio 2 (rango): una tasa anual fuera de 0 a 300 % es un error de lectura.
        if self.campo == CampoCifra.tasa_anual_pct and not 0 <= self.valor <= 300:
            raise ValueError(f"valor: tasa_anual_pct debe estar entre 0 y 300 (vino {self.valor:g})")
        # Regla de coherencia: cada campo admite solo ciertas unidades.
        permitidas = UNIDADES_POR_CAMPO[self.campo]
        if self.moneda_o_unidad not in permitidas:
            nombres = ", ".join(sorted(u.value for u in permitidas))
            raise ValueError(f"moneda_o_unidad: {self.campo.value} no admite la unidad "
                             f"'{self.moneda_o_unidad.value}' (usá {nombres})")
        # Anti-invención: la cita tiene que estar, literal, en el texto de la fuente.
        fuente = (info.context or {}).get("texto")
        if fuente and normalizar(self.cita) not in normalizar(fuente):
            raise ValueError(f"cita: la de {self.campo.value} no aparece literal en la fuente: "
                             f"'{self.cita}'")
        return self


class Salida(BaseModel):
    """Lo que el motor le devuelve al broker para validar."""

    # extra="forbid": si el modelo agrega campos que no pedimos, la salida es inválida.
    model_config = ConfigDict(extra="forbid")

    tipo: TipoSalida
    cifras: list[Cifra]
    contradicciones: list[str] = Field(
        description="Una línea por contradicción, empezando por el nombre del campo")
    requiere_validacion: bool = Field(description="True si el broker tiene que confirmar algo")
    confianza: float = Field(ge=0, le=1, description="Qué tan seguro está el modelo, de 0 a 1")
    resumen: str = Field(min_length=20, max_length=500, description="Resumen breve para el broker")

    @model_validator(mode="after")
    def revisar_reglas_de_negocio(self, info: ValidationInfo) -> "Salida":
        # Regla de negocio 1: ante contradicciones, baja confianza o fuera de alcance,
        # decide el broker.
        if self.contradicciones and not self.requiere_validacion:
            raise ValueError("requiere_validacion: si hay contradicciones, debe ser true")
        if self.confianza < 0.7 and not self.requiere_validacion:
            raise ValueError("requiere_validacion: si la confianza es menor a 0.7, debe ser true")
        if self.tipo == TipoSalida.fuera_de_alcance and not self.requiere_validacion:
            raise ValueError("requiere_validacion: si el tipo es fuera_de_alcance, debe ser true")
        # Una hipótesis nunca pasa sin el broker (hallazgo 1 de la PE1: separar hipótesis
        # de datos confirmados).
        if any(c.respaldo == Respaldo.estimado for c in self.cifras) and not self.requiere_validacion:
            raise ValueError("requiere_validacion: si hay cifras estimadas, debe ser true")
        # Regla de negocio 3: fuera de alcance no puede traer cifras.
        if self.tipo == TipoSalida.fuera_de_alcance and self.cifras:
            raise ValueError("cifras: si el tipo es fuera_de_alcance, debe estar vacía")
        if self.tipo == TipoSalida.contradiccion and not self.contradicciones:
            raise ValueError("contradicciones: si el tipo es contradiccion, no puede estar vacía")

        # Regla determinística (PE1, riesgo 2): si una cifra difiere del expediente y el modelo
        # no la marcó, la salida no valida. Python compara; el LLM no decide qué dato vale.
        vigentes = (info.context or {}).get("datos_vigentes") or {}
        for cifra in self.cifras:
            campo = cifra.campo.value
            if campo not in vigentes or cifra.moneda_o_unidad != UNIDAD_EXPEDIENTE[cifra.campo]:
                continue
            if cifra.valor != vigentes[campo] and not any(
                    campo in linea for linea in self.contradicciones):
                raise ValueError(f"contradicciones: {campo} dice {cifra.valor:g} en la fuente y "
                                 f"{vigentes[campo]:g} en el expediente; falta marcarlo")
        return self


# --- Pre-Entrega 3: respuesta con fuentes ------------------------------------------
class RespuestaRAG(Salida):
    """La Salida de la PE2 más las fuentes citadas y la marca requiere_humano.

    En el RAG, la "fuente" de las citas son los fragmentos recuperados para ese usuario (el
    motor los pasa como contexto). Así la regla anti-invención de la PE2 sigue valiendo: una cifra
    solo valida si su cita aparece literal en un fragmento que el usuario tiene permitido ver.
    """

    fuentes: list[str] = Field(description="fragmento_id de cada fragmento usado para responder")
    requiere_humano: bool = Field(
        description="True si los fragmentos no alcanzan para responder: no se inventa")

    @model_validator(mode="after")
    def revisar_fuentes(self, info: ValidationInfo) -> "RespuestaRAG":
        recuperados: dict[str, str] = (info.context or {}).get("fragmentos") or {}
        # Solo se puede citar lo que la búsqueda devolvió para ESTE usuario.
        for fuente in self.fuentes:
            if fuente not in recuperados:
                raise ValueError(f"fuentes: '{fuente}' no está entre los fragmentos recuperados")
        if self.requiere_humano:
            if self.cifras:
                raise ValueError("cifras: si requiere_humano es true, debe estar vacía")
            if not self.requiere_validacion:
                raise ValueError("requiere_validacion: si requiere_humano es true, debe ser true")
            return self
        if not self.fuentes:
            raise ValueError("fuentes: una respuesta con evidencia tiene que citar al menos un "
                             "fragmento (si no hay evidencia, requiere_humano = true)")
        # Cada cifra tiene que salir de un fragmento citado, no de cualquiera.
        citados = [normalizar(recuperados[f]) for f in self.fuentes]
        for cifra in self.cifras:
            if not any(normalizar(cifra.cita) in texto for texto in citados):
                raise ValueError(f"fuentes: la cita de {cifra.campo.value} no está en los "
                                 f"fragmentos citados: '{cifra.cita}'")
        return self
