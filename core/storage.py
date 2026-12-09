"""Pliki statyczne z odciskiem w nazwie (app.4f3a9c.css).

Każda nowa wersja pliku dostaje nową nazwę, więc przeglądarka nigdy nie zostaje ze starym CSS/JS
po aktualizacji (wcześniej trzeba było odświeżać Ctrl+F5). manifest_strict=False: gdy jakiegoś
pliku brakuje w manifeście (np. przed collectstatic), używana jest zwykła nazwa zamiast błędu 500.
"""
try:
    from whitenoise.storage import CompressedManifestStaticFilesStorage as _Base
except ImportError:  # bez whitenoise (np. lokalnie) — ta sama logika z Django
    from django.contrib.staticfiles.storage import ManifestStaticFilesStorage as _Base


class StaticStorage(_Base):
    manifest_strict = False

    def url(self, name, force=False):
        # Plik nowszy niż ostatnie collectstatic (np. tuż po git pull): zwykła nazwa zamiast błędu 500.
        try:
            return super().url(name, force)
        except ValueError:
            from django.core.files.storage import FileSystemStorage
            return FileSystemStorage.url(self, name)
