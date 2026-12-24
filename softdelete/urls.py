from django.urls import re_path

from softdelete.views import ChangeSetDetail, ChangeSetList, ChangeSetUpdate

urlpatterns = [
    re_path(r'^changeset/(?P<changeset_pk>\d+?)/undelete/$',
        ChangeSetUpdate.as_view(),
        name="softdelete.changeset.undelete"),
    re_path(r'^changeset/(?P<changeset_pk>\d+?)/$',
        ChangeSetDetail.as_view(),
        name="softdelete.changeset.view"),
    re_path(r'^changeset/$',
        ChangeSetList.as_view(),
        name="softdelete.changeset.list"),
]
