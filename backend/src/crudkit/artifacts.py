"""Trusted project code exposed as isolated interactive tools."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string
from pydantic import BaseModel, ConfigDict

NAME = re.compile(r"[a-z][a-z0-9_-]*\Z")


class ArtifactInputs(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


@dataclass(frozen=True)
class ArtifactOperation:
    label: str
    handler: Callable[[Any, Any], Any]
    inputs: type[ArtifactInputs] = ArtifactInputs
    write: bool = False


@dataclass(frozen=True)
class Artifact:
    slug: str
    title: str
    template_name: str
    can_access: Callable[[Any], bool]
    operations: dict[str, ArtifactOperation] = field(default_factory=dict)
    create_types: tuple[str, ...] = ()
    # TYPE_IDs whose record pages offer this tool, opened for that record.
    record_types: tuple[str, ...] = ()


def get_artifacts() -> dict[str, Artifact]:
    """Resolve the explicit registry; invalid registrations fail closed."""
    registry = {}
    for path in getattr(settings, "CRUDKIT_ARTIFACTS", []):
        artifact = import_string(path)
        if not isinstance(artifact, Artifact):
            raise ImproperlyConfigured(f"{path} must be an Artifact instance.")
        if not NAME.fullmatch(artifact.slug) or artifact.slug in registry:
            raise ImproperlyConfigured(f"Invalid or duplicate artifact slug: {artifact.slug!r}.")
        if not artifact.title or not artifact.template_name or not callable(artifact.can_access):
            raise ImproperlyConfigured(f"Artifact {artifact.slug!r} needs a title, template and access predicate.")
        for types in (artifact.create_types, artifact.record_types):
            if not isinstance(types, tuple | list) or not all(isinstance(type_id, str) for type_id in types):
                raise ImproperlyConfigured(f"Artifact {artifact.slug!r} lists its types as a tuple of TYPE_IDs.")
        for name, operation in artifact.operations.items():
            if (
                not NAME.fullmatch(name)
                or not isinstance(operation, ArtifactOperation)
                or not operation.label
                or not callable(operation.handler)
                or not isinstance(operation.inputs, type)
                or not issubclass(operation.inputs, ArtifactInputs)
            ):
                raise ImproperlyConfigured(f"Invalid operation {name!r} on artifact {artifact.slug!r}.")
        registry[artifact.slug] = artifact
    return registry
