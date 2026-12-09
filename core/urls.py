"""
URL configuration for core project.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from portfolio import views as portfolio_views
from portfolio import views_cv
from core import views_pwa
from portfolio import views_gallery as portfolio_gallery_views
from genealogy.urls import public_urlpatterns as genealogy_public

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', portfolio_views.home_view, name='home'),
    # --- Moje CV ---
    path('cv/', views_cv.cv_view, name='cv_view'),
    path('cv/profil/zapisz/', views_cv.cv_profile_update, name='cv_profile_update'),
    path('cv/doswiadczenie/zapisz/', views_cv.cv_experience_save, name='cv_experience_add'),
    path('cv/doswiadczenie/<int:pk>/zapisz/', views_cv.cv_experience_save, name='cv_experience_edit'),
    path('cv/edukacja/zapisz/', views_cv.cv_education_save, name='cv_education_add'),
    path('cv/edukacja/<int:pk>/zapisz/', views_cv.cv_education_save, name='cv_education_edit'),
    path('cv/projekt/zapisz/', views_cv.cv_project_save, name='cv_project_add'),
    path('cv/projekt/<int:pk>/zapisz/', views_cv.cv_project_save, name='cv_project_edit'),
    path('cv/certyfikat/zapisz/', views_cv.cv_certificate_save, name='cv_certificate_add'),
    path('cv/certyfikat/<int:pk>/zapisz/', views_cv.cv_certificate_save, name='cv_certificate_edit'),
    path('cv/umiejetnosc/zapisz/', views_cv.cv_skill_save, name='cv_skill_add'),
    path('cv/umiejetnosc/<int:pk>/zapisz/', views_cv.cv_skill_save, name='cv_skill_edit'),
    path('cv/jezyk/zapisz/', views_cv.cv_language_save, name='cv_language_add'),
    path('cv/jezyk/<int:pk>/zapisz/', views_cv.cv_language_save, name='cv_language_edit'),
    path('cv/hobby/zapisz/', views_cv.cv_hobby_save, name='cv_hobby_add'),
    path('cv/hobby/<int:pk>/zapisz/', views_cv.cv_hobby_save, name='cv_hobby_edit'),
    path('cv/<str:kind>/<int:pk>/usun/', views_cv.cv_item_delete, name='cv_item_delete'),
    path('cv/kolejnosc/', views_cv.cv_reorder, name='cv_reorder'),
    path('cv/pdf/', views_cv.cv_pdf, name='cv_pdf'),
    path('cv/wersje/zapisz/', views_cv.cv_version_save, name='cv_version_add'),
    path('cv/wersje/<int:pk>/zapisz/', views_cv.cv_version_save, name='cv_version_edit'),
    path('cv/wersje/<int:pk>/usun/', views_cv.cv_version_delete, name='cv_version_delete'),
    path('cv/wersje/<int:pk>/nowy-link/', views_cv.cv_version_new_link, name='cv_version_new_link'),
    path('cv/wersje/<int:pk>/pdf/', views_cv.cv_pdf, name='cv_version_pdf'),
    # Publiczny podgląd (bez logowania — tajny klucz w adresie)
    path('cv/p/<str:token>/', views_cv.cv_public, name='cv_public'),
    path('cv/p/<str:token>/pdf/', views_cv.cv_public_pdf, name='cv_public_pdf'),
    path('galeria/', include('portfolio.urls')),
    # Aplikacja na telefon (PWA) — dostępne bez logowania, bo przeglądarka pobiera je bez ciasteczek
    path('manifest.webmanifest', views_pwa.manifest, name='pwa_manifest'),
    path('sw.js', views_pwa.service_worker, name='pwa_sw'),
    path('offline/', views_pwa.offline, name='offline'),
    # Publiczne portfolio (bez logowania — tajny klucz w adresie; prywatne albumy zwracają 404)
    path('portfolio/s/<str:token>/', portfolio_gallery_views.public_site, name='portfolio_public_site'),
    path('portfolio/a/<str:token>/', portfolio_gallery_views.public_album, name='portfolio_public_album'),
    path('portfolio/r/<int:pk>/<int:width>.webp', portfolio_gallery_views.photo_rendition, name='photo_rendition'),
    path('logowanie/', portfolio_views.login_view, name='login'),
    path('logowanie/kod/', portfolio_views.login_code_view, name='login_code'),
    path('konto/bezpieczenstwo/', portfolio_views.security_view, name='security'),
    path('wyloguj/', portfolio_views.logout_view, name='logout'),
    path('uzytkownicy/', portfolio_views.user_list_view, name='user_list'),
    path('uzytkownicy/dodaj/', portfolio_views.user_create_view, name='user_create'),
    path('uzytkownicy/<int:pk>/usun/', portfolio_views.user_delete_view, name='user_delete'),
    path('uzytkownicy/<int:pk>/haslo/', portfolio_views.user_change_password_view, name='user_change_password'),
    path('kopia-zapasowa/pobierz/', portfolio_views.download_backup_zip, name='download_backup_zip'),
    path('kolekcje/', include('library.urls')),
    # Drzewo genealogiczne; publiczny podgląd bez logowania (tajny klucz w adresie, osoby żyjące ukryte)
    path('drzewo/', include('genealogy.urls')),
    path('drzewo-publiczne/', include(genealogy_public)),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    # Pliki statyczne w trybie DEBUG obsługuje aplikacja django.contrib.staticfiles (runserver)