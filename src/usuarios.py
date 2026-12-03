"""Quién puede ver qué (requisito 5 de la PE1 y Historia 2).

- Broker: ve todo, incluidas la estrategia de negociación, las conversaciones y los datos de
  inversores de todas las operaciones.
- Contadora aliada: ve solo la información contable, impositiva, societaria y financiera de las
  operaciones en las que interviene. No ve conversaciones privadas, estrategia ni datos de otros
  clientes.

El permiso se traduce en un filtro de metadatos que se aplica EN la consulta a ChromaDB: un
fragmento que el usuario no puede ver nunca sale de la base, así que tampoco puede llegar al prompt.
"""

from enum import Enum

from pydantic import BaseModel, Field


class Rol(str, Enum):
    broker = "broker"
    contadora = "contadora"


class Usuario(BaseModel):
    id: str = Field(min_length=1)
    rol: Rol
    # None = todas las operaciones (solo el broker). Para la contadora, las asignadas.
    operaciones: list[str] | None = None


# Documentos generales (el Manual Maestro) que no pertenecen a una operación.
OPERACION_GENERAL = "GENERAL"

# Usuarios de demostración (datos anonimizados).
BROKER = Usuario(id="broker_titular", rol=Rol.broker)
CONTADORA = Usuario(id="contadora_aliada", rol=Rol.contadora, operaciones=["OP-001"])


def filtro_permisos(usuario: Usuario) -> dict:
    """El filtro `where` de ChromaDB para este usuario.

    Doble condición: el rol tiene que figurar en los roles del fragmento y, si el usuario no ve
    todas las operaciones, el fragmento tiene que ser de una operación asignada (o general).
    """
    por_rol = {"roles": {"$contains": usuario.rol.value}}
    if usuario.operaciones is None:
        return por_rol
    visibles = [*usuario.operaciones, OPERACION_GENERAL]
    return {"$and": [por_rol, {"operacion": {"$in": visibles}}]}
