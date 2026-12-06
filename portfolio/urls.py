from django.urls import path

from . import views_gallery as g
from . import views_immich

urlpatterns = [
    path('', g.gallery, name='portfolio_gallery'),
    path('albumy/', g.album_list, name='portfolio_albums'),
    path('albumy/kolejnosc/', g.reorder_albums, name='portfolio_reorder_albums'),
    path('album/<int:pk>/', g.album_detail, name='portfolio_album'),
    path('album/nowy/', g.album_form, name='add_album'),
    path('album/<int:pk>/edytuj/', g.album_form, name='edit_album'),
    path('album/<int:pk>/usun/', g.delete_album, name='delete_album'),
    path('album/<int:pk>/nowy-link/', g.album_new_link, name='portfolio_album_new_link'),
    path('album/<int:pk>/publiczny/', g.album_toggle_public, name='portfolio_album_toggle_public'),
    path('album/<int:pk>/synchronizuj/', views_immich.immich_sync_album, name='immich_sync_album'),
    path('dodaj/', g.add_photos, name='add_photo'),
    path('zdjecie/<int:pk>/edytuj/', g.edit_photo, name='edit_photo'),
    path('zdjecie/<int:pk>/usun/', g.delete_photo, name='delete_photo'),
    path('zdjecia/kolejnosc/', g.reorder_photos, name='update_photo_order'),
    path('zdjecia/zbiorczo/', g.bulk_action, name='portfolio_bulk'),
    path('os-czasu/', g.timeline, name='portfolio_timeline'),
    path('mapa/', g.photo_map, name='portfolio_map'),
    path('statystyki/', g.stats, name='portfolio_stats'),
    path('udostepnianie/', g.share_settings, name='portfolio_share'),
    path('immich/', views_immich.immich_albums, name='immich_albums'),
    path('immich/album/<str:album_id>/', views_immich.immich_album, name='immich_album'),
    path('immich/album/<str:album_id>/importuj/', views_immich.immich_import, name='immich_import'),
    path('immich/zdjecie/<str:asset_id>/<str:size>/', views_immich.immich_asset, name='immich_asset'),
]
