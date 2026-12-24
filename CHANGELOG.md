# Changelog

## 0.12.0

Numbers refer to issues in
[scoursen/django-softdelete](https://github.com/scoursen/django-softdelete/issues).

### Data loss

- A failed cascade no longer falls back to deleting every row in the related
  table. The original error is raised. `SOFTDELETE_CASCADE_ALLOW_DELETE_ALL` is
  now ignored. (#38, #42)
- Deleting an object no longer permanently deletes generic relations that were
  already soft-deleted, or discards the changeset of an already deleted
  one-to-one child.
- Deleting through a stale instance no longer permanently deletes a row that has
  since been restored.
- `RESTRICT`, `SET_DEFAULT` and `SET()` are honoured. They were treated as
  `CASCADE`.
- Related soft-delete models with a plain default manager are soft-deleted. They
  were permanently deleted.
- `parent.children.deleted_set()` returns only that parent's rows. It returned
  every deleted row in the table.

### Deleting

- Deleting an object is atomic. A `ProtectedError` or any other failure leaves
  the database and the instance unchanged.
- Permanent deletes raise their errors. They were swallowed, leaving the row in
  place with its deletion record gone.
- Setting `deleted = True` and saving, which the admin checkbox does, cascades
  and creates a changeset.
- Relations with `related_name="+"`, and relations to multi-table children,
  cascade.
- Generic relations join the parent's changeset, so undelete restores them. (#90)
- Reverse one-to-one relations are handled when absent or already deleted. (#94)
- Concurrent deletes of one object share a changeset on databases with row locks.
- Deleting an unsaved object raises `ValueError`, and deleting a missing row no
  longer inserts it.
- `hard_delete()` removes the object's deletion records.
- `delete()` returns counts, as Django's does.
- Overrides of `delete()` that do not accept `changeset` work.

### Undeleting

- `undelete()` updates the instance. (#62)
- Undeleting a live row does nothing, and undeleting a deleted row without a
  changeset restores that row. Both raised `ObjectDoesNotExist`. (#74)
- A changeset containing rows that no longer exist can be restored.
- Undelete signals are sent once per object. The root object's were sent twice.
- Undeleting a single `SoftDeleteRecord` removes the record.

### Managers and databases

- Custom queryset methods survive on soft-delete managers.
- `queryset.all_with_deleted()` includes deleted rows.
- Deletes, records and signals use the object's database instead of `default`.
- Added `SOFTDELETE_PK_LOOKUP_INCLUDES_DELETED`. (#9)
- Added `SoftDeleteOneToOneField`, which hides a deleted child. (#41)

### Admin and views

- Delete, hard delete and undelete actions check permissions. Any user who could
  view the list could run them.
- Restoring from the admin requires permission on every affected model. (#105)
- The changeset undelete view is protected against CSRF.
- Inlines can add rows. They were always disabled. (#66)
- `SoftDeleteObjectAdminForm.save()` saves many-to-many data and works without
  the `deleted` field.
- The changeset page lists its objects, and pages render when an object is gone.
- `create_group()` works, and `assign_permissions()` grants only this app's
  permissions.
- `softdelete.urls` no longer adds admin and account routes during tests.

### Packaging

- The project builds from source, declares its dependencies and logs to the
  `softdelete` logger.
- Rewrote the documentation and test setup. (#48, #57, #81)
- Dropped South migrations and Django versions before 4.2.
