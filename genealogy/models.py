"""Drzewo genealogiczne. Struktura jak w GEDCOM (format eksportu MyHeritage):
osoba (INDI), rodzina = związek dwojga ludzi z dziećmi (FAM), wydarzenia, miejsca i media."""
import secrets

from django.db import models
from django.utils import timezone

from . import dates as gdates


def _token():
    return secrets.token_urlsafe(18)


class Place(models.Model):
    name = models.CharField(max_length=300, unique=True, verbose_name='Miejsce (np. Słupsk, pomorskie, Polska)')
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Miejsce'
        verbose_name_plural = 'Miejsca'

    def __str__(self):
        return self.name

    @property
    def short(self):
        return self.name.split(',')[0].strip()

    @classmethod
    def get(cls, name):
        name = (name or '').strip().strip(',')
        if not name:
            return None
        obj, _ = cls.objects.get_or_create(name=name[:300])
        return obj


class Person(models.Model):
    SEX_CHOICES = [('M', 'Mężczyzna'), ('F', 'Kobieta'), ('U', 'Nieznana')]

    given_names = models.CharField(max_length=200, blank=True, default='', verbose_name='Imiona')
    surname = models.CharField(max_length=150, blank=True, default='', db_index=True, verbose_name='Nazwisko')
    birth_surname = models.CharField(max_length=150, blank=True, default='', verbose_name='Nazwisko rodowe')
    nickname = models.CharField(max_length=100, blank=True, default='', verbose_name='Przydomek / zdrobnienie')
    sex = models.CharField(max_length=1, choices=SEX_CHOICES, default='U', verbose_name='Płeć')

    birth_date = models.CharField(max_length=80, blank=True, default='', verbose_name='Data urodzenia')
    birth_sort = models.DateField(null=True, blank=True, editable=False)
    birth_year = models.IntegerField(null=True, blank=True, editable=False, db_index=True)
    birth_place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL, related_name='births', verbose_name='Miejsce urodzenia')

    is_living = models.BooleanField(default=True, verbose_name='Osoba żyjąca')
    death_date = models.CharField(max_length=80, blank=True, default='', verbose_name='Data śmierci')
    death_sort = models.DateField(null=True, blank=True, editable=False)
    death_year = models.IntegerField(null=True, blank=True, editable=False)
    death_place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL, related_name='deaths', verbose_name='Miejsce śmierci')
    burial_place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL, related_name='burials', verbose_name='Miejsce pochówku')

    occupation = models.CharField(max_length=200, blank=True, default='', verbose_name='Zawód')
    notes = models.TextField(blank=True, default='', verbose_name='Notatki / historia')
    photo = models.ImageField(upload_to='genealogy/portraits/', blank=True, null=True, verbose_name='Zdjęcie portretowe')

    gedcom_id = models.CharField(max_length=40, blank=True, default='', db_index=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['surname', 'given_names']
        verbose_name = 'Osoba'
        verbose_name_plural = 'Osoby'

    def __str__(self):
        return self.full_name

    def save(self, *args, **kwargs):
        for prefix in ('birth', 'death'):
            parsed = gdates.parse(getattr(self, f'{prefix}_date'))
            setattr(self, f'{prefix}_sort', parsed['sort'])
            setattr(self, f'{prefix}_year', parsed['year'])
        if self.death_date or self.death_place_id:
            self.is_living = False
        super().save(*args, **kwargs)

    # ---- nazwy i daty do wyświetlania
    @property
    def full_name(self):
        name = ' '.join(p for p in (self.given_names, self.surname) if p).strip()
        return name or 'Bez imienia'

    @property
    def first_name(self):
        return (self.given_names or '').split(' ')[0] or self.full_name

    @property
    def birth_display(self):
        return gdates.parse(self.birth_date)['display']

    @property
    def death_display(self):
        return gdates.parse(self.death_date)['display']

    @property
    def years(self):
        b = self.birth_year or ''
        if self.is_living:
            return f'ur. {b}' if b else ''
        d = self.death_year or ''
        if not b and not d:
            return 'zm.'
        return f'{b or "?"}–{d or "?"}'

    @property
    def age(self):
        """Wiek (w chwili śmierci albo obecny); None, gdy brak dat."""
        if not self.birth_sort or not self.birth_year:
            return None
        end = self.death_sort if not self.is_living else timezone.localdate()
        if not end:
            return None
        years = end.year - self.birth_sort.year - ((end.month, end.day) < (self.birth_sort.month, self.birth_sort.day))
        return years if 0 <= years < 130 else None

    # ---- relacje
    @property
    def parent_families(self):
        return [link.family for link in self.child_links.select_related('family__partner1', 'family__partner2')]

    @property
    def own_families(self):
        return list(Family.objects.filter(models.Q(partner1=self) | models.Q(partner2=self))
                    .select_related('partner1', 'partner2').order_by('marriage_sort', 'pk'))

    def parents(self):
        out = []
        for fam in self.parent_families:
            out += [p for p in (fam.partner1, fam.partner2) if p]
        return out

    def father(self):
        return next((p for p in self.parents() if p.sex == 'M'), None)

    def mother(self):
        return next((p for p in self.parents() if p.sex == 'F'), None)

    def partners(self):
        return [f.other(self) for f in self.own_families if f.other(self)]

    def children(self):
        kids = []
        for fam in self.own_families:
            kids += [link.child for link in fam.child_links.select_related('child').order_by('order', 'child__birth_sort', 'pk')]
        return kids

    def siblings(self):
        sibs = []
        for fam in self.parent_families:
            sibs += [link.child for link in fam.child_links.select_related('child').exclude(child=self)
                     .order_by('order', 'child__birth_sort', 'pk')]
        return list(dict.fromkeys(sibs))


class Family(models.Model):
    """Związek (małżeństwo albo partnerstwo) z dziećmi. Jeden z partnerów może być nieznany."""
    partner1 = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name='families_as_1', verbose_name='Partner 1')
    partner2 = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name='families_as_2', verbose_name='Partner 2')
    marriage_date = models.CharField(max_length=80, blank=True, default='', verbose_name='Data ślubu')
    marriage_sort = models.DateField(null=True, blank=True, editable=False)
    marriage_place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL, related_name='marriages', verbose_name='Miejsce ślubu')
    divorced = models.BooleanField(default=False, verbose_name='Rozwód')
    notes = models.TextField(blank=True, default='')
    gedcom_id = models.CharField(max_length=40, blank=True, default='', db_index=True, editable=False)

    class Meta:
        verbose_name = 'Rodzina / związek'
        verbose_name_plural = 'Rodziny / związki'

    def __str__(self):
        names = ' & '.join(p.full_name for p in (self.partner1, self.partner2) if p)
        return names or f'Rodzina #{self.pk}'

    def save(self, *args, **kwargs):
        self.marriage_sort = gdates.parse(self.marriage_date)['sort']
        super().save(*args, **kwargs)

    def other(self, person):
        if self.partner1_id == person.pk:
            return self.partner2
        if self.partner2_id == person.pk:
            return self.partner1
        return None

    @property
    def marriage_display(self):
        return gdates.parse(self.marriage_date)['display']


class ChildLink(models.Model):
    RELATION_CHOICES = [('birth', 'biologiczne'), ('adopted', 'adoptowane'), ('step', 'pasierb'), ('foster', 'przybrane')]
    family = models.ForeignKey(Family, on_delete=models.CASCADE, related_name='child_links')
    child = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='child_links')
    relation = models.CharField(max_length=10, choices=RELATION_CHOICES, default='birth')
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = [('family', 'child')]
        ordering = ['order', 'pk']


class Event(models.Model):
    """Wydarzenie z życia (poza narodzinami i śmiercią, które są w osobie): chrzest, ślub, przeprowadzka…"""
    TYPE_CHOICES = [
        ('BAPM', 'Chrzest'), ('CHR', 'Chrzest'), ('CONF', 'Bierzmowanie'), ('EDUC', 'Edukacja'),
        ('GRAD', 'Ukończenie szkoły'), ('OCCU', 'Praca / zawód'), ('RESI', 'Miejsce zamieszkania'),
        ('MILI', 'Służba wojskowa'), ('EMIG', 'Emigracja'), ('IMMI', 'Imigracja'), ('NATU', 'Naturalizacja'),
        ('CENS', 'Spis ludności'), ('RELI', 'Wyznanie'), ('BURI', 'Pogrzeb'), ('CREM', 'Kremacja'),
        ('EVEN', 'Inne wydarzenie'),
    ]
    ICONS = {'BAPM': 'bi-droplet', 'CHR': 'bi-droplet', 'CONF': 'bi-flower1', 'EDUC': 'bi-mortarboard',
             'GRAD': 'bi-mortarboard', 'OCCU': 'bi-briefcase', 'RESI': 'bi-house', 'MILI': 'bi-shield',
             'EMIG': 'bi-airplane', 'IMMI': 'bi-airplane', 'NATU': 'bi-flag', 'CENS': 'bi-clipboard-data',
             'RELI': 'bi-book', 'BURI': 'bi-flower3', 'CREM': 'bi-flower3', 'EVEN': 'bi-calendar-event'}

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='events')
    type = models.CharField(max_length=4, choices=TYPE_CHOICES, default='EVEN', verbose_name='Rodzaj')
    title = models.CharField(max_length=200, blank=True, default='', verbose_name='Opis krótki (np. nazwa szkoły, zawód)')
    date = models.CharField(max_length=80, blank=True, default='', verbose_name='Data')
    sort_date = models.DateField(null=True, blank=True, editable=False)
    place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL, related_name='events', verbose_name='Miejsce')
    description = models.TextField(blank=True, default='', verbose_name='Szczegóły')
    from_gedcom = models.BooleanField(default=False, editable=False)  # ponowny import zastępuje tylko te

    class Meta:
        ordering = ['sort_date', 'pk']
        verbose_name = 'Wydarzenie'
        verbose_name_plural = 'Wydarzenia'

    def save(self, *args, **kwargs):
        self.sort_date = gdates.parse(self.date)['sort']
        super().save(*args, **kwargs)

    @property
    def date_display(self):
        return gdates.parse(self.date)['display']

    @property
    def icon(self):
        return self.ICONS.get(self.type, 'bi-calendar-event')


class Media(models.Model):
    KIND_CHOICES = [('photo', 'Zdjęcie'), ('document', 'Dokument')]
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='media')
    file = models.FileField(upload_to='genealogy/media/', verbose_name='Plik (zdjęcie albo PDF)')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default='photo', verbose_name='Rodzaj')
    title = models.CharField(max_length=200, blank=True, default='', verbose_name='Tytuł (np. Akt urodzenia)')
    date = models.CharField(max_length=80, blank=True, default='', verbose_name='Data')
    description = models.TextField(blank=True, default='', verbose_name='Opis')
    source_url = models.CharField(max_length=500, blank=True, default='', editable=False)  # link MyHeritage albo immich:<id>
    people = models.ManyToManyField(Person, blank=True, related_name='tagged_media', verbose_name='Inne osoby na zdjęciu')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['kind', '-created_at']
        verbose_name = 'Zdjęcie / dokument'
        verbose_name_plural = 'Zdjęcia i dokumenty'

    @property
    def is_image(self):
        return self.file.name.lower().rsplit('.', 1)[-1] in ('jpg', 'jpeg', 'png', 'webp', 'gif')


class TreeSettings(models.Model):
    """Ustawienia drzewa (jeden wiersz): osoba startowa i publiczny link."""
    title = models.CharField(max_length=150, default='Drzewo genealogiczne rodziny', verbose_name='Tytuł')
    home_person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Osoba startowa (środek drzewa)')
    is_public = models.BooleanField(default=False, verbose_name='Drzewo dostępne pod publicznym linkiem')
    public_token = models.CharField(max_length=40, unique=True, default=_token, editable=False)
    show_living = models.BooleanField(default=False, verbose_name='Pokazuj dane osób żyjących publicznie')
    notify_birthdays = models.BooleanField(default=True, verbose_name='Przypominaj na WhatsAppie o urodzinach żyjących krewnych')

    class Meta:
        verbose_name = 'Ustawienia drzewa'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def regenerate_token(self):
        self.public_token = _token()
        self.save(update_fields=['public_token'])


class DismissedDuplicate(models.Model):
    """Para oznaczona „to różne osoby” — nie pokazujemy jej więcej na liście duplikatów."""
    person_a = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='+')
    person_b = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('person_a', 'person_b')]
