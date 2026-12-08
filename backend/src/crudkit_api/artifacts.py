"""Authenticated artifact content, capability calls and form preparation."""

import json
import logging
from typing import Any

from django.core import signing
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.template.loader import render_to_string
from pydantic import ValidationError as InputError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crudkit.artifacts import ArtifactInputs, get_artifacts
from crudkit.audit import audit
from crudkit.authorization import get_authorized_instance, has_model_permission
from crudkit.models import ck_id_regex, parse_ck_id
from crudkit.utils import get_model_types
from crudkit_api import records, services

logger = logging.getLogger(__name__)
CONFIRMATION_SALT = "crudkit.artifacts.confirm"
CONFIRMATION_SECONDS = 300


class CallInputs(ArtifactInputs):
    inputs: dict[str, Any] = {}
    confirmation: str | None = None


class FormInputs(ArtifactInputs):
    type: str
    values: dict[str, Any]


def validate_inputs(schema, value):
    try:
        return schema.model_validate(value)
    except InputError as exc:
        raise ValidationError(
            {
                "detail": "; ".join(
                    f"{'.'.join(map(str, error['loc'])) or 'inputs'}: {error['msg']}"
                    for error in exc.errors(include_input=False, include_url=False)
                )
            }
        ) from exc


def definition(artifact):
    return {"slug": artifact.slug, "title": artifact.title, "record_types": list(artifact.record_types)}


def record_context(artifact, user, record_id):
    """The record a tool is opened for, as the tool is told about it."""
    if not ck_id_regex.fullmatch(record_id):
        raise NotFound("Record not found.")
    type_id, pk = parse_ck_id(record_id)
    instance = get_authorized_instance(user, type_id, pk) if type_id in artifact.record_types else None
    if instance is None:
        raise NotFound("Record not found.")
    return {"id": record_id, "type": type_id, "label": str(instance)}


class ArtifactsViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]
    lookup_value_regex = "[a-z][a-z0-9_-]*"

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    def get_artifact(self, request, pk):
        artifact = get_artifacts().get(pk)
        if artifact is None or not artifact.can_access(request.user):
            raise NotFound("Tool not found.")
        return artifact

    def list(self, request):
        return Response(
            [definition(artifact) for artifact in get_artifacts().values() if artifact.can_access(request.user)]
        )

    def retrieve(self, request, pk=None):
        artifact = self.get_artifact(request, pk)
        record_id = request.query_params.get("record")
        return Response(
            {
                **definition(artifact),
                "context": {"record": record_context(artifact, request.user, record_id) if record_id else None},
                "html": render_to_string(artifact.template_name),
                "operations": {
                    name: {"label": op.label, "write": op.write} for name, op in artifact.operations.items()
                },
                "create_types": [
                    name
                    for name in artifact.create_types
                    if (model := get_model_types().get(name)) and has_model_permission(request.user, model, "add")
                ],
            }
        )

    @action(detail=True, methods=["post"], url_path="operations/(?P<operation>[a-z][a-z0-9_-]*)", url_name="call")
    def call(self, request, pk=None, operation=None):
        artifact = self.get_artifact(request, pk)
        registered = artifact.operations.get(operation)
        if registered is None:
            raise NotFound("Operation not found.")
        call = validate_inputs(CallInputs, request.data)
        inputs = validate_inputs(registered.inputs, call.inputs)
        bound = {
            "user": str(request.user.pk),
            "artifact": artifact.slug,
            "operation": operation,
            "inputs": inputs.model_dump(mode="json"),
        }
        if registered.write:
            if call.confirmation is None:
                return Response(
                    {
                        "status": "confirmation_required",
                        "label": registered.label,
                        "inputs": bound["inputs"],
                        "confirmation": signing.dumps(bound, salt=CONFIRMATION_SALT, compress=True),
                    }
                )
            try:
                confirmed = signing.loads(call.confirmation, salt=CONFIRMATION_SALT, max_age=CONFIRMATION_SECONDS)
            except signing.BadSignature as exc:
                raise ValidationError("Confirmation expired or invalid. Please review the operation again.") from exc
            if confirmed != bound:
                raise ValidationError("The operation changed. Please review it again.")
        try:
            with (
                transaction.atomic(),
                audit("ui", client=f"artifact:{artifact.slug}/{operation}", user=request.user) as scope,
            ):
                result = registered.handler(request.user, inputs)
                # Serialize before committing so a broken handler result cannot leave an unreported database write.
                result = json.loads(json.dumps(result, cls=DjangoJSONEncoder, allow_nan=False))
        except DjangoPermissionDenied as exc:
            raise PermissionDenied("You may not perform this operation.") from exc
        except (ValueError, DjangoValidationError, ValidationError) as exc:
            # The services raise a DRF error when a model's own rules refuse the values.
            raise ValidationError(services.error_text(exc)) from exc
        except Exception:
            logger.exception("Artifact operation failed: %s/%s", artifact.slug, operation)
            return Response(
                {"detail": "The operation failed. Please try again."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        response = Response({"status": "completed", "result": result})
        if scope.logged:
            response["X-CrudKit-Change-Set"] = str(scope.change_set)
        return response

    @action(detail=True, methods=["post"], url_path="prepare-form")
    def prepare_form(self, request, pk=None):
        artifact = self.get_artifact(request, pk)
        form = validate_inputs(FormInputs, request.data)
        model = get_model_types().get(form.type)
        if (
            form.type not in artifact.create_types
            or model is None
            or not has_model_permission(request.user, model, "add")
        ):
            raise PermissionDenied("This tool may not prepare that form.")
        try:
            if form.values:
                records.checked_fields(model, request.user, form.values)
            values = records.form_values(model, form.values)
        except (ValueError, TypeError) as exc:
            raise ValidationError(str(exc)) from exc
        return Response({"type": form.type, "values": values})
