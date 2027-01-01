"""Generic Celery task for populating AI fields on any CrudKit model."""

import logging
from typing import Any

from celery import shared_task
from django.apps import apps
from django.db import close_old_connections

from crudkit.ai_backend import process
from crudkit.field_access import Restrict, declared
from crudkit.fields import AIBooleanField, AICategoryField, AIForeignKeyField, AISummaryField, AITagsField
from crudkit.models import BaseCrudKitModel

logger = logging.getLogger(__name__)


def _build_field_specs(ai_fields: list) -> dict[str, dict[str, Any]]:
    """Build a dict of {field_name: JSON-Schema-like spec} for the backend."""
    specs: dict[str, dict[str, Any]] = {}
    for field in ai_fields:
        desc = getattr(field, "ai_prompt", "") or field.verbose_name
        if isinstance(field, AISummaryField):
            specs[field.name] = {"type": "string", "description": desc}
        elif isinstance(field, AICategoryField):
            choices = [c[0] for c in (field.choices or [])]
            specs[field.name] = {"type": "string", "description": desc, "enum": choices}
        elif isinstance(field, AIBooleanField):
            specs[field.name] = {"type": "boolean", "description": desc}
        elif isinstance(field, AIForeignKeyField):
            related_model = field.related_model
            qs = related_model.objects.filter(deleted=False)
            options = []
            for obj in qs:
                option = {"pk": str(obj.pk), "name": str(obj)}
                if hasattr(obj, "get_ai_context"):
                    option["context"] = _open_context(obj)
                options.append(option)
            if not options:
                continue
            specs[field.name] = {
                "type": "string",
                "description": desc,
                "enum": [o["pk"] for o in options],
                "options": options,
            }
        elif isinstance(field, AITagsField):
            max_tags = getattr(field, "max_tags", 10)
            specs[field.name] = {
                "type": "array",
                "items": {"type": "string"},
                "description": f"{desc} (max {max_tags} tags)",
            }
    return specs


def _open_context(instance) -> str:
    """The record's `get_ai_context()`. What the AI writes is shown to everyone who sees
    the AI field, so the default text leaves out the fields only some may see
    (`Restrict.view`). A model that writes its own text decides what goes in it."""
    if type(instance).get_ai_context is not BaseCrudKitModel.get_ai_context:
        return instance.get_ai_context()
    return instance.default_ai_context(
        exclude=[name for name, level in declared(type(instance)).items() if level == Restrict.view]
    )


@shared_task
def process_ai_fields(app_label: str, model_name: str, pk: int) -> None:
    """Populate all AI fields on a model instance."""
    close_old_connections()

    model_cls = apps.get_model(app_label, model_name)
    ai_fields = model_cls.get_ai_fields()
    if not ai_fields:
        logger.info(f"No AI fields on {app_label}.{model_name}")
        return

    try:
        instance = model_cls.objects.get(pk=pk)
    except model_cls.DoesNotExist:
        logger.warning(f"{app_label}.{model_name} pk={pk} not found")
        return

    context = _open_context(instance)
    if not context.strip():
        logger.info(f"Empty AI context for {instance}, skipping")
        return

    field_specs = _build_field_specs(ai_fields)

    try:
        result = process(context, field_specs, model_cls.TYPE_ID)
    except Exception:
        logger.exception(f"AI backend call failed for {instance}")
        return

    if not result:
        return

    update_fields = []
    field_map = {f.name: f for f in ai_fields}
    for name, value in result.items():
        if value is None:
            continue
        field = field_map.get(name)
        if not field:
            continue
        if isinstance(field, AICategoryField) and field.choices:
            valid = {c[0] for c in field.choices}
            if value not in valid:
                logger.warning(f"Invalid choice '{value}' for {name}, skipping")
                continue
        if isinstance(field, AIForeignKeyField):
            try:
                related_obj = field.related_model.objects.get(pk=value)
            except (field.related_model.DoesNotExist, ValueError):
                logger.warning(f"Related object pk={value} not found for {name}, skipping")
                continue
            setattr(instance, name, related_obj)
            update_fields.append(f"{name}_id")
            continue
        if isinstance(field, AITagsField):
            value = value[: getattr(field, "max_tags", 10)]
        setattr(instance, name, value)
        update_fields.append(name)

    if update_fields:
        instance.save(update_fields=update_fields)
        logger.info(f"Updated AI fields {update_fields} on {instance}")
