import copy
import functools
import mimetypes
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from drf_extra_fields.fields import Base64FieldMixin, Base64ImageField
from rest_framework import serializers
from rest_framework.fields import CharField, FileField

from crudkit import dependencies
from crudkit.authorization import get_authorized_queryset, has_model_permission, narrows_rows
from crudkit.field_access import EDIT, field_access, hidden_fields, require_feed_add, visible_changes
from crudkit.fields import DEFAULT_CURRENCY
from crudkit.fields import MoneyField as CrudKitMoneyField
from crudkit.models import (
    BaseCrudKitModel,
    ChangeLog,
    CrudKitIDField,
    CrudKitPositiveIntegerField,
    FeedItem,
    WorkLog,
    field_value,
    get_ck_id,
    load_generic_relations,
    parse_ck_id,
    same_value,
)
from crudkit.profile import get_object_images as crudkit_object_images
from crudkit.utils import get_model_types


class CustomBase64FileField(Base64FieldMixin, FileField):
    """
    A custom file field that supports base64 encoded files.
    Accepts all file types and determines extension from MIME type.
    """

    # Accept basic office files and images
    ALLOWED_TYPES = [
        # Office documents
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        # Images
        "jpg",
        "jpeg",
        "png",
        "gif",
        "bmp",
        "webp",
        # Text
        "txt",
        "csv",
    ]

    def get_file_extension(self, filename, decoded_file):
        # Try to get extension from filename first
        if filename and "." in filename:
            return filename.split(".")[-1].lower()

        # For base64 data URLs, try to extract mime type
        if hasattr(self, "_mime_type") and self._mime_type:
            extension = mimetypes.guess_extension(self._mime_type)
            if extension:
                return extension[1:] if extension.startswith(".") else extension

        # Try to detect from file content
        if decoded_file:
            # Check magic bytes for common formats
            if decoded_file.startswith(b"%PDF"):
                return "pdf"
            elif decoded_file.startswith(b"\xff\xd8\xff"):
                return "jpg"
            elif decoded_file.startswith(b"\x89PNG\r\n\x1a\n"):
                return "png"
            elif decoded_file.startswith(b"GIF8"):
                return "gif"
            elif decoded_file.startswith(b"PK\x03\x04"):
                # Could be zip, docx, xlsx, etc.
                return "zip"

        # Default fallback
        return "bin"

    def to_internal_value(self, data):
        # Extract MIME type from data URL if present
        if isinstance(data, str) and data.startswith("data:"):
            try:
                header, ignored = data.split(",", 1)
                mime_type = header.split(":")[1].split(";")[0]
                self._mime_type = mime_type
            except (ValueError, IndexError):
                self._mime_type = None

        return super().to_internal_value(data)


class CrudKitIDFieldSerializer(CharField):
    """Custom serializer field for CrudKitIDField that uses the actual model's TYPE_ID."""

    def to_representation(self, value):
        if value is None:
            return value

        # Get the actual model instance from the parent serializer
        if hasattr(self.parent, "instance"):
            # Single object or list item
            instance = self.parent.instance
            if instance and hasattr(instance.__class__, "TYPE_ID"):
                # Extract numeric ID from the value
                if isinstance(value, str) and len(value) > 3:
                    numeric_id = value[3:]  # Remove any existing prefix
                else:
                    numeric_id = value
                # Return with the correct TYPE_ID for this model
                return get_ck_id(instance.__class__.TYPE_ID, numeric_id)

        # Fallback to default behavior
        return super().to_representation(value)


class CrudKitPositiveIntegerFieldSerializer(CharField):
    """Custom serializer field for CrudKitPositiveIntegerField that ignores numeric field parameters."""

    def __init__(self, **kwargs):
        # Remove numeric field parameters that CharField doesn't accept
        numeric_params = ["max_value", "min_value"]
        for param in numeric_params:
            kwargs.pop(param, None)
        super().__init__(**kwargs)

    def to_representation(self, value):
        """Format the value with the correct TYPE_ID prefix."""
        if value is None:
            return value

        # If already formatted as a string with prefix, return as-is
        if isinstance(value, str):
            from crudkit.models import ck_id_regex

            if ck_id_regex.match(value):
                return value

        # Convert to int if needed
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                return value

        # Get the model instance from parent serializer
        instance = None
        if hasattr(self.parent, "instance"):
            instance = self.parent.instance

        if not instance:
            return value

        # Check if this field is part of a GenericForeignKey
        model_class = instance.__class__
        field_name = self.field_name

        # Look for GenericForeignKey that uses this field
        content_type_field_name = None
        for private_field in model_class._meta.private_fields:
            if hasattr(private_field, "ct_field") and hasattr(private_field, "fk_field"):
                if private_field.fk_field == field_name:
                    content_type_field_name = private_field.ct_field
                    break

        if content_type_field_name:
            # This is a generic FK field - get the related model's TYPE_ID
            content_type = getattr(instance, content_type_field_name, None)
            if content_type:
                try:
                    related_model = content_type.model_class()
                    if related_model and hasattr(related_model, "TYPE_ID"):
                        return get_ck_id(related_model.TYPE_ID, value)
                except Exception:
                    pass
        else:
            # Regular FK field - use the owner model's TYPE_ID
            if hasattr(model_class, "TYPE_ID"):
                return get_ck_id(model_class.TYPE_ID, value)

        return value


class MoneyFieldSerializer(serializers.Field):
    """
    Custom serializer for MoneyField that returns a dictionary with currency information.

    Representation format:
    {
        "currency": "USD",
        "amount": "100.00",
        "amount_default_currency": "700.00",
        "default_currency": "DKK"
    }
    """

    def __init__(self, **kwargs):
        # Remove DecimalField specific kwargs that are not needed for Field
        # These come from the model field definition
        if "max_digits" in kwargs:
            kwargs.pop("max_digits")
        if "decimal_places" in kwargs:
            kwargs.pop("decimal_places")

        super().__init__(**kwargs)

    def to_representation(self, value):
        # If value is None, return None
        if value is None:
            return None

        # Format amount as string with 2 decimal places
        amount_str = f"{value:.2f}"

        # Default values
        instance = None
        currency = DEFAULT_CURRENCY

        # Find the current object that owns this money field
        if hasattr(self.parent, "instance"):
            instance = self.parent.instance

        # If we have an instance, get the appropriate currency
        if instance:
            # Get the field name
            field_name = self.source
            # Find the corresponding currency field
            currency_field_name = "currency"

            # If we have a specific currency field paired with this money field, use that
            if hasattr(instance, f"{field_name}_currency"):
                currency_field_name = f"{field_name}_currency"

            # Get the currency
            currency = getattr(instance, currency_field_name, DEFAULT_CURRENCY)

            # Calculate amount in default currency if it's different; unknown without an exchange rate
            amount_default_currency = value
            if currency != DEFAULT_CURRENCY and hasattr(instance, "convert_to"):
                amount_default_currency = instance.convert_to(DEFAULT_CURRENCY, amount=value)

            amount_default_currency_str = (
                f"{amount_default_currency:.2f}" if amount_default_currency is not None else None
            )

            return {
                "currency": currency,
                "amount": amount_str,
                "amount_default_currency": amount_default_currency_str,
                "default_currency": DEFAULT_CURRENCY,
            }

        # Fallback case - just return with default currency
        return {
            "currency": DEFAULT_CURRENCY,
            "amount": amount_str,
            "amount_default_currency": amount_str,
            "default_currency": DEFAULT_CURRENCY,
        }

    def to_internal_value(self, data):
        # Handle input as dictionary or direct value
        if isinstance(data, dict) and "amount" in data:
            try:
                return float(data["amount"])
            except (ValueError, TypeError) as e:
                raise serializers.ValidationError("Invalid decimal value for amount") from e

        # Handle direct input (string or number)
        try:
            return float(data)
        except (ValueError, TypeError) as e:
            raise serializers.ValidationError("Invalid decimal value") from e


_serializer_field_mapping = serializers.ModelSerializer.serializer_field_mapping.copy()
_serializer_field_mapping.update(
    {
        # Add custom mappings here
        models.ImageField: Base64ImageField,
        models.FileField: CustomBase64FileField,
        CrudKitPositiveIntegerField: CrudKitPositiveIntegerFieldSerializer,
        CrudKitIDField: CrudKitIDFieldSerializer,
        CrudKitMoneyField: MoneyFieldSerializer,
    }
)


def ck_id_of(record):
    """`record`'s CK-ID, or its pk when its model has no TYPE_ID."""
    type_id = getattr(record, "TYPE_ID", None)
    if type_id is None:
        return record.pk
    # A record of an extending type shares its parent's pk, which carries the parent's letters.
    pk = record.pk
    return get_ck_id(type_id, parse_ck_id(pk)[1] if isinstance(pk, str) else pk)


class GenericRelationField(serializers.Field):
    """A generic relation written as a CK-ID. Only records the requesting user
    may view can be linked, so the field can't reach (or probe for) others."""

    def to_representation(self, value):
        return ck_id_of(value)

    def to_internal_value(self, data):
        return record_from_ck_id(data, self.context)


def record_from_ck_id(ck_id, context):
    """The record `ck_id` names, if the requesting user may view it, else a
    ValidationError."""
    try:
        mdl, pk = parse_ck_id(ck_id)
    except ValueError as e:
        raise serializers.ValidationError(str(e)) from e
    model = get_model_types().get(mdl)
    if model is None:
        raise serializers.ValidationError(f"Model {mdl} not found")
    return _get_viewable(model, pk, context, ck_id)


def _get_viewable(model, pk, context, data):
    """The `model` row `pk` that the requesting user may view, else a "not found"
    ValidationError, so a link can't reach (or probe for) records the user can't see.
    Models without a TYPE_ID (e.g. User) are not CrudKit records: only existence is checked."""
    queryset = model.objects.all()
    request = context.get("request")
    if request is not None and getattr(model, "TYPE_ID", None):
        queryset = get_authorized_queryset(request.user, queryset, "view")
    try:
        instance = queryset.filter(pk=pk).first()
    except (ValueError, TypeError):
        instance = None
    if instance is None:
        raise serializers.ValidationError(f"{data} not found")
    return instance


FIELD_NOT_EDITABLE = "You may not change this field."


def context_user(context):
    """The person a serializer works for, or None for code running on its own."""
    if "user" in context:
        return context["user"]
    request = context.get("request")
    return getattr(request, "user", None) if request is not None else None


GENERIC_RELATIONS = ("parent_object", "related_object", "target")
# What is part of a record's activity, and its link to that record.
ACTIVITY = {FeedItem: "parent_object", WorkLog: "related_object"}


class GenericSerializer(serializers.ModelSerializer):
    serializer_field_mapping = _serializer_field_mapping

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # TODO: Look up all generic relations dynamically
        # Resolved via _meta: on Django >= 6, class-level access to a
        # GenericForeignKey returns a descriptor without `blank`.
        for gfk_name in GENERIC_RELATIONS:
            if hasattr(self.Meta.model, gfk_name):
                try:
                    gfk = self.Meta.model._meta.get_field(gfk_name)
                except FieldDoesNotExist:
                    continue
                self.fields[gfk_name] = GenericRelationField(required=gfk.blank)

        to_be_removed = []

        # Per-role field access: hidden fields are left out, read-only ones may
        # be sent back unchanged but not changed (see `validate`).
        access = field_access(context_user(self.context), self.Meta.model)
        self.hidden_names = {name for name, level in access.items() if level is None}
        self.read_only_names = {name for name, level in access.items() if level != EDIT} - self.hidden_names
        for name in self.hidden_names & set(self.fields):
            del self.fields[name]
        for name in self.read_only_names & set(self.fields):
            self.fields[name].required = False

        # Dynamically show fields
        # Skip field filtering for nested serializers (marked with _is_nested attribute)
        is_nested = getattr(self.__class__, "_is_nested", False)
        if "request" in self.context and not is_nested:
            request = self.context["request"]
            fields = request.GET.get("_fields").split(",") if request.GET.get("_fields") else self.fields
            # A saved view may list a field this person may not see: it is left out, not an error.
            fields = [field for field in fields if field not in self.hidden_names]
            for field in fields:
                if field not in self.fields:
                    raise serializers.ValidationError(f"Field {field} not found")
            for field in self.fields:
                if field not in fields:
                    to_be_removed.append(field)

        # hack: remove all password fields

        for field_name in self.fields:
            if field_name.lower().endswith("password"):
                to_be_removed.append(field_name)
        for field_name in set(to_be_removed):
            del self.fields[field_name]

    def represent(self, rows) -> list[dict]:
        """Each of `rows` as `to_representation` gives it. One serializer for all
        of them, as building its fields per row is expensive, and what they link
        to is read for all of them at once."""
        rows = list(rows)
        # The label may name the record a row is about, shown or not.
        load_generic_relations(rows, GENERIC_RELATIONS if "label" in self.fields else self.fields)
        for name, field in self.fields.items():
            if isinstance(field, RelatedRecordField):
                field.check_viewable([value for row in rows if (value := getattr(row, name)) is not None])
        data = []
        for row in rows:
            # MoneyField and CK-ID fields read the row they are of from here.
            self.instance = row
            data.append(self.to_representation(row))
        return data

    def validate(self, attrs):
        attrs = super().validate(attrs)
        initial = self.initial_data if isinstance(getattr(self, "initial_data", None), dict) else {}
        errors = {name: FIELD_NOT_EDITABLE for name in self.hidden_names if name in initial}
        if self.read_only_names & set(attrs):
            current = self.instance if isinstance(self.instance, models.Model) else self.Meta.model()
            candidate = copy.copy(current)
            for name in self.read_only_names & set(attrs):
                setattr(candidate, name, attrs[name])
                field = self.Meta.model._meta.get_field(name)
                if same_value(field, field_value(current, field), field_value(candidate, field)):
                    # Sent back as it was: nothing to write.
                    del attrs[name]
                else:
                    errors[name] = FIELD_NOT_EDITABLE
        if errors:
            raise serializers.ValidationError(errors)
        for model, link in ACTIVITY.items():
            if issubclass(self.Meta.model, model) and link in attrs:
                require_feed_add(context_user(self.context), attrs[link])
        return attrs

    def _validate_model(self, instance):
        try:
            dependencies.apply(instance, context_user(self.context))
            instance.clean()
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"non_field_errors": exc.messages})
            raise serializers.ValidationError(detail) from exc

    def create(self, validated_data):
        validated_data["created_by"] = self.context["request"].user
        validated_data["updated_by"] = self.context["request"].user
        instance = getattr(self, "initial_instance", None) or self.Meta.model()
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if isinstance(instance, WorkLog):
            # `validate` doesn't see a record that came from the URL (`allowed_prefills`).
            require_feed_add(context_user(self.context), instance.related_object)
        self._validate_model(instance)
        instance.save()

        return instance

    def update(self, instance, validated_data):
        instance.updated_by = self.context["request"].user
        for field, value in validated_data.items():
            setattr(instance, field, value)
        self._validate_model(instance)
        instance.save()

        return instance

    label = serializers.SerializerMethodField()

    def get_label(self, obj):
        return obj.__str__() if obj.pk else "[Unsaved object]"

    object_images = serializers.SerializerMethodField(method_name="get_object_images")

    def get_object_images(self, obj):
        if obj.pk:
            images = crudkit_object_images(obj)
            request = self.context.get("request")
            if request and images:
                return [request.build_absolute_uri(img) if img.startswith("/") else img for img in images]
            return images
        return []

    def get_field_names(self, declared_fields, info):
        fields = super().get_field_names(declared_fields, info)
        # Many to many fields currently not supported
        for field in self.Meta.model._meta.many_to_many:
            if field.name in fields:
                fields.remove(field.name)
        return fields

    def build_nested_field(self, field_name, relation_info, nested_depth):
        """
        Create nested fields for forward and reverse relationships.
        """

        if relation_info.to_many:  # Currently not supported
            return super().build_nested_field(field_name, relation_info, nested_depth)

        model_fields = {field.name: field for field in self.Meta.model._meta.fields}
        field = model_fields[field_name]
        kwargs = {"required": not field.blank, "allow_null": field.null}
        if field.editable is False:
            if "required" in kwargs:
                del kwargs["required"]
            kwargs["read_only"] = True
        return _nested_relation_field(relation_info.related_model, nested_depth), kwargs


class RelatedRecordField(serializers.Field):
    """A record another one links to, if the person may view it."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._viewable: dict[Any, bool] = {}

    def check_viewable(self, values) -> None:
        """Find out which of `values`, records of one type, the person may view:
        one query for all of them, and only for a type with row rules."""
        new = {value.pk: value for value in values if value.pk not in self._viewable}
        user = context_user(self.context)
        if not new:
            return
        model = type(next(iter(new.values())))
        viewable = new.keys()
        if user is not None and issubclass(model, BaseCrudKitModel):
            if not has_model_permission(user, model, "view"):
                viewable = set()
            elif narrows_rows(user, model):
                # Filtered before and after the row rule, as in `has_object_permission`.
                linked = get_authorized_queryset(user, model._default_manager.filter(pk__in=new), "view")
                viewable = set(linked.filter(pk__in=new).values_list("pk", flat=True))
        self._viewable.update({pk: pk in viewable for pk in new})

    def may_view(self, value) -> bool:
        self.check_viewable([value])
        return self._viewable[value.pk]


@functools.cache
def _nested_relation_field(related_model, nested_depth):
    """
    Field class rendering a forward FK as a nested object. Cached so building a
    serializer does not create new classes for every relation.
    """

    class NestedSerializer(GenericSerializer):
        _is_nested = True

        class Meta:
            model = related_model
            depth = nested_depth - 1
            fields = "__all__"

    class RelatedField(RelatedRecordField):
        def to_representation(self, value):
            # A record the person may not view is only its ID, so a link can't
            # reveal it (its permission and row rules decide, as when opening it).
            if not self.may_view(value):
                return {"id": ck_id_of(value)}
            # Reuse one nested serializer per field; building its fields per value is expensive.
            # .instance must be set since MoneyField/CrudKitIDField serializers read parent.instance.
            if not hasattr(self, "_nested"):
                self._nested = NestedSerializer(context=self.context)
            self._nested.instance = value
            return self._nested.to_representation(value)

        def to_internal_value(self, data):
            if data in (None, ""):
                return None
            return _get_viewable(related_model, data, self.context, data)

    return RelatedField


class ChangeLogSerializer(GenericSerializer):
    """Leaves the fields the person may not see on the changed record out of
    `field_changes`, as the per-record `history/` action does."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        content_type_id = instance.related_content_type_id
        if data.get("field_changes") and content_type_id:
            model = ContentType.objects.get_for_id(content_type_id).model_class()
            hidden = hidden_fields(context_user(self.context), model) if model else set()
            data["field_changes"] = visible_changes(data["field_changes"], hidden)
        return data


def get_serializer(mdl, depth=1, fields="__all__"):
    return type(
        "%sSerializer" % mdl.__name__,
        (ChangeLogSerializer if mdl is ChangeLog else GenericSerializer,),
        {"Meta": type("Meta", (object,), {"model": mdl, "fields": fields, "depth": depth})},
    )
