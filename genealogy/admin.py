from django.contrib import admin

from .models import ChildLink, Event, Family, Media, Person, Place, TreeSettings


class EventInline(admin.TabularInline):
    model = Event
    extra = 0


class MediaInline(admin.TabularInline):
    model = Media
    extra = 0


class ChildInline(admin.TabularInline):
    model = ChildLink
    extra = 0
    autocomplete_fields = ['child']


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ['full_name', 'birth_date', 'death_date', 'is_living', 'sex']
    list_filter = ['sex', 'is_living']
    search_fields = ['given_names', 'surname', 'birth_surname', 'gedcom_id']
    inlines = [EventInline, MediaInline]


@admin.register(Family)
class FamilyAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'marriage_date', 'divorced']
    autocomplete_fields = ['partner1', 'partner2']
    inlines = [ChildInline]


@admin.register(Place)
class PlaceAdmin(admin.ModelAdmin):
    list_display = ['name', 'lat', 'lon']
    search_fields = ['name']


admin.site.register(TreeSettings)
