"""Muestra el manejo de errores sin API key, con un modelo simulado.

Correlo con:  uv run python src/demo_reintento.py

Caso A: el modelo responde mal (tasa imposible, unidad incorrecta, campo inventado), el motor
        registra qué campo falló, reintenta y el segundo intento valida.
Caso B: el modelo pasa por alto la contradicción con el expediente (160 contra 168 lotes) dos
        veces. Python la detecta, y el motor devuelve un error estructurado en lugar de
        dejar pasar una cifra sin marcar.
"""

import json

from modelo_simulado import ModeloSimulado
from motor import procesar

CONSULTA = {
    "id_operacion": "OP-001",
    "tipo_fuente": "whatsapp",
    "texto": "Confirmado, comercializables son 160 lotes, no 168 como figura en el plano.",
    "datos_vigentes": {"cantidad_lotes": 168},
}

MAL = json.dumps({
    "tipo": "actualizacion",
    "cifras": [{"campo": "cantidad_lotes", "valor": 160, "moneda_o_unidad": "m2",
                "respaldo": "declarado", "cita": "160 lotes"},
               {"campo": "tasa_anual_pct", "valor": 450, "moneda_o_unidad": "pct",
                "respaldo": "estimado", "cita": "160 lotes"}],
    "contradicciones": [],
    "requiere_validacion": False,
    "confianza": 0.9,
    "resumen": "Son 160 lotes.",
    "precio_sugerido": 25000,
})

SIN_MARCAR = json.dumps({
    "tipo": "actualizacion_supuesto",
    "cifras": [{"campo": "cantidad_lotes", "valor": 160, "moneda_o_unidad": "lotes",
                "respaldo": "declarado", "cita": "comercializables son 160 lotes"}],
    "contradicciones": [],
    "requiere_validacion": False,
    "confianza": 0.9,
    "resumen": "El desarrollador confirma 160 lotes comercializables.",
})

BIEN = json.dumps({
    "tipo": "contradiccion",
    "cifras": [{"campo": "cantidad_lotes", "valor": 160, "moneda_o_unidad": "lotes",
                "respaldo": "declarado", "cita": "comercializables son 160 lotes"}],
    "contradicciones": ["cantidad_lotes: la fuente dice 160, el expediente dice 168. "
                        "POR CONFIRMAR"],
    "requiere_validacion": True,
    "confianza": 0.9,
    "resumen": "El desarrollador dice 160 lotes comercializables; el plano decía 168. "
               "Hay que confirmar cuál vale.",
}, ensure_ascii=False)

print("== Caso A: falla el primer intento y el reintento lo corrige ==")
print(json.dumps(procesar(CONSULTA, llamar=ModeloSimulado([MAL, BIEN])),
                 ensure_ascii=False, indent=2))

print("\n== Caso B: la contradicción no se marca dos veces y devuelve un error estructurado ==")
print(json.dumps(procesar(CONSULTA, llamar=ModeloSimulado([SIN_MARCAR, SIN_MARCAR])),
                 ensure_ascii=False, indent=2))
