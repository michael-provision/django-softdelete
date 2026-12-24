import logging
from collections import Counter

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist
from django.db import connections, models, router, transaction
from django.db.models import query
from django.db.models.lookups import IsNull
from django.utils import timezone

from softdelete.deletion import (
    add_counts,
    apply_on_delete,
    cascade_generic_relation,
    delete_row,
    get_dependent_relations,
    get_generic_relations,
    pending_restrictions,
    raise_for_restrictions,
)
from softdelete.signals import *

logger = logging.getLogger("softdelete")

USE_SOFTDELETE_GROUP = getattr(settings, "USE_SOFTDELETE_GROUP", False)


def _get_record_database(using):
    """Where records for a row on ``using`` live, honouring database routers."""
    changeset = ChangeSet()
    changeset._state.db = using
    return router.db_for_write(ChangeSet, instance=changeset)


def _get_record_key(obj, database):
    return {
        "content_type": ContentType.objects.db_manager(database).get_for_model(obj),
        "object_id": str(obj.pk),
    }


def _determine_change_set(obj, create=True, using=None):
    """The latest changeset that ``obj`` belongs to, created if there is none."""
    database = _get_record_database(
        using or router.db_for_write(type(obj), instance=obj)
    )
    key = _get_record_key(obj, database)
    record = (
        SoftDeleteRecord.objects.using(database)
        .filter(**key)
        .select_related("changeset")
        .order_by("-created_date", "-pk")
        .first()
    )
    if record is not None:
        return record.changeset
    changesets = ChangeSet.objects.using(database)
    changeset = changesets.filter(**key).order_by("-created_date", "-pk").first()
    if changeset is not None:
        return changeset
    if not create:
        raise ObjectDoesNotExist("%r has no changeset" % obj)
    return changesets.create(**key)


class SoftDeleteQuerySet(query.QuerySet):
    def all_with_deleted(self):
        """This queryset without its ``deleted_at IS NULL`` condition."""
        queryset = self.all()
        where = queryset.query.where
        if where.connector != "AND" or where.negated or queryset.query.is_sliced:
            return queryset
        column = queryset.query.resolve_ref("deleted_at")
        where.children = [
            child
            for child in where.children
            if not (isinstance(child, IsNull) and child.rhs and child.lhs == column)
        ]
        return queryset

    def delete(self, using=None, changeset=None):
        """Delete each row as ``SoftDeleteObject.delete`` does.

        Each row is deleted in its own transaction. Wrap the call in
        ``transaction.atomic()`` to delete all of the rows or none.
        """
        self._for_write = True
        using = using or self.db
        counts = Counter()
        for obj in self:
            add_counts(counts, delete_row(obj, using, changeset))
        self._result_cache = None
        return sum(counts.values()), dict(counts)

    delete.alters_data = True
    delete.queryset_only = True

    def undelete(self, using=None):
        self._for_write = True
        using = using or self.db
        for obj in self:
            obj.undelete(using=using)
        self._result_cache = None

    undelete.alters_data = True
    undelete.queryset_only = True


_soft_delete_queryset_classes = {}


def _get_soft_delete_queryset_class(queryset_class):
    """``queryset_class`` with soft deletion added, keeping its own methods."""
    if issubclass(queryset_class, SoftDeleteQuerySet):
        return queryset_class
    if queryset_class is query.QuerySet:
        return SoftDeleteQuerySet
    if queryset_class not in _soft_delete_queryset_classes:
        _soft_delete_queryset_classes[queryset_class] = type(
            "SoftDelete%s" % queryset_class.__name__,
            (queryset_class, SoftDeleteQuerySet),
            {"__module__": queryset_class.__module__},
        )
    return _soft_delete_queryset_classes[queryset_class]


def _to_soft_delete_queryset(queryset):
    queryset.__class__ = _get_soft_delete_queryset_class(queryset.__class__)
    return queryset


class SoftDeleteManager(models.Manager):
    def _get_base_queryset(self):
        """Every row this manager covers, deleted or not."""
        queryset = _to_soft_delete_queryset(super().get_queryset())
        if hasattr(self, "core_filters"):
            queryset = self._apply_rel_filters(queryset)
        return queryset

    def _get_self_queryset(self):
        return self.get_queryset()

    def get_queryset(self):
        return _to_soft_delete_queryset(super().get_queryset()).filter(
            deleted_at__isnull=True
        )

    def all_with_deleted(self, prt=False):
        return self._get_base_queryset()

    def deleted_set(self):
        return self._get_base_queryset().filter(deleted_at__isnull=False)

    def _get_lookup_queryset(self, lookups):
        if "pk" in lookups and getattr(
            settings, "SOFTDELETE_PK_LOOKUP_INCLUDES_DELETED", True
        ):
            return self.all_with_deleted()
        return self._get_self_queryset()

    def get(self, *args, **kwargs):
        return self._get_lookup_queryset(kwargs).get(*args, **kwargs)

    def filter(self, *args, **kwargs):
        return _to_soft_delete_queryset(
            self._get_lookup_queryset(kwargs).filter(*args, **kwargs)
        )


class SoftDeleteObject(models.Model):
    deleted_at = models.DateTimeField(
        blank=True, null=True, default=None,
        editable=False, db_index=True
    )
    objects = SoftDeleteManager()

    _soft_delete = True
    _pending_change = False
    _stored_deleted_at = None

    class Meta:
        abstract = True
        permissions = (
            ('can_undelete', 'Can undelete this object'),
            )

    def get_deleted(self):
        return self.deleted_at is not None

    def set_deleted(self, d):
        """Mark the object to be deleted or restored by the next ``save()``."""
        if bool(d) == self.deleted:
            return
        if self._pending_change:
            self.deleted_at = self._stored_deleted_at
            self._pending_change = False
            return
        self._stored_deleted_at = self.deleted_at
        self._pending_change = True
        self.deleted_at = timezone.now() if d else None

    deleted = property(get_deleted, set_deleted)

    def _get_write_database(self, using=None):
        return using or router.db_for_write(type(self), instance=self)

    def _get_stored_deletion(self, using):
        """Lock the stored row. Returns ``(exists, deleted_at)``."""
        rows = type(self)._base_manager.using(using).filter(pk=self.pk).order_by()
        features = connections[using].features
        if features.has_select_for_update:
            options = {"no_key": True} if features.has_select_for_no_key_update else {}
            rows = rows.select_for_update(**options)
        row = rows.values_list("deleted_at", flat=True)[:1]
        stored = list(row)
        return bool(stored), stored[0] if stored else None

    def _delete_records(self, using):
        """Forget this object's deletion, and changesets left with no records."""
        database = _get_record_database(using)
        key = _get_record_key(self, database)
        ChangeSet.objects.using(database).filter(**key).delete()
        records = SoftDeleteRecord.objects.using(database).filter(**key)
        changeset_ids = list(records.values_list("changeset_id", flat=True))
        if changeset_ids:
            records.delete()
            ChangeSet.objects.using(database).filter(
                pk__in=changeset_ids, soft_delete_records__isnull=True
            ).delete()

    def hard_delete(self, using=None, keep_parents=False):
        """Permanently delete the row and its deletion records."""
        using = self._get_write_database(using)
        with transaction.atomic(using=using):
            if self.pk is not None:
                self._delete_records(using)
            return super().delete(using=using, keep_parents=keep_parents)

    hard_delete.alters_data = True

    def delete(self, using=None, keep_parents=False, changeset=None):
        """Soft-delete a live row, or permanently delete one already deleted."""
        if self.pk is None:
            raise ValueError(
                "%s object can't be deleted because its pk attribute is set to None."
                % self._meta.object_name
            )
        using = self._get_write_database(using)
        previous_deleted_at = self.deleted_at
        restrictions = pending_restrictions.get()
        token = pending_restrictions.set([]) if restrictions is None else None
        try:
            with transaction.atomic(using=using):
                if changeset is None or self.deleted:
                    exists, stored_deleted_at = self._get_stored_deletion(using)
                    if not exists:
                        self._delete_records(using)
                        return 0, {}
                    if self.deleted and stored_deleted_at is not None:
                        return SoftDeleteObject.hard_delete(
                            self, using=using, keep_parents=keep_parents
                        )
                result = self._soft_delete_with_relations(using, changeset)
                if token is not None:
                    raise_for_restrictions(pending_restrictions.get())
                return result
        except BaseException:
            self.deleted_at = previous_deleted_at
            raise
        finally:
            if token is not None:
                pending_restrictions.reset(token)

    delete.alters_data = True

    def _soft_delete_with_relations(self, using, changeset):
        sender = type(self)
        logger.debug("Soft deleting %s %s", sender.__name__, self.pk)
        models.signals.pre_delete.send(
            sender=sender, instance=self, using=using, origin=self
        )
        pre_soft_delete.send(sender=sender, instance=self, using=using)
        changeset = changeset or _determine_change_set(self, using=using)
        changeset.add_record(self, using)
        relations = get_dependent_relations(sender)
        multi_table_children = [
            row
            for relation in relations
            if relation.parent_link
            for row in relation.related_model._base_manager.using(using).filter(
                pk=self.pk, deleted_at__isnull=True
            )
        ]
        self._pending_change = False
        self.deleted_at = timezone.now()
        self.save(using=using)
        counts = Counter({self._meta.label: 1})
        for row in multi_table_children:
            add_counts(counts, delete_row(row, using, changeset))
        for relation in get_generic_relations(sender):
            cascade_generic_relation(relation, self, using, changeset, counts)
        for relation in relations:
            if not relation.parent_link:
                apply_on_delete(relation, self, using, changeset, counts)
        models.signals.post_delete.send(
            sender=sender, instance=self, using=using, origin=self
        )
        post_soft_delete.send(sender=sender, instance=self, using=using)
        return sum(counts.values()), dict(counts)

    def _do_undelete(self, using=None):
        using = self._get_write_database(using)
        pre_undelete.send(sender=self.__class__,
                          instance=self,
                          using=using)
        self._pending_change = False
        self.deleted_at = None
        self.save(using=using)
        post_undelete.send(sender=self.__class__,
                           instance=self,
                           using=using)

    def undelete(self, using=None, changeset=None):
        """Restore this row and everything deleted in the same changeset.

        A deleted row with no changeset is restored on its own. A row that is
        already live only has this instance brought up to date.
        """
        using = self._get_write_database(using)
        with transaction.atomic(using=using):
            try:
                changeset = changeset or _determine_change_set(self, False, using)
            except ObjectDoesNotExist:
                row = type(self)._base_manager.using(using).get(pk=self.pk)
                if row.deleted:
                    row._do_undelete(using)
            else:
                changeset.undelete(using)
        self.refresh_from_db(using=using, fields=["deleted_at"])

    undelete.alters_data = True

    def refresh_from_db(self, using=None, fields=None, **kwargs):
        super().refresh_from_db(using=using, fields=fields, **kwargs)
        if fields is None or "deleted_at" in fields:
            self._pending_change = False

    def save(self, *args, **kwargs):
        if not self._pending_change:
            super().save(*args, **kwargs)
            return
        using = self._get_write_database(kwargs.get("using"))
        deleting = self.deleted
        with transaction.atomic(using=using):
            self._pending_change = False
            self.deleted_at = self._stored_deleted_at
            super().save(*args, **kwargs)
            if deleting:
                self.delete(using=using)
            else:
                self.undelete(using=using)

    save.alters_data = True


class DeletedContent(models.Model):
    """The object that a changeset or a record refers to."""

    id = models.BigAutoField(
        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
    )
    created_date = models.DateTimeField(default=timezone.now)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=100)
    record = GenericForeignKey('content_type', 'object_id')

    class Meta:
        abstract = True

    def find_content(self, using=None):
        """The stored object, or ``None`` if its row or its model is gone."""
        model = self.content_type.model_class()
        if model is None:
            return None
        using = using or router.db_for_write(model, instance=self)
        return model._base_manager.using(using).filter(pk=self.object_id).first()

    def get_content(self):
        content = self.find_content()
        if content is None:
            model = self.content_type.model_class()
            raise getattr(model, "DoesNotExist", ObjectDoesNotExist)(
                "%s %s no longer exists" % (self.content_type, self.object_id)
            )
        self.record = content
        return self.record

    def set_content(self, obj):
        self.record = obj

    def _restore_content(self, using):
        content = self.find_content(using)
        if content is not None and content.deleted:
            content._do_undelete(using or content._state.db)


class ChangeSet(DeletedContent):
    class Meta:
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
        ]

    def add_record(self, obj, using=None):
        """Record that ``obj`` is deleted as part of this changeset."""
        database = self._state.db or _get_record_database(using)
        return SoftDeleteRecord.objects.using(database).get_or_create(
            changeset=self, **_get_record_key(obj, database)
        )[0]

    def undelete(self, using=None):
        """Restore the root object, then the rest in the order it was deleted.

        Rows that no longer exist or are already live are skipped.
        """
        database = self._state.db
        with transaction.atomic(using=database):
            self._restore_content(using)
            for record in self.soft_delete_records.using(database).order_by("pk"):
                record._restore_content(using)
            self.delete(using=database)

    undelete.alters_data = True

    def __str__(self):
        return 'Changeset: %s, %s' % (self.created_date, self.record)

    content = property(DeletedContent.get_content, DeletedContent.set_content)


class SoftDeleteRecord(DeletedContent):
    changeset = models.ForeignKey(
        ChangeSet,
        related_name='soft_delete_records',
        on_delete=models.CASCADE
    )

    class Meta:
        unique_together = (('changeset', 'content_type', 'object_id'),)
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
        ]

    def undelete(self, using=None):
        """Restore only this object, leaving the rest of the changeset deleted."""
        database = self._state.db
        changeset = self.changeset
        with transaction.atomic(using=database):
            self._restore_content(using)
            self.delete(using=database)
            if not changeset.soft_delete_records.using(database).exists():
                changeset.delete(using=database)

    undelete.alters_data = True

    def __str__(self):
        return 'SoftDeleteRecord: (%s), (%s/%s), %s' % (
            self.record,
            self.content_type,
            self.object_id,
            self.changeset.created_date)

    content = property(DeletedContent.get_content, DeletedContent.set_content)


def has_undelete_permission(user, model):
    """Whether ``user`` may restore rows of ``model``.

    Granted by ``softdelete.can_undelete`` for every model, by the model's
    change permission, or by the ``can_undelete`` permission of that model.
    """
    if not user.is_active:
        return False
    if user.has_perm("softdelete.can_undelete"):
        return True
    options = model._meta
    if user.has_perm("%s.change_%s" % (options.app_label, options.model_name)):
        return True
    return Permission.objects.filter(
        models.Q(user=user) | models.Q(group__user=user),
        content_type=ContentType.objects.get_for_model(model),
        codename="can_undelete",
    ).exists()


def assign_permissions(user_or_group):
    """Grant everything needed to browse and restore changesets."""
    if isinstance(user_or_group, Group):
        granted = user_or_group.permissions
    else:
        granted = user_or_group.user_permissions
    for model in (ChangeSet, SoftDeleteRecord):
        content_type = ContentType.objects.get_for_model(model)
        Permission.objects.get_or_create(
            codename="can_undelete",
            content_type=content_type,
            defaults={"name": "Can undelete a soft-deleted object"},
        )
        granted.add(*Permission.objects.filter(content_type=content_type))
    return user_or_group


def create_group():
    if getattr(settings, "USE_SOFTDELETE_GROUP", False):
        group, created = Group.objects.get_or_create(name='Softdelete User')
        if created:
            assign_permissions(group)
        return group
