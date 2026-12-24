from django.forms import ModelForm

from softdelete.models import ChangeSet


class ChangeSetForm(ModelForm):
    class Meta:
        model = ChangeSet
        exclude = ('content_type', 'object_id',)
