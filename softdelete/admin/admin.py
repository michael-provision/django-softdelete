from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect

from softdelete.admin.forms import (
    ChangeSetAdminForm,
    SoftDeleteObjectAdminForm,
    SoftDeleteRecordAdminForm,
)
from softdelete.models import ChangeSet, SoftDeleteRecord, has_undelete_permission


class SoftDeleteObjectInline(admin.TabularInline):
    exclude = ('deleted_at',)

    def get_extra(self, request, obj=None, **kwargs):
        if obj is not None and obj.deleted:
            return 0
        return super().get_extra(request, obj, **kwargs)

    def get_max_num(self, request, obj=None, **kwargs):
        if obj is not None and obj.deleted:
            return 0
        return super().get_max_num(request, obj, **kwargs)

    def get_queryset(self, request):
        qs = self.model._default_manager.all_with_deleted()
        ordering = self.get_ordering(request) or ()
        if ordering:
            qs = qs.order_by(*ordering)
        return qs


class SoftDeleteObjectAdmin(admin.ModelAdmin):
    form = SoftDeleteObjectAdminForm
    actions = ['delete_selected', 'soft_undelete', 'hard_delete']

    def has_undelete_permission(self, request):
        return has_undelete_permission(request.user, self.model)

    @admin.action(description='Soft delete selected objects', permissions=['delete'])
    def delete_selected(self, request, queryset):
        queryset.filter(deleted_at__isnull=True).delete()

    @admin.action(description='Undelete selected objects', permissions=['undelete'])
    def soft_undelete(self, request, queryset):
        queryset.undelete()

    @admin.action(description='Hard delete selected objects', permissions=['delete'])
    def hard_delete(self, request, queryset):
        for obj in queryset:
            obj.hard_delete()

    def response_change(self, request, obj, *args, **kwargs):
        if 'undelete' in request.POST:
            return HttpResponseRedirect('../')
        return super().response_change(request, obj, *args, **kwargs)

    def get_queryset(self, request):
        manager = self.model._default_manager
        if hasattr(manager, 'all_with_deleted'):
            qs = manager.all_with_deleted()
        else:
            qs = manager.all()
        ordering = self.get_ordering(request) or ()
        if ordering:
            qs = qs.order_by(*ordering)
        return qs


class SoftDeleteRecordInline(admin.TabularInline):
    model = SoftDeleteRecord
    max_num = 0
    exclude = ('content_type', 'object_id',)
    readonly_fields = ('record',)


class UndeleteAdmin(admin.ModelAdmin):
    actions = ['soft_undelete']

    def get_restored_content_types(self, obj):
        """The content types of every object that undeleting ``obj`` restores."""
        return {obj.content_type}

    def can_undelete(self, request, obj):
        return all(
            model is None or has_undelete_permission(request.user, model)
            for model in (
                content_type.model_class()
                for content_type in self.get_restored_content_types(obj)
            )
        )

    @admin.action(description='Undelete selected objects', permissions=['change'])
    def soft_undelete(self, request, queryset):
        selected = list(queryset)
        if not all(self.can_undelete(request, obj) for obj in selected):
            self.message_user(
                request,
                'You do not have permission to undelete all of the selected objects.',
                messages.ERROR,
            )
            return
        for obj in selected:
            obj.undelete()

    def save_model(self, request, obj, form, change):
        if 'undelete' in request.POST and not self.can_undelete(request, obj):
            raise PermissionDenied
        super().save_model(request, obj, form, change)

    def response_change(self, request, obj, *args, **kwargs):
        if 'undelete' in request.POST:
            obj.undelete()
            return HttpResponseRedirect('../../')
        return super().response_change(request, obj, *args, **kwargs)

    def has_add_permission(self, *args, **kwargs):
        return False

    def has_delete_permission(self, *args, **kwargs):
        return False


class SoftDeleteRecordAdmin(UndeleteAdmin):
    form = SoftDeleteRecordAdminForm


class ChangeSetAdmin(UndeleteAdmin):
    form = ChangeSetAdminForm
    inlines = (SoftDeleteRecordInline,)

    def get_restored_content_types(self, obj):
        records = obj.soft_delete_records.select_related('content_type')
        return {obj.content_type, *(record.content_type for record in records)}


admin.site.register(SoftDeleteRecord, SoftDeleteRecordAdmin)
admin.site.register(ChangeSet, ChangeSetAdmin)
