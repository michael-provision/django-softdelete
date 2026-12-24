"""Applying a model's ``on_delete`` rules to a soft delete.

Django applies ``on_delete`` while collecting rows for a SQL ``DELETE``. A soft
delete is an ``UPDATE``, so neither Django nor the database applies the rules
and they have to be applied here.
"""

import inspect
from contextvars import ContextVar

from django.db import models
from django.db.models.deletion import RestrictedError

DATABASE_ON_DELETE = {
    getattr(models, database_rule): getattr(models, python_rule)
    for database_rule, python_rule in (
        ("DB_CASCADE", "CASCADE"),
        ("DB_SET_NULL", "SET_NULL"),
        ("DB_SET_DEFAULT", "SET_DEFAULT"),
    )
    if hasattr(models, database_rule)
}

pending_restrictions = ContextVar("softdelete_pending_restrictions", default=None)


class RelationCollector:
    """The part of Django's ``Collector`` that ``on_delete`` functions call.

    It records what an ``on_delete`` function asks for without deleting.
    """

    def __init__(self, using):
        self.using = using
        self.origin = None
        self.cascades = False
        self.restricts = False
        self.field_updates = []

    def collect(self, objs, *args, **kwargs):
        self.cascades = True

    def add(self, objs, *args, **kwargs):
        self.cascades = True

    def add_dependency(self, *args, **kwargs):
        pass

    def add_field_update(self, field, value, objs):
        self.field_updates.append((field, value))

    def add_restricted_objects(self, field, objs):
        self.restricts = True


def get_dependent_relations(model):
    """Every reverse foreign key and one-to-one, including hidden ones.

    The automatic rows behind a many-to-many field are left out: they stay in
    place so that restoring either side also restores the association.
    """
    return [
        relation
        for relation in model._meta.get_fields(include_hidden=True)
        if relation.auto_created
        and not relation.concrete
        and (relation.one_to_many or relation.one_to_one)
        and not relation.related_model._meta.auto_created
        and relation.on_delete is not models.DO_NOTHING
    ]


def get_generic_relations(model):
    return [
        field
        for field in model._meta.private_fields
        if hasattr(field, "bulk_related_objects")
    ]


def get_referencing_rows(relation, instance, using, manager=None):
    """The live rows whose ``relation`` points at ``instance``."""
    related_model = relation.related_model
    manager = manager or related_model._base_manager
    rows = manager.using(using).filter(**{relation.field.name: instance})
    if is_soft_delete_model(related_model):
        rows = rows.filter(deleted_at__isnull=True)
    return rows


def is_soft_delete_model(model):
    return hasattr(model, "_soft_delete")


def get_cached_instances(relation, instance, rows):
    """Swap in the related object already loaded on ``instance``, if any."""
    if not relation.one_to_one:
        return rows
    cached = relation.get_cached_value(instance, default=None)
    return [cached if cached == row else row for row in rows]


def delete_row(row, using, changeset=None):
    """Delete ``row``, passing only the arguments its ``delete`` accepts."""
    arguments = {"using": using}
    if changeset is not None and is_soft_delete_model(type(row)):
        arguments["changeset"] = changeset
    parameters = inspect.signature(row.delete).parameters.values()
    if not any(parameter.kind is parameter.VAR_KEYWORD for parameter in parameters):
        names = {parameter.name for parameter in parameters}
        if "changeset" in arguments and "changeset" not in names:
            changeset.add_record(row, using)
        arguments = {
            name: value for name, value in arguments.items() if name in names
        }
    return row.delete(**arguments)


def add_counts(counts, result):
    """Add a ``delete()`` result to ``counts``; overrides may return ``None``."""
    if result:
        counts.update(result[1])


def apply_on_delete(relation, instance, using, changeset, counts):
    rows = list(get_referencing_rows(relation, instance, using))
    if not rows:
        return
    collector = RelationCollector(using)
    on_delete = DATABASE_ON_DELETE.get(relation.on_delete, relation.on_delete)
    on_delete(collector, relation.field, rows, using)
    if collector.restricts:
        pending_restrictions.get().append((relation, instance, using))
    for field, value in collector.field_updates:
        update_references(relation, instance, using, rows, field, value)
    if collector.cascades:
        cascade_to_rows(relation, instance, using, changeset, rows, counts)


def update_references(relation, instance, using, rows, field, value):
    attribute = field.name if isinstance(value, models.Model) else field.attname
    for row in get_cached_instances(relation, instance, rows):
        setattr(row, attribute, value)
    model = relation.related_model
    for manager in (model._default_manager, model._base_manager):
        updated = get_referencing_rows(relation, instance, using, manager).update(
            **{field.name: value}
        )
        if updated == len(rows):
            return


def cascade_to_rows(relation, instance, using, changeset, rows, counts):
    if relation.one_to_one:
        for row in get_cached_instances(relation, instance, rows):
            add_counts(counts, delete_row(row, using, changeset))
        return
    model = relation.related_model
    soft = is_soft_delete_model(model)
    managed = get_referencing_rows(relation, instance, using, model._default_manager)
    if not soft:
        add_counts(counts, managed.delete())
        add_counts(counts, get_referencing_rows(relation, instance, using).delete())
        return
    if hasattr(managed, "undelete"):
        add_counts(counts, managed.delete(using=using, changeset=changeset))
    for row in get_referencing_rows(relation, instance, using):
        add_counts(counts, delete_row(row, using, changeset))


def cascade_generic_relation(relation, instance, using, changeset, counts):
    for row in relation.bulk_related_objects([instance], using):
        if is_soft_delete_model(type(row)) and row.deleted_at is not None:
            continue
        add_counts(counts, delete_row(row, using, changeset))


def raise_for_restrictions(restrictions):
    """Raise if a ``RESTRICT`` reference outlived the whole cascade."""
    for relation, instance, using in restrictions:
        rows = set(get_referencing_rows(relation, instance, using))
        if rows:
            raise RestrictedError(
                "Cannot delete some instances of model %r because they are "
                "referenced through restricted foreign keys: '%s.%s'."
                % (
                    type(instance).__name__,
                    relation.related_model.__name__,
                    relation.field.name,
                ),
                rows,
            )
