from django.urls import path

from . import views

urlpatterns = [
    path('', views.tree, name='genealogy_tree'),
    path('api/<int:pk>/', views.tree_api, name='genealogy_api'),
    path('szukaj/', views.person_search, name='genealogy_search'),
    path('osoba/<int:pk>/startowa/', views.set_home, name='genealogy_set_home'),
    path('osoby/', views.people, name='genealogy_people'),
    path('osoba/nowa/', views.person_create, name='genealogy_person_create'),
    path('osoba/<int:pk>/', views.person_detail, name='genealogy_person'),
    path('osoba/<int:pk>/edytuj/', views.person_edit, name='genealogy_person_edit'),
    path('osoba/<int:pk>/usun/', views.person_delete, name='genealogy_person_delete'),
    path('osoba/<int:pk>/dodaj/<str:relation>/', views.relative_add, name='genealogy_relative_add'),
    path('osoba/<int:person_pk>/wydarzenie/', views.event_edit, name='genealogy_event_add'),
    path('wydarzenie/<int:pk>/', views.event_edit, name='genealogy_event_edit'),
    path('osoba/<int:pk>/pliki/', views.media_add, name='genealogy_media_add'),
    path('plik/<int:pk>/usun/', views.media_delete, name='genealogy_media_delete'),
    path('plik/<int:pk>/portret/', views.media_portrait, name='genealogy_media_portrait'),
    path('zwiazek/<int:pk>/', views.family_edit, name='genealogy_family_edit'),
    path('dziecko/<int:pk>/odlacz/', views.child_unlink, name='genealogy_child_unlink'),
    path('mapa/', views.places_map, name='genealogy_map'),
    path('pokrewienstwo/', views.kinship_view, name='genealogy_kinship'),
    path('kontrola/', views.quality_view, name='genealogy_quality'),
    path('duplikaty/', views.duplicates_view, name='genealogy_duplicates'),
    path('duplikaty/akcja/', views.duplicates_action, name='genealogy_duplicates_action'),
    path('statystyki/', views.stats_view, name='genealogy_stats'),
    path('plakat/', views.poster_view, name='genealogy_poster'),
    path('plik/<int:pk>/osoby/', views.media_people, name='genealogy_media_people'),
    path('osoba/<int:pk>/immich/', views.immich_pick, name='genealogy_immich'),
    path('import/', views.import_view, name='genealogy_import'),
    path('eksport.ged', views.export_view, name='genealogy_export'),
    path('ustawienia/', views.settings_view, name='genealogy_settings'),
]

public_urlpatterns = [
    path('<str:token>/', views.public_tree, name='genealogy_public_tree'),
    path('<str:token>/api/<int:pk>/', views.public_api, name='genealogy_public_api'),
    path('<str:token>/osoba/<int:pk>/', views.public_person, name='genealogy_public_person'),
]
