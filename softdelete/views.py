from django.contrib.auth.decorators import permission_required
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.generic import DetailView, ListView, UpdateView

from softdelete.forms import ChangeSetForm
from softdelete.models import ChangeSet


class ProtectedView:
    @method_decorator(permission_required('softdelete.can_undelete'))
    def dispatch(self, *args, **kwargs):
        return super().dispatch(*args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['request'] = self.request
        return context


class ChangeSetList(ProtectedView, ListView):
    model = ChangeSet


class ChangeSetDetail(ProtectedView, DetailView):
    model = ChangeSet

    def get_object(self):
        return get_object_or_404(ChangeSet, pk=self.kwargs['changeset_pk'])


class ChangeSetUpdate(ProtectedView, UpdateView):
    model = ChangeSet
    form_class = ChangeSetForm

    def get_object(self):
        return get_object_or_404(ChangeSet, pk=self.kwargs['changeset_pk'])

    def get_success_url(self):
        return reverse('softdelete.changeset.list')

    def post(self, request, *args, **kwargs):
        if request.POST.get('action') != 'Undelete':
            return HttpResponseRedirect(reverse('softdelete.changeset.view',
                                                args=(kwargs['changeset_pk'],)))
        self.get_object().undelete()
        return HttpResponseRedirect(self.get_success_url())
