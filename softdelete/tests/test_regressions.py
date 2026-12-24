import logging
import threading
from io import StringIO
from unittest import skipIf

import django
from django.conf import settings
from django.contrib.admin.sites import site
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.db import connection, models, transaction
from django.test import (
    Client,
    RequestFactory,
    TestCase,
    TransactionTestCase,
    override_settings,
    skipUnlessDBFeature,
)
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from softdelete.admin import SoftDeleteObjectAdminForm, SoftDeleteObjectInline
from softdelete.models import (
    ChangeSet,
    SoftDeleteRecord,
    assign_permissions,
    create_group,
)
from softdelete.signals import post_soft_delete, post_undelete
from softdelete.test_softdelete_app.exceptions import ModelDeletionException
from softdelete.test_softdelete_app.models import (
    Child,
    HiddenChild,
    LegacyDeleteChild,
    Note,
    OnlyChild,
    Parent,
    PlainManagerChild,
    PlainOnlyChild,
    RestrictChild,
    SetDefaultChild,
    SetValueChild,
    SpecialChild,
    SpecialParent,
    StandardOnlyChild,
    TestModelTwoProtectForeignKey,
    TestModelOne,
)


def is_live(instance):
    return type(instance)._base_manager.filter(
        pk=instance.pk, deleted_at__isnull=True
    ).exists()


def is_stored(instance):
    return type(instance)._base_manager.filter(pk=instance.pk).exists()


def get_row(instance):
    return type(instance)._base_manager.get(pk=instance.pk)


class CascadeTest(TestCase):
    def setUp(self):
        self.parent = Parent.objects.create(name="parent")
        self.other = Parent.objects.create(name="other")

    def test_generic_relation_joins_the_parent_changeset(self):
        note = Note.objects.create(target=self.parent)
        self.parent.delete()
        self.assertFalse(is_live(note))
        self.assertEqual(ChangeSet.objects.count(), 1)
        get_row(self.parent).undelete()
        self.assertTrue(is_live(note))

    def test_already_deleted_generic_relation_is_not_hard_deleted(self):
        note = Note.objects.create(target=self.parent)
        note.delete()
        self.parent.delete()
        self.assertTrue(is_stored(note))
        get_row(self.parent).undelete()
        self.assertFalse(is_live(note))

    def test_already_deleted_one_to_one_is_not_hard_deleted(self):
        child = StandardOnlyChild.objects.create(parent=self.parent)
        child.delete()
        Parent.objects.get(pk=self.parent.pk).delete()
        self.assertTrue(is_stored(child))
        self.assertEqual(ChangeSet.objects.count(), 2)
        get_row(child).undelete()
        self.assertTrue(is_live(child))
        self.assertFalse(is_live(self.parent))

    def test_child_deleted_first_stays_deleted_when_parent_is_restored(self):
        first = Child.objects.create(parent=self.parent)
        second = Child.objects.create(parent=self.parent)
        first.delete()
        self.parent.delete()
        get_row(self.parent).undelete()
        self.assertFalse(is_live(first))
        self.assertTrue(is_live(second))

    def test_hidden_relations_cascade(self):
        child = HiddenChild.objects.create(parent=self.parent)
        self.parent.delete()
        self.assertFalse(is_live(child))
        get_row(self.parent).undelete()
        self.assertTrue(is_live(child))

    def test_child_with_plain_manager_is_soft_deleted(self):
        child = PlainManagerChild.objects.create(parent=self.parent)
        self.parent.delete()
        self.assertTrue(is_stored(child))
        self.assertFalse(is_live(child))
        get_row(self.parent).undelete()
        self.assertTrue(is_live(child))

    def test_child_delete_override_without_changeset_argument(self):
        child = LegacyDeleteChild.objects.create(parent=self.parent)
        self.parent.delete()
        self.assertFalse(is_live(child))
        self.assertEqual(ChangeSet.objects.count(), 1)
        get_row(self.parent).undelete()
        self.assertTrue(is_live(child))

    def test_failed_cascade_never_touches_unrelated_rows(self):
        PlainOnlyChild.objects.create(parent=self.parent)
        unrelated = PlainOnlyChild.objects.create(parent=self.other)
        with self.assertRaises(ModelDeletionException), transaction.atomic():
            self.parent.delete()
        self.assertTrue(PlainOnlyChild.objects.filter(pk=unrelated.pk).exists())
        self.assertEqual(PlainOnlyChild.objects.count(), 2)

    def test_failed_delete_leaves_nothing_behind(self):
        child = Child.objects.create(parent=self.parent)
        PlainOnlyChild.objects.create(parent=self.parent)
        with self.assertRaises(ModelDeletionException):
            self.parent.delete()
        self.assertFalse(self.parent.deleted)
        self.assertTrue(is_live(self.parent))
        self.assertTrue(is_live(child))
        self.assertEqual(ChangeSet.objects.count(), 0)

    def test_protected_delete_leaves_the_row_live(self):
        protected = TestModelOne.objects.create()
        TestModelTwoProtectForeignKey.objects.create(tmo=protected)
        with self.assertRaises(models.ProtectedError):
            protected.delete()
        self.assertFalse(protected.deleted)
        self.assertTrue(is_live(protected))
        self.assertEqual(ChangeSet.objects.count(), 0)

    def test_soft_deleted_rows_do_not_protect(self):
        protected = TestModelOne.objects.create()
        TestModelTwoProtectForeignKey.objects.create(tmo=protected).delete()
        protected.delete()
        self.assertFalse(is_live(protected))

    def test_restrict_raises(self):
        RestrictChild.objects.create(parent=self.parent)
        with self.assertRaises(models.RestrictedError):
            self.parent.delete()
        self.assertTrue(is_live(self.parent))
        self.assertFalse(self.parent.deleted)

    def test_restrict_allows_rows_deleted_by_the_same_cascade(self):
        sibling = Child.objects.create(parent=self.parent)
        child = RestrictChild.objects.create(parent=self.parent, sibling=sibling)
        self.parent.delete()
        self.assertFalse(is_live(self.parent))
        self.assertFalse(is_live(child))

    def test_set_updates_instead_of_deleting(self):
        child = SetValueChild.objects.create(parent=self.parent)
        self.parent.delete()
        self.assertTrue(is_live(child))
        self.assertEqual(get_row(child).parent.name, "fallback")

    def test_set_default_updates_instead_of_deleting(self):
        child = SetDefaultChild.objects.create(parent=self.parent)
        self.parent.delete()
        self.assertTrue(is_live(child))
        self.assertIsNone(get_row(child).parent_id)

    def test_multi_table_child_relations_cascade(self):
        special = SpecialParent.objects.create(name="special")
        child = SpecialChild.objects.create(special=special)
        Parent.objects.get(pk=special.pk).delete()
        self.assertFalse(is_live(special))
        self.assertFalse(is_live(child))
        get_row(Parent(pk=special.pk)).undelete()
        self.assertTrue(is_live(special))
        self.assertTrue(is_live(child))

    def test_deleting_a_multi_table_child(self):
        special = SpecialParent.objects.create(name="special")
        child = SpecialChild.objects.create(special=special)
        special.delete()
        self.assertFalse(is_live(child))
        get_row(special).undelete()
        self.assertTrue(is_live(special))
        self.assertTrue(is_live(child))


class HardDeleteTest(TestCase):
    def setUp(self):
        self.parent = Parent.objects.create(name="parent")

    def test_errors_are_not_swallowed(self):
        protected = TestModelOne.objects.create()
        protector = TestModelTwoProtectForeignKey.objects.create()
        protected.delete()
        TestModelTwoProtectForeignKey.objects.filter(id=protector.pk).update(tmo=protected)
        with self.assertRaises(models.ProtectedError):
            protected.delete()
        self.assertTrue(is_stored(protected))
        self.assertEqual(SoftDeleteRecord.objects.count(), 1)

    def test_second_queryset_delete_with_changeset_hard_deletes(self):
        self.parent.delete()
        Parent.objects.deleted_set().delete(changeset=ChangeSet.objects.get())
        self.assertFalse(is_stored(self.parent))

    def test_hard_delete_clears_its_records(self):
        self.parent.delete()
        self.parent.hard_delete()
        self.assertEqual(ChangeSet.objects.count(), 0)
        self.assertEqual(SoftDeleteRecord.objects.count(), 0)

    def test_restore_survives_a_hard_deleted_member(self):
        child = Child.objects.create(parent=self.parent)
        other = Child.objects.create(parent=self.parent)
        self.parent.delete()
        Child.objects.deleted_set().filter(id=child.pk)._raw_delete("default")
        get_row(self.parent).undelete()
        self.assertTrue(is_live(self.parent))
        self.assertTrue(is_live(other))
        self.assertEqual(ChangeSet.objects.count(), 0)

    def test_stale_deleted_instance_does_not_hard_delete_a_live_row(self):
        self.parent.delete()
        get_row(self.parent).undelete()
        self.assertTrue(self.parent.deleted)
        self.parent.delete()
        self.assertTrue(is_stored(self.parent))
        self.assertFalse(is_live(self.parent))

    def test_unsaved_instance_cannot_be_deleted(self):
        with self.assertRaises(ValueError):
            Parent().delete()
        self.assertEqual(Parent.objects.all_with_deleted().count(), 1)

    def test_delete_does_not_resurrect_a_missing_row(self):
        stale = Parent.objects.get(pk=self.parent.pk)
        self.parent.hard_delete()
        stale.delete()
        self.assertFalse(is_stored(stale))

    def test_delete_returns_counts(self):
        Child.objects.create(parent=self.parent)
        total, per_model = self.parent.delete()
        self.assertEqual(total, 2)
        self.assertEqual(
            per_model, {"test_softdelete_app.Parent": 1, "test_softdelete_app.Child": 1}
        )
        self.assertEqual(Parent.objects.none().delete(), (0, {}))


class DeletedFlagTest(TestCase):
    def setUp(self):
        self.parent = Parent.objects.create(name="parent")
        self.child = Child.objects.create(parent=self.parent)

    def test_setting_deleted_soft_deletes_with_cascade(self):
        self.parent.deleted = True
        self.parent.name = "renamed"
        self.parent.save()
        self.assertFalse(is_live(self.parent))
        self.assertFalse(is_live(self.child))
        self.assertEqual(get_row(self.parent).name, "renamed")
        self.assertEqual(ChangeSet.objects.count(), 1)

    def test_clearing_deleted_restores_the_changeset(self):
        self.parent.delete()
        self.parent.deleted = False
        self.parent.name = "renamed"
        self.parent.save()
        self.assertTrue(is_live(self.parent))
        self.assertTrue(is_live(self.child))
        self.assertEqual(get_row(self.parent).name, "renamed")
        self.assertFalse(self.parent.deleted)

    def test_toggling_back_is_a_no_op(self):
        self.parent.deleted = True
        self.parent.deleted = False
        self.parent.save()
        self.assertTrue(is_live(self.parent))
        self.assertEqual(ChangeSet.objects.count(), 0)

    @skipIf(django.VERSION >= (5, 1), "Django 5.1 deprecated positional arguments")
    def test_save_accepts_positional_arguments(self):
        parent = Parent(name="positional")
        parent.save(True)
        self.assertTrue(is_live(parent))


class UndeleteTest(TestCase):
    def setUp(self):
        self.parent = Parent.objects.create(name="parent")
        self.child = Child.objects.create(parent=self.parent)

    def test_undelete_updates_the_instance(self):
        self.parent.delete()
        self.parent.undelete()
        self.assertFalse(self.parent.deleted)
        self.parent.save()
        self.assertTrue(is_live(self.parent))

    def test_undelete_of_a_row_already_restored(self):
        child = Child.objects.get(pk=self.child.pk)
        self.parent.delete()
        child = get_row(child)
        self.parent.undelete()
        child.undelete()
        self.assertFalse(child.deleted)

    def test_undelete_without_a_changeset_restores_the_row(self):
        Parent.objects.filter(id=self.parent.pk).update(deleted_at="2020-01-01T00:00Z")
        get_row(self.parent).undelete()
        self.assertTrue(is_live(self.parent))

    def test_signals_fire_once_per_row(self):
        restored = []

        def receiver(sender, instance, **kwargs):
            restored.append((sender, instance.pk))

        self.parent.delete()
        post_undelete.connect(receiver)
        self.addCleanup(post_undelete.disconnect, receiver)
        self.parent.undelete()
        self.assertEqual(
            restored, [(Parent, self.parent.pk), (Child, self.child.pk)]
        )

    def test_record_undelete_removes_the_record(self):
        self.child.delete()
        SoftDeleteRecord.objects.get().undelete()
        self.assertTrue(is_live(self.child))
        self.assertEqual(SoftDeleteRecord.objects.count(), 0)
        self.assertEqual(ChangeSet.objects.count(), 0)

    def test_record_of_a_missing_row_can_be_rendered(self):
        self.child.delete()
        Child.objects.deleted_set()._raw_delete("default")
        self.assertIn("SoftDeleteRecord", str(SoftDeleteRecord.objects.get()))
        self.assertIn("Changeset", str(ChangeSet.objects.get()))

    def test_refresh_from_db_on_a_deleted_row(self):
        stale = Child.objects.get(pk=self.child.pk)
        self.parent.delete()
        stale.refresh_from_db()
        self.assertTrue(stale.deleted)


class ManagerTest(TestCase):
    def setUp(self):
        self.parent = Parent.objects.create(name="parent")
        self.other = Parent.objects.create(name="other")
        self.child = Child.objects.create(parent=self.parent, name="LOUD")
        self.other_child = Child.objects.create(parent=self.other, name="LOUD")

    def test_related_deleted_set_is_scoped_to_the_parent(self):
        self.child.delete()
        self.other_child.delete()
        self.assertEqual(list(self.parent.children.deleted_set()), [self.child])
        self.assertEqual(list(self.parent.children.all_with_deleted()), [self.child])

    def test_custom_queryset_methods_survive(self):
        self.assertEqual(Child.objects.all().shouting().count(), 2)
        self.assertEqual(Child.objects.filter(name="LOUD").shouting().count(), 2)
        self.assertEqual(Child.objects.all_with_deleted().shouting().count(), 2)
        self.assertEqual(self.parent.children.all().shouting().count(), 1)
        self.child.delete()
        self.assertEqual(Child.objects.deleted_set().shouting().count(), 1)

    def test_custom_queryset_delete_is_soft(self):
        Child.objects.shouting().delete()
        self.assertTrue(is_stored(self.child))
        self.assertFalse(is_live(self.child))

    def test_queryset_all_with_deleted_includes_deleted_rows(self):
        self.child.delete()
        queryset = Child.objects.filter(name="LOUD")
        self.assertEqual(queryset.count(), 1)
        self.assertEqual(queryset.all_with_deleted().count(), 2)
        self.assertEqual(queryset.count(), 1)

    def test_queryset_all_with_deleted_keeps_other_conditions(self):
        self.child.delete()
        self.parent.delete()
        queryset = Child.objects.filter(parent__deleted_at__isnull=True, name="LOUD")
        self.assertEqual(list(queryset.all_with_deleted()), [self.other_child])

    def test_queryset_all_with_deleted_on_multi_table_model(self):
        special = SpecialParent.objects.create(name="special")
        special.delete()
        self.assertEqual(SpecialParent.objects.filter(name="special").count(), 0)
        self.assertEqual(
            SpecialParent.objects.filter(name="special").all_with_deleted().count(), 1
        )

    def test_pk_lookup_includes_deleted_by_default(self):
        self.child.delete()
        self.assertEqual(Child.objects.get(pk=self.child.pk), self.child)
        self.assertEqual(Child.objects.filter(pk=self.child.pk).count(), 1)

    @override_settings(SOFTDELETE_PK_LOOKUP_INCLUDES_DELETED=False)
    def test_pk_lookup_can_exclude_deleted(self):
        self.child.delete()
        with self.assertRaises(Child.DoesNotExist):
            Child.objects.get(pk=self.child.pk)
        self.assertEqual(Child.objects.filter(pk=self.child.pk).count(), 0)

    def test_soft_delete_one_to_one_hides_deleted_child(self):
        child = OnlyChild.objects.create(parent=self.parent)
        self.assertEqual(self.parent.only_child, child)
        child.delete()
        for parent in (
            self.parent,
            Parent.objects.get(id=self.parent.pk),
            Parent.objects.select_related("only_child").get(id=self.parent.pk),
            Parent.objects.prefetch_related("only_child").get(id=self.parent.pk),
        ):
            with self.assertRaises(OnlyChild.DoesNotExist):
                parent.only_child

    def test_soft_delete_one_to_one_needs_no_migration(self):
        field = OnlyChild._meta.get_field("parent")
        self.assertEqual(field.deconstruct()[1], "django.db.models.OneToOneField")


class MultipleDatabaseTest(TestCase):
    databases = {"default", "other"}

    def test_delete_and_restore_stay_on_the_instance_database(self):
        parent = Parent.objects.using("other").create(name="parent")
        child = Child.objects.using("other").create(parent=parent)
        seen = []

        def receiver(sender, using, **kwargs):
            seen.append(using)

        post_soft_delete.connect(receiver)
        self.addCleanup(post_soft_delete.disconnect, receiver)
        parent.delete()
        self.assertEqual(seen, ["other", "other"])
        self.assertEqual(ChangeSet.objects.using("other").count(), 1)
        self.assertEqual(ChangeSet.objects.using("default").count(), 0)
        self.assertEqual(Child.objects.using("other").count(), 0)
        self.assertEqual(parent.children.all_with_deleted().count(), 1)
        parent.undelete()
        self.assertEqual(Child.objects.using("other").get(), child)

    def test_queryset_delete_and_undelete_on_another_database(self):
        Parent.objects.using("other").create(name="parent")
        Parent.objects.using("other").all().delete()
        self.assertEqual(Parent.objects.using("other").count(), 0)
        Parent.objects.db_manager("other").deleted_set().undelete()
        self.assertEqual(Parent.objects.using("other").count(), 1)


class ConcurrentDeleteTest(TransactionTestCase):
    def delete_in_thread(self, pk, barrier):
        try:
            parent = Parent.objects.get(pk=pk)
            barrier.wait(timeout=10)
            parent.delete()
        finally:
            connection.close()

    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_deletes_share_one_changeset(self):
        for _ in range(10):
            parent = Parent.objects.create(name="parent")
            Child.objects.create(parent=parent)
            barrier = threading.Barrier(4)
            threads = [
                threading.Thread(target=self.delete_in_thread, args=(parent.pk, barrier))
                for _ in range(4)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
            self.assertEqual(ChangeSet.objects.count(), 1)
            self.assertEqual(SoftDeleteRecord.objects.count(), 2)
            get_row(parent).undelete()
            self.assertEqual(Child.objects.filter(parent=parent).count(), 1)


class PermissionTest(TestCase):
    @override_settings(USE_SOFTDELETE_GROUP=True)
    def test_group_is_created_with_permissions(self):
        group = create_group()
        self.assertTrue(group.permissions.filter(codename="can_undelete").exists())

    def test_only_softdelete_permissions_are_granted(self):
        user = User.objects.create_user("user")
        assign_permissions(user)
        self.assertEqual(
            set(user.user_permissions.values_list("content_type__app_label", flat=True)),
            {"softdelete"},
        )
        self.assertTrue(User.objects.get(pk=user.pk).has_perm("softdelete.can_undelete"))


class AdminRegressionTest(TestCase):
    def setUp(self):
        self.parent = Parent.objects.create(name="parent")
        self.child = Child.objects.create(parent=self.parent)
        self.user = User.objects.create_user("staff", password="x", is_staff=True)
        self.client.force_login(self.user)
        self.list_url = reverse("admin:test_softdelete_app_parent_changelist")

    def grant(self, model, *codenames):
        for codename in codenames:
            self.user.user_permissions.add(
                Permission.objects.get(
                    content_type=ContentType.objects.get_for_model(model), codename=codename
                )
            )

    def run_action(self, action):
        return self.client.post(
            self.list_url, {"action": action, "_selected_action": [self.parent.pk]}
        )

    def test_view_only_user_cannot_run_actions(self):
        self.grant(Parent, "view_parent")
        for action in ("delete_selected", "hard_delete"):
            self.run_action(action)
            self.assertTrue(is_live(self.parent), action)
        self.parent.delete()
        self.run_action("soft_undelete")
        self.assertFalse(is_live(self.parent))

    def test_permitted_user_can_run_actions(self):
        self.grant(Parent, "view_parent", "change_parent", "delete_parent")
        self.run_action("delete_selected")
        self.assertFalse(is_live(self.parent))
        self.run_action("soft_undelete")
        self.assertTrue(is_live(self.parent))
        self.run_action("hard_delete")
        self.assertFalse(is_stored(self.parent))

    def test_changeset_undelete_needs_permission_on_the_model(self):
        self.parent.delete()
        self.grant(ChangeSet, "view_changeset", "change_changeset")
        url = reverse("admin:softdelete_changeset_changelist")
        data = {"action": "soft_undelete", "_selected_action": [ChangeSet.objects.get().pk]}
        self.client.post(url, data)
        self.assertFalse(is_live(self.parent))
        self.grant(Parent, "change_parent")
        self.client.post(url, data)
        self.assertFalse(is_live(self.parent))
        self.grant(Child, "change_child")
        self.client.post(url, data)
        self.assertTrue(is_live(self.parent))

    def test_changeset_undelete_button_needs_permission_on_the_model(self):
        self.parent.delete()
        self.grant(ChangeSet, "view_changeset", "change_changeset")
        url = reverse("admin:softdelete_changeset_change", args=(ChangeSet.objects.get().pk,))
        data = {
            "created_date_0": "2020-01-01",
            "created_date_1": "00:00:00",
            "soft_delete_records-TOTAL_FORMS": "0",
            "soft_delete_records-INITIAL_FORMS": "0",
            "undelete": "1",
        }
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertFalse(is_live(self.parent))
        self.grant(Parent, "change_parent")
        self.grant(Child, "change_child")
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertTrue(is_live(self.parent))

    def test_checkbox_soft_deletes_and_restores(self):
        self.grant(Parent, "view_parent", "change_parent")
        url = reverse("admin:test_softdelete_app_parent_change", args=(self.parent.pk,))
        self.client.post(url, {"name": "renamed", "deleted": "on"})
        self.assertFalse(is_live(self.parent))
        self.assertFalse(is_live(self.child))
        self.assertTrue(is_stored(self.parent))
        self.client.post(url, {"name": "renamed again"})
        self.assertTrue(is_live(self.parent))
        self.assertTrue(is_live(self.child))
        self.assertEqual(get_row(self.parent).name, "renamed again")

    def test_view_only_change_page_renders(self):
        self.grant(Parent, "view_parent")
        url = reverse("admin:test_softdelete_app_parent_change", args=(self.parent.pk,))
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_inline_allows_adding_rows_unless_the_parent_is_deleted(self):
        class ChildInline(SoftDeleteObjectInline):
            model = Child

        request = RequestFactory().get("/")
        request.user = User.objects.create_superuser("root")
        inline = ChildInline(Parent, site)
        self.assertEqual(inline.get_formset(request, self.parent).extra, 3)
        self.assertEqual(inline.get_formset(request, None).extra, 3)
        self.parent.delete()
        formset = inline.get_formset(request, self.parent)
        self.assertEqual((formset.extra, formset.max_num), (0, 0))

    def test_form_without_the_deleted_field(self):
        class NameForm(SoftDeleteObjectAdminForm):
            deleted = None

            class Meta:
                model = Parent
                fields = ("name",)

        form = NameForm({"name": "renamed"}, instance=self.parent)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertEqual(get_row(self.parent).name, "renamed")

    def test_system_checks_pass(self):
        with self.settings(SILENCED_SYSTEM_CHECKS=[]):
            call_command("check", stdout=StringIO(), stderr=StringIO())


class ViewRegressionTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("user", password="x")
        assign_permissions(self.user)
        self.parent = Parent.objects.create(name="a recognisable name")
        self.parent.delete()
        self.changeset = ChangeSet.objects.get()

    def test_undelete_is_csrf_protected(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = reverse("softdelete.changeset.undelete", args=(self.changeset.pk,))
        self.assertEqual(client.post(url, {"action": "Undelete"}).status_code, 403)
        page = client.get(reverse("softdelete.changeset.view", args=(self.changeset.pk,)))
        self.assertContains(page, "csrfmiddlewaretoken")
        response = client.post(
            url,
            {
                "action": "Undelete",
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(is_live(self.parent))

    def test_detail_lists_the_records(self):
        self.client.force_login(self.user)
        page = self.client.get(
            reverse("softdelete.changeset.view", args=(self.changeset.pk,))
        )
        self.assertContains(page, "Parent object (%s)" % self.parent.pk)


class PackagingTest(TestCase):
    @skipIf(getattr(settings, "MIGRATION_MODULES", {}), "migrations are disabled")
    def test_no_missing_migrations(self):
        call_command("makemigrations", "softdelete", check=True, dry_run=True, stdout=StringIO())

    def test_root_logger_is_untouched(self):
        handlers = list(logging.getLogger().handlers)
        with self.assertLogs("softdelete", level="DEBUG"):
            Parent.objects.create().delete()
        self.assertEqual(logging.getLogger().handlers, handlers)

    def test_query_count_does_not_grow_for_leaf_rows(self):
        leaf = Child.objects.create(parent=Parent.objects.create())
        ContentType.objects.get_for_model(Child)
        with CaptureQueriesContext(connection) as queries:
            leaf.delete()
        self.assertLessEqual(len(queries), 14)
