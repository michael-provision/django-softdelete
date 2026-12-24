# django-softdelete

Soft delete for the Django ORM, with support for undelete.

Deleting an object marks it, and everything its deletion cascades to, as
deleted. Undeleting the object restores all of it.

This is a fork of [scoursen/django-softdelete](https://github.com/scoursen/django-softdelete).
See [CHANGELOG.md](CHANGELOG.md) for what it fixes.

## Requirements

* Python 3.10+
* Django 4.2+, with `django.contrib.contenttypes` and `django.contrib.auth`

## Installation

    pip install git+https://github.com/michael-provision/django-softdelete

Add `softdelete` to `INSTALLED_APPS` and run `python manage.py migrate`:

    INSTALLED_APPS = [
        ...
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "softdelete",
    ]

## Usage

```python
from django.db import models
from softdelete.models import SoftDeleteObject


class Article(SoftDeleteObject):
    title = models.CharField(max_length=100)


class Comment(SoftDeleteObject):
    article = models.ForeignKey(Article, on_delete=models.CASCADE)
```

| Call | Effect |
|---|---|
| `article.delete()` | Soft-deletes a live article and its comments |
| `article.delete()` again | Permanently deletes it |
| `article.hard_delete()` | Permanently deletes it, whether or not it is live |
| `article.undelete()` | Restores the article and everything deleted with it |
| `article.deleted = True`, then `save()` | The same as `delete()` |
| `Article.objects.all()` | Live rows |
| `Article.objects.all_with_deleted()` | Live and deleted rows |
| `Article.objects.deleted_set()` | Deleted rows |
| `Article.objects.filter(...).delete()` | Calls `delete()` on each row |
| `Article.objects.deleted_set().undelete()` | Restores each row |

To filter on deletion, use the `deleted_at` field, as in
`deleted_at__isnull=True`. `deleted` is a Python property and cannot be used in
a query.

### Custom managers

Inherit from `SoftDeleteManager`. Custom queryset methods are kept:

```python
class Article(SoftDeleteObject):
    objects = SoftDeleteManager.from_queryset(ArticleQuerySet)()
```

### Lookups by `pk`

`Model.objects.get(pk=...)` and `Model.objects.filter(pk=...)` include deleted
rows. Every other lookup, including `id=...`, excludes them. Set
`SOFTDELETE_PK_LOOKUP_INCLUDES_DELETED = False` to exclude them everywhere.

### One-to-one relations

With Django's `OneToOneField`, the reverse accessor returns a soft-deleted row.
Use `softdelete.fields.SoftDeleteOneToOneField` to raise `DoesNotExist`
instead. Switching an existing field needs no migration.

### Unique constraints

A deleted row still occupies its unique values. To let a live row reuse them:

```python
models.UniqueConstraint(
    fields=["slug"], condition=models.Q(deleted_at__isnull=True), name="unique_live_slug"
)
```

## How it works

Each delete creates a `ChangeSet` with one `SoftDeleteRecord` per affected
object. Undeleting any object in a changeset restores the whole changeset, then
removes it.

Relations follow their `on_delete` rule:

| Rule | On soft delete |
|---|---|
| `CASCADE` | Related `SoftDeleteObject` rows are soft-deleted. Rows of any other model are **permanently** deleted. |
| `SET_NULL`, `SET_DEFAULT`, `SET()` | The reference is changed. Undelete does not change it back. |
| `PROTECT`, `RESTRICT` | Raises if a live row holds the reference |
| `DO_NOTHING` | Nothing |

Rows reached through a `GenericRelation` are treated as `CASCADE`.
Many-to-many links are kept, so undelete brings the association back.

A single object's delete or undelete is atomic. A queryset's `delete()` commits
row by row; wrap it in `transaction.atomic()` for all or nothing.

`softdelete.signals` provides `pre_soft_delete`, `post_soft_delete`,
`pre_undelete` and `post_undelete`. Django's `pre_delete` and `post_delete` are
also sent on a soft delete.

## Admin and views

Use `SoftDeleteObjectAdmin` and `SoftDeleteObjectInline` from
`softdelete.admin`. Restoring needs one of: the `softdelete.can_undelete`
permission, the model's change permission, or the model's own `can_undelete`
permission, which exists when its `Meta` inherits `SoftDeleteObject.Meta`.

Include `softdelete.urls` for pages that list and restore changesets. They
require `softdelete.can_undelete`. `softdelete.models.assign_permissions(user)`
grants it. With `USE_SOFTDELETE_GROUP = True`, `create_group()` creates a
"Softdelete User" group that has it.

## Testing

    django-admin test softdelete --settings=softdelete.settings

Set `SOFTDELETE_TEST_POSTGRES=1` to run on PostgreSQL, using the standard `PG*`
variables. `tox` runs every supported version.
