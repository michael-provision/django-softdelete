from django.forms import BooleanField, ModelForm

from softdelete.forms import ChangeSetForm
from softdelete.models import SoftDeleteObject, SoftDeleteRecord


class SoftDeleteObjectAdminForm(ModelForm):
    deleted = BooleanField(required=False)

    class Meta:
        model = SoftDeleteObject
        exclude = ('deleted_at',)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault('deleted', self.instance.deleted)

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data is None:
            cleaned_data = self.cleaned_data
        if 'undelete' in self.data:
            cleaned_data['deleted'] = False
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        if 'deleted' in self.cleaned_data:
            instance.deleted = self.cleaned_data['deleted']
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class ChangeSetAdminForm(ChangeSetForm):
    pass


class SoftDeleteRecordAdminForm(ModelForm):
    class Meta:
        model = SoftDeleteRecord
        exclude = ('content_type', 'object_id', 'changeset')
