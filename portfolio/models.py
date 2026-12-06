import secrets

from django.db import models
from PIL import Image
from PIL.ExifTags import TAGS


def _new_token():
    return secrets.token_urlsafe(18)


class PortfolioSite(models.Model):
    """Ustawienia publicznego portfolio (jeden wiersz)."""
    title = models.CharField(max_length=150, default='Portfolio fotograficzne', verbose_name='Tytuł strony')
    intro = models.TextField(blank=True, default='', verbose_name='Wstęp (kilka zdań o sobie i zdjęciach)')
    is_public = models.BooleanField(default=False, verbose_name='Strona portfolio dostępna pod linkiem')
    public_token = models.CharField(max_length=40, unique=True, default=_new_token, editable=False)
    show_exif = models.BooleanField(default=True, verbose_name='Pokazuj parametry zdjęć (aparat, obiektyw…)')
    show_location = models.BooleanField(default=True, verbose_name='Pokazuj nazwę miejsca (bez współrzędnych GPS)')
    allow_indexing = models.BooleanField(default=False, verbose_name='Pozwól wyszukiwarkom indeksować')

    class Meta:
        verbose_name = 'Ustawienia portfolio'
        verbose_name_plural = 'Ustawienia portfolio'

    def __str__(self):
        return self.title

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def regenerate_token(self):
        self.public_token = _new_token()
        self.save(update_fields=['public_token'])


class Album(models.Model):
    name = models.CharField(max_length=200, verbose_name="Nazwa albumu (Kategoria)")
    description = models.TextField(blank=True, null=True, verbose_name="Krótki opis")
    cover_photo = models.ForeignKey(
        'Photo',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='cover_for_albums',
        verbose_name="Zdjęcie okładki"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data utworzenia")

    LAYOUT_CHOICES = [
        ('grid', 'Siatka — równe rzędy zdjęć'),
        ('story', 'Opowieść — duże zdjęcia przeplatane opisami'),
    ]
    intro = models.TextField(blank=True, default='', verbose_name="Wstęp do serii (kilka akapitów)")
    layout = models.CharField(max_length=10, choices=LAYOUT_CHOICES, default='grid', verbose_name="Układ albumu")
    sort_order = models.IntegerField(default=0, verbose_name="Kolejność albumu")
    is_public = models.BooleanField(default=False, verbose_name="Publiczny (widoczny pod linkiem i w publicznym portfolio)")
    public_token = models.CharField(max_length=40, unique=True, default=_new_token, editable=False)
    immich_album_id = models.CharField(max_length=64, blank=True, default='', verbose_name="Powiązany album w Immichu")

    class Meta:
        verbose_name = "Album"
        verbose_name_plural = "Albumy"
        ordering = ['sort_order', 'name']

    def regenerate_token(self):
        self.public_token = _new_token()
        self.save(update_fields=['public_token'])

    def ordered_photos(self):
        return self.photos.select_related('album').order_by('sort_order', 'taken_at', 'uploaded_at')

    @property
    def date_range(self):
        """Np. „maj 2025” albo „maj 2025 – sierpień 2026” na podstawie dat wykonania zdjęć."""
        from django.utils.formats import date_format
        dates = self.photos.exclude(taken_at__isnull=True).aggregate(first=models.Min('taken_at'), last=models.Max('taken_at'))
        first, last = dates['first'], dates['last']
        if not first:
            return ''
        a, b = date_format(first, 'F Y').lower(), date_format(last, 'F Y').lower()
        return a if a == b else f'{a} – {b}'

    @property
    def cover(self):
        if self.cover_photo_id and self.cover_photo and self.cover_photo.image:
            return self.cover_photo
        return self.ordered_photos().first()

    def __str__(self):
        return self.name

    @property
    def photo_count(self):
        return self.photos.count()

    @property
    def cover_url(self):
        if self.cover_photo and self.cover_photo.image:
            return self.cover_photo.image.url
        first = self.photos.order_by('sort_order', '-uploaded_at').first()
        return first.image.url if first and first.image else None


class Photo(models.Model):
    album = models.ForeignKey(
        Album,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='photos',
        verbose_name="Album"
    )
    image = models.ImageField(upload_to='portfolio/photos/', verbose_name="Zdjęcie")
    title = models.CharField(max_length=200, blank=True, null=True, verbose_name="Tytuł / Podpis")
    description = models.TextField(blank=True, null=True, verbose_name="Opis / Historia zdjęcia")
    location = models.CharField(max_length=200, blank=True, null=True, verbose_name="Miejsce wykonania")
    taken_at = models.DateField(blank=True, null=True, verbose_name="Data wykonania")
    tags = models.CharField(max_length=300, blank=True, null=True, verbose_name="Tagi (oddzielone przecinkami)")
    is_featured = models.BooleanField(default=False, verbose_name="Wyróżnione (na stronie głównej)")
    sort_order = models.IntegerField(default=0, verbose_name="Kolejność w albumie")

    # Parametry EXIF (uzupełniane automatycznie)
    camera = models.CharField(max_length=100, blank=True, null=True, verbose_name="Aparat")
    lens = models.CharField(max_length=150, blank=True, null=True, verbose_name="Obiektyw")
    focal_length = models.CharField(max_length=50, blank=True, null=True, verbose_name="Ogniskowa")
    aperture = models.CharField(max_length=50, blank=True, null=True, verbose_name="Przysłona")
    shutter_speed = models.CharField(max_length=50, blank=True, null=True, verbose_name="Czas naświetlania")
    iso = models.CharField(max_length=50, blank=True, null=True, verbose_name="ISO")

    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name="Data dodania")

    # Uzupełniane automatycznie z pliku (portfolio.photo_media.fill_metadata)
    width = models.PositiveIntegerField(null=True, blank=True, verbose_name="Szerokość (px)")
    height = models.PositiveIntegerField(null=True, blank=True, verbose_name="Wysokość (px)")
    color = models.CharField(max_length=7, blank=True, default='', verbose_name="Dominujący kolor")
    gps_lat = models.FloatField(null=True, blank=True, verbose_name="Szerokość geograficzna")
    gps_lon = models.FloatField(null=True, blank=True, verbose_name="Długość geograficzna")
    immich_asset_id = models.CharField(max_length=64, blank=True, default='', db_index=True, verbose_name="ID w Immichu")

    class Meta:
        verbose_name = "Zdjęcie"
        verbose_name_plural = "Zdjęcia"
        ordering = ['sort_order', '-uploaded_at']
        indexes = [
            models.Index(fields=['album', 'sort_order', '-uploaded_at']),
            models.Index(fields=['-uploaded_at']),
            models.Index(fields=['is_featured']),
        ]

    def __str__(self):
        return self.title if self.title else f"Zdjęcie #{self.id}"

    @property
    def ratio(self):
        """Proporcje szerokość/wysokość (do układu w równych rzędach)."""
        if self.width and self.height:
            return round(self.width / self.height, 4)
        return 1.5

    @property
    def has_gps(self):
        return self.gps_lat is not None and self.gps_lon is not None

    @property
    def exif_summary(self):
        parts = [self.focal_length, self.aperture, self.shutter_speed, f'ISO {self.iso}' if self.iso else '']
        return ' · '.join(p for p in parts if p)

    @property
    def tag_list(self):
        if not self.tags:
            return []
        return [t.strip() for t in self.tags.split(',') if t.strip()]

    def extract_exif(self):
        """Pełna ekstrakcja metadanych EXIF z pliku zdjęcia (IFD0 + Exif Sub-IFD + _getexif)."""
        if not self.image:
            return

        try:
            from fractions import Fraction
            from datetime import datetime as dt
            from PIL import Image, ExifTags

            img = Image.open(self.image.path)
            raw_tags = {}

            # 1. Główny IFD (Make, Model itp.)
            exif = img.getexif()
            if exif:
                for k, v in exif.items():
                    raw_tags[ExifTags.TAGS.get(k, k)] = v

                # 2. Exif Sub-IFD (0x8769 - Ogniskowa, Przysłona, ISO, Czas, Obiektyw)
                try:
                    if hasattr(ExifTags, 'IFD') and hasattr(ExifTags.IFD, 'Exif'):
                        sub = exif.get_ifd(ExifTags.IFD.Exif)
                    else:
                        sub = exif.get_ifd(0x8769)
                    if sub:
                        for k, v in sub.items():
                            raw_tags[ExifTags.TAGS.get(k, k)] = v
                except Exception:
                    pass

            # 3. Fallback do _getexif() jeśli dostępny
            if hasattr(img, '_getexif') and callable(img._getexif):
                g = img._getexif()
                if g:
                    for k, v in g.items():
                        tag_name = ExifTags.TAGS.get(k, k)
                        if tag_name not in raw_tags:
                            raw_tags[tag_name] = v

            update_fields = []

            # Aparat
            if not self.camera:
                model = str(raw_tags.get('Model') or '').strip()
                make = str(raw_tags.get('Make') or '').strip()
                if model:
                    if make and make.lower() not in model.lower():
                        self.camera = f"{make} {model}".strip()
                    else:
                        self.camera = model
                    update_fields.append('camera')

            # Obiektyw
            if not self.lens:
                lens = raw_tags.get('LensModel') or raw_tags.get('LensSpecification') or raw_tags.get('Lens')
                if lens:
                    self.lens = str(lens).strip()
                    update_fields.append('lens')

            # ISO
            if not self.iso:
                iso_val = raw_tags.get('ISOSpeedRatings') or raw_tags.get('PhotographicSensitivity') or raw_tags.get('ISO')
                if iso_val is not None:
                    if isinstance(iso_val, (list, tuple)) and len(iso_val) > 0:
                        self.iso = str(iso_val[0])
                    else:
                        self.iso = str(iso_val)
                    update_fields.append('iso')

            # Ogniskowa
            if not self.focal_length:
                focal = raw_tags.get('FocalLength')
                if focal is not None:
                    try:
                        val = float(focal)
                        self.focal_length = f"{int(val)}mm" if val.is_integer() else f"{val:.1f}mm"
                    except Exception:
                        self.focal_length = str(focal)
                    update_fields.append('focal_length')

            # Przysłona
            if not self.aperture:
                fnum = raw_tags.get('FNumber') or raw_tags.get('ApertureValue')
                if fnum is not None:
                    try:
                        val = float(fnum)
                        self.aperture = f"f/{val:.1f}".rstrip('0').rstrip('.') if val == int(val) else f"f/{val:.1f}"
                    except Exception:
                        self.aperture = str(fnum)
                    update_fields.append('aperture')

            # Czas naświetlania
            if not self.shutter_speed:
                exp = raw_tags.get('ExposureTime') or raw_tags.get('ShutterSpeedValue')
                if exp is not None:
                    try:
                        val = float(exp)
                        if 0 < val < 1.0:
                            frac = Fraction(val).limit_denominator(10000)
                            self.shutter_speed = f"1/{frac.denominator}s"
                        else:
                            self.shutter_speed = f"{int(val)}s" if val.is_integer() else f"{val:.1f}s"
                    except Exception:
                        self.shutter_speed = str(exp)
                    update_fields.append('shutter_speed')

            # Data wykonania
            if not self.taken_at:
                dt_str = raw_tags.get('DateTimeOriginal') or raw_tags.get('DateTimeDigitized') or raw_tags.get('DateTime')
                if dt_str:
                    for fmt in ('%Y:%m:%d %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y:%m:%d', '%Y-%m-%d'):
                        try:
                            self.taken_at = dt.strptime(str(dt_str).strip(), fmt).date()
                            update_fields.append('taken_at')
                            break
                        except Exception:
                            pass

            return update_fields
        except Exception:
            return []

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)

        # Jeśli brakuje kluczowych pól EXIF, wyciągnij je z pliku
        if self.image and (not self.camera or not self.iso or not self.focal_length or not self.aperture or not self.shutter_speed):
            update_fields = self.extract_exif()
            if update_fields:
                super().save(update_fields=update_fields)

        if self.image and not self.width:
            from .photo_media import fill_metadata
            changed = fill_metadata(self)
            if changed:
                super().save(update_fields=changed)


class Experience(models.Model):
    job_title = models.CharField(max_length=150, verbose_name="Stanowisko")
    company = models.CharField(max_length=150, verbose_name="Firma / Organizacja")
    location = models.CharField(max_length=100, blank=True, default="", verbose_name="Lokalizacja / Tryb")
    start_date = models.DateField(null=True, blank=True, verbose_name="Data rozpoczęcia")
    end_date = models.DateField(null=True, blank=True, verbose_name="Data zakończenia")
    is_current = models.BooleanField(default=False, verbose_name="Aktualne stanowisko")
    description = models.TextField(verbose_name="Opis obowiązków i osiągnięć")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Doświadczenie zawodowe"
        verbose_name_plural = "Doświadczenia zawodowe"
        ordering = ['order', '-is_current', '-start_date', '-id']

    def __str__(self):
        return f"{self.job_title} w {self.company}"


class CVProfile(models.Model):
    full_name = models.CharField(max_length=150, default="Jakub", verbose_name="Imię i nazwisko")
    title = models.CharField(max_length=150, default="Specjalista ds. Danych / Programista", verbose_name="Tytuł zawodowy")
    summary = models.TextField(blank=True, default="Pasjonat technologii, automatyzacji procesów i analizy danych z wieloletnim doświadczeniem w tworzeniu dedykowanych systemów i zarządzaniu bazami danych.", verbose_name="Podsumowanie zawodowe (Bio)")
    email = models.CharField(max_length=100, blank=True, default="", verbose_name="Email")
    phone = models.CharField(max_length=50, blank=True, default="", verbose_name="Telefon")
    location = models.CharField(max_length=100, blank=True, default="Polska", verbose_name="Lokalizacja")
    linkedin = models.CharField(max_length=200, blank=True, default="", verbose_name="LinkedIn URL")
    github = models.CharField(max_length=200, blank=True, default="", verbose_name="GitHub URL")
    website = models.CharField(max_length=200, blank=True, default="", verbose_name="Strona WWW")
    avatar = models.ImageField(upload_to='portfolio/avatars/', blank=True, null=True, verbose_name="Zdjęcie profilowe")
    rodo_clause = models.TextField(
        blank=True,
        default=(
            "Wyrażam zgodę na przetwarzanie moich danych osobowych dla potrzeb niezbędnych do realizacji "
            "procesu rekrutacji zgodnie z Rozporządzeniem Parlamentu Europejskiego i Rady (UE) 2016/679 "
            "z dnia 27 kwietnia 2016 r. w sprawie ochrony osób fizycznych w związku z przetwarzaniem danych "
            "osobowych i w sprawie swobodnego przepływu takich danych oraz uchylenia dyrektywy 95/46/WE (RODO)."
        ),
        verbose_name="Klauzula RODO",
    )

    class Meta:
        verbose_name = "Profil CV"
        verbose_name_plural = "Profile CV"

    def __str__(self):
        return self.full_name


class Education(models.Model):
    school = models.CharField(max_length=200, verbose_name="Uczelnia / Szkoła")
    degree = models.CharField(max_length=150, verbose_name="Tytuł / Stopień")
    field_of_study = models.CharField(max_length=150, verbose_name="Kierunek / Specjalizacja")
    years = models.CharField(max_length=50, verbose_name="Lata nauki (np. 2019 - 2023)")
    description = models.TextField(blank=True, default="", verbose_name="Opis / Osiągnięcia")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Edukacja"
        verbose_name_plural = "Edukacja"
        ordering = ['order', '-id']

    def __str__(self):
        return f"{self.degree} - {self.school}"


class Skill(models.Model):
    category = models.CharField(max_length=100, default="Umiejętności techniczne", verbose_name="Kategoria")
    name = models.CharField(max_length=100, verbose_name="Umiejętność / Narzędzie")
    level = models.IntegerField(default=5, verbose_name="Poziom (1-5)")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Umiejętność"
        verbose_name_plural = "Umiejętności"
        ordering = ['order', 'category', 'name']

    def __str__(self):
        return f"{self.name} ({self.category})"


class Language(models.Model):
    name = models.CharField(max_length=100, verbose_name="Język")
    level = models.CharField(max_length=100, default="B2", verbose_name="Poziom biegłości")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Język obcy"
        verbose_name_plural = "Języki obce"
        ordering = ['order', 'name']

    def __str__(self):
        return f"{self.name} - {self.level}"


class Certificate(models.Model):
    title = models.CharField(max_length=200, verbose_name="Nazwa certyfikatu / Kursu")
    issuer = models.CharField(max_length=150, verbose_name="Wydawca / Organizacja")
    year = models.CharField(max_length=50, verbose_name="Data / Rok")
    url = models.CharField(max_length=255, blank=True, default="", verbose_name="Link do weryfikacji")
    credential_id = models.CharField(max_length=120, blank=True, default="", verbose_name="Numer certyfikatu")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Certyfikat"
        verbose_name_plural = "Certyfikaty"
        ordering = ['order', '-id']

    def __str__(self):
        return self.title


class Project(models.Model):
    title = models.CharField(max_length=200, verbose_name="Nazwa projektu")
    role = models.CharField(max_length=150, blank=True, default="", verbose_name="Rola / Stanowisko w projekcie")
    technologies = models.CharField(max_length=255, blank=True, default="", verbose_name="Technologie (po przecinku)")
    url = models.CharField(max_length=255, blank=True, default="", verbose_name="Link do projektu / GitHub")
    description = models.TextField(blank=True, default="", verbose_name="Opis projektu i osiągniętych rezultatów")
    image = models.ImageField(upload_to='portfolio/projects/', blank=True, null=True, verbose_name="Zrzut ekranu / miniatura")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Projekt"
        verbose_name_plural = "Projekty"
        ordering = ['order', '-id']

    def __str__(self):
        return self.title


class Hobby(models.Model):
    name = models.CharField(max_length=100, verbose_name="Nazwa hobby / Zainteresowania")
    icon = models.CharField(max_length=50, blank=True, default="🎮", verbose_name="Ikona / Emoji")
    order = models.IntegerField(default=0, verbose_name="Kolejność")

    class Meta:
        verbose_name = "Hobby"
        verbose_name_plural = "Hobby i Zainteresowania"
        ordering = ['order', 'name']

    def __str__(self):
        return self.name


def _new_cv_token():
    import secrets
    return secrets.token_urlsafe(18)


class CVVersion(models.Model):
    """
    Wersja CV (np. polska, angielska, „pod konkretną ofertę”).
    Może mieć publiczny link (tajny klucz w adresie) i wybrane pozycje z poszczególnych sekcji.
    """
    LANG_CHOICES = [('pl', 'Polski'), ('en', 'Angielski')]

    name = models.CharField(max_length=120, verbose_name="Nazwa wersji (tylko dla Ciebie)")
    language = models.CharField(max_length=2, choices=LANG_CHOICES, default='pl', verbose_name="Język nagłówków")
    title_override = models.CharField(max_length=150, blank=True, default='', verbose_name="Tytuł zawodowy w tej wersji")
    summary_override = models.TextField(blank=True, default='', verbose_name="Podsumowanie w tej wersji")
    rodo_override = models.TextField(blank=True, default='', verbose_name="Klauzula RODO w tej wersji")
    public_token = models.CharField(max_length=40, unique=True, default=_new_cv_token, editable=False)
    is_public = models.BooleanField(default=False, verbose_name="Publiczny link aktywny")
    show_photo = models.BooleanField(default=True, verbose_name="Pokaż zdjęcie")
    show_contact = models.BooleanField(default=True, verbose_name="Pokaż e-mail i telefon")
    show_skill_levels = models.BooleanField(default=False, verbose_name="Pokaż poziomy umiejętności")
    show_rodo = models.BooleanField(default=True, verbose_name="Dołącz klauzulę RODO")
    select_items = models.BooleanField(default=False, verbose_name="Tylko wybrane pozycje")

    experiences = models.ManyToManyField('Experience', blank=True, related_name='cv_versions')
    educations = models.ManyToManyField('Education', blank=True, related_name='cv_versions')
    skills = models.ManyToManyField('Skill', blank=True, related_name='cv_versions')
    languages = models.ManyToManyField('Language', blank=True, related_name='cv_versions')
    certificates = models.ManyToManyField('Certificate', blank=True, related_name='cv_versions')
    projects = models.ManyToManyField('Project', blank=True, related_name='cv_versions')
    hobbies = models.ManyToManyField('Hobby', blank=True, related_name='cv_versions')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Wersja CV"
        verbose_name_plural = "Wersje CV"
        ordering = ['name']

    def __str__(self):
        return self.name

    def regenerate_token(self):
        self.public_token = _new_cv_token()



class UserTwoFactor(models.Model):
    """Logowanie dwuskładnikowe (kody TOTP z aplikacji w telefonie) dla konta użytkownika."""
    user = models.OneToOneField('auth.User', on_delete=models.CASCADE, related_name='two_factor')
    secret = models.CharField(max_length=64)
    enabled = models.BooleanField(default=False)
    last_step = models.BigIntegerField(null=True, blank=True)
    recovery_hashes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Logowanie dwuskładnikowe"
        verbose_name_plural = "Logowanie dwuskładnikowe"

    def __str__(self):
        return f'2FA: {self.user} ({"włączone" if self.enabled else "wyłączone"})'
