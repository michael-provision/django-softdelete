from django.db import models
from django.contrib import admin
from django.db.models import QuerySet

from softdelete.models import *
from softdelete.admin import *
from softdelete.fields import SoftDeleteOneToOneField
from softdelete.test_softdelete_app.exceptions import ModelDeletionException
from django.contrib.contenttypes.models import ContentType
try:
    from django.contrib.contenttypes.fields import GenericRelation, GenericForeignKey
except ImportError:
    from django.contrib.contenttypes.generic import GenericRelation, GenericForeignKey


class TestModelOne(SoftDeleteObject):
    extra_bool = models.BooleanField(default=False)

class TestGenericForeignKey(SoftDeleteObject):
    content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True)
    object_id = models.CharField(max_length=255, null=True)
    generic_relation = GenericForeignKey("content_type", "object_id")

class TestGenericRelation(SoftDeleteObject):
    generic_relations = GenericRelation("TestGenericForeignKey")


class TestModelTwoCascade(SoftDeleteObject):
    extra_int = models.IntegerField()
    tmo = models.ForeignKey(
        TestModelOne,
        on_delete=models.CASCADE,
        related_name='tmts'
    )


class TestModelTwoDoNothing(SoftDeleteObject):
    extra_int = models.IntegerField()
    tmo = models.ForeignKey(
        TestModelOne,
        on_delete=models.DO_NOTHING,
        related_name='tmdn'
    )


class TestModelTwoSetNull(SoftDeleteObject):
    extra_int = models.IntegerField()
    tmo = models.ForeignKey(
        TestModelOne,
        on_delete=models.SET_NULL,
        related_name='tmsn',
        null=True,
        blank=True
    )


class TestModelTwoSetNullOneToOne(SoftDeleteObject):
    extra_int = models.IntegerField()
    tmo = models.OneToOneField(
        TestModelOne,
        on_delete=models.SET_NULL,
        related_name='tmsno',
        null=True,
        blank=True
    )


class TestModelTwoProtectForeignKey(SoftDeleteObject):
    tmo = models.ForeignKey(
        TestModelOne,
        on_delete=models.PROTECT,
        related_name='protect_foreign_key',
        null=True,
        blank=True
    )


class TestModelTwoProtectOneToOne(SoftDeleteObject):
    tmo = models.OneToOneField(
        TestModelOne,
        on_delete=models.PROTECT,
        related_name='protect_one_to_one',
        null=True,
        blank=True
    )


class TestModelThree(SoftDeleteObject):
    tmos = models.ManyToManyField(TestModelOne, through='TestModelThrough')
    extra_int = models.IntegerField(blank=True, null=True)


class TestModelThrough(SoftDeleteObject):
    tmo1 = models.ForeignKey(
        TestModelOne,
        on_delete=models.CASCADE,
        related_name="left_side"
    )
    tmo3 = models.ForeignKey(
        TestModelThree,
        on_delete=models.CASCADE,
        related_name='right_side'
    )


class TestModelBaseO2OMale(SoftDeleteObject):
    name = models.CharField(max_length=16)


class TestModelO2OFemaleSetNull(SoftDeleteObject):
    name = models.CharField(max_length=16)
    link = models.OneToOneField(
        TestModelBaseO2OMale,
        related_name='one_to_one_set_null',
        on_delete=models.SET_NULL,
        null=True,
    )


class TestModelO2OFemaleCascade(SoftDeleteObject):
    name = models.CharField(max_length=16)
    link = models.OneToOneField(
        TestModelBaseO2OMale,
        related_name='one_to_one_cascade',
        on_delete=models.CASCADE,
    )


class TestModelO2OFemaleCascadeErrorOnDelete(models.Model):
    name = models.CharField(max_length=16)
    link = models.OneToOneField(
        TestModelBaseO2OMale,
        related_name='one_to_one_cascade_error_on_delete',
        on_delete=models.CASCADE,
    )

    def delete(self, using=None, keep_parents=False):
        raise ModelDeletionException("Preventing deletion!")


class TestModelO2OFemaleCascadeNoSD(models.Model):
    name = models.CharField(max_length=16)
    link = models.OneToOneField(
        TestModelBaseO2OMale,
        related_name='one_to_one_cascade_no_sd',
        on_delete=models.CASCADE
    )


admin.site.register(TestModelOne, SoftDeleteObjectAdmin)
admin.site.register(TestModelTwoCascade, SoftDeleteObjectAdmin)
admin.site.register(TestModelTwoSetNull, SoftDeleteObjectAdmin)
admin.site.register(TestModelTwoDoNothing, SoftDeleteObjectAdmin)

admin.site.register(TestModelThree, SoftDeleteObjectAdmin)
admin.site.register(TestModelThrough, SoftDeleteObjectAdmin)


class CustomQuerySet(QuerySet):
    def shouting(self):
        return self.filter(name__startswith="LOUD")


class Parent(SoftDeleteObject):
    name = models.CharField(max_length=32, default="")
    notes = GenericRelation("Note")


class Note(SoftDeleteObject):
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    target = GenericForeignKey("content_type", "object_id")


class Child(SoftDeleteObject):
    name = models.CharField(max_length=32, default="")
    parent = models.ForeignKey(Parent, on_delete=models.CASCADE, related_name="children")

    objects = SoftDeleteManager.from_queryset(CustomQuerySet)()


class HiddenChild(SoftDeleteObject):
    parent = models.ForeignKey(Parent, on_delete=models.CASCADE, related_name="+")


class PlainManagerChild(SoftDeleteObject):
    parent = models.ForeignKey(Parent, on_delete=models.CASCADE)

    objects = models.Manager()


class LegacyDeleteChild(SoftDeleteObject):
    parent = models.ForeignKey(Parent, on_delete=models.CASCADE)

    def delete(self, using=None, keep_parents=False):
        return super().delete(using=using, keep_parents=keep_parents)


class OnlyChild(SoftDeleteObject):
    parent = SoftDeleteOneToOneField(Parent, on_delete=models.CASCADE, related_name="only_child")


class StandardOnlyChild(SoftDeleteObject):
    parent = models.OneToOneField(
        Parent, on_delete=models.CASCADE, related_name="standard_only_child"
    )


class PlainOnlyChild(models.Model):
    parent = models.OneToOneField(Parent, on_delete=models.CASCADE)

    def delete(self, *args, **kwargs):
        if getattr(self, "refuse", True):
            raise ModelDeletionException("Preventing deletion!")
        return super().delete(*args, **kwargs)


def get_fallback_parent():
    return Parent.objects.get_or_create(name="fallback")[0]


class SetValueChild(SoftDeleteObject):
    parent = models.ForeignKey(Parent, on_delete=models.SET(get_fallback_parent))


class SetDefaultChild(SoftDeleteObject):
    parent = models.ForeignKey(Parent, on_delete=models.SET_DEFAULT, null=True, default=None)


class RestrictChild(SoftDeleteObject):
    parent = models.ForeignKey(Parent, on_delete=models.RESTRICT, related_name="restricting")
    sibling = models.ForeignKey(Child, on_delete=models.CASCADE, null=True)


class SpecialParent(Parent):
    extra = models.IntegerField(default=0)


class SpecialChild(SoftDeleteObject):
    special = models.ForeignKey(SpecialParent, on_delete=models.CASCADE)


class ParentAdmin(SoftDeleteObjectAdmin):
    pass


admin.site.register(Parent, ParentAdmin)
