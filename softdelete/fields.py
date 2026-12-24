from django.db import models
from django.db.models.fields.related_descriptors import ReverseOneToOneDescriptor


class SoftDeleteReverseOneToOneDescriptor(ReverseOneToOneDescriptor):
    def get_queryset(self, **hints):
        return super().get_queryset(**hints).filter(deleted_at__isnull=True)

    def __get__(self, instance, cls=None):
        related = super().__get__(instance, cls)
        if instance is not None and related.deleted_at is not None:
            raise self.RelatedObjectDoesNotExist(
                "%s has no %s."
                % (instance.__class__.__name__, self.related.get_accessor_name())
            )
        return related


class SoftDeleteOneToOneField(models.OneToOneField):
    """A ``OneToOneField`` whose reverse accessor hides a soft-deleted row.

    Declare it on a ``SoftDeleteObject``. It is recorded in migrations as a
    plain ``OneToOneField``, so switching an existing field needs no migration.
    """

    related_accessor_class = SoftDeleteReverseOneToOneDescriptor

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, "django.db.models.OneToOneField", args, kwargs
