from django import forms

from . import dates as gdates
from .models import Event, Family, Media, Person, Place, TreeSettings

DATE_HELP = 'Np. 1921, 3.03.1921, 3 marca 1921, ok. 1900, przed 1890.'
W = {'class': 'form-control'}


def place_field(label):
    return forms.CharField(label=label, required=False, max_length=300,
                           widget=forms.TextInput(attrs={**W, 'list': 'placeOptions', 'placeholder': 'np. Słupsk, pomorskie, Polska'}))


def date_field(label):
    return forms.CharField(label=label, required=False, max_length=80, help_text=DATE_HELP,
                           widget=forms.TextInput(attrs={**W, 'placeholder': 'np. 3 marca 1921 albo ok. 1900'}))


class PlaceMixin:
    """Pola *_place_name (tekst z podpowiedziami) ↔ klucze obce Place."""
    place_fields = ()

    def init_places(self):
        for name in self.place_fields:
            place = getattr(self.instance, name, None) if self.instance.pk else None
            self.fields[f'{name}_name'].initial = place.name if place else ''

    def save_places(self, obj):
        for name in self.place_fields:
            setattr(obj, name, Place.get(self.cleaned_data.get(f'{name}_name')))


class DateMixin:
    date_names = ()

    def init_dates(self):
        for name in self.date_names:
            raw = getattr(self.instance, name, '') if self.instance.pk else ''
            if raw:
                self.initial[name] = gdates.parse(raw)['display'] or raw

    def clean_dates(self, cleaned):
        for name in self.date_names:
            cleaned[name] = gdates.from_user(cleaned.get(name))
        return cleaned


class PersonForm(PlaceMixin, DateMixin, forms.ModelForm):
    place_fields = ('birth_place', 'death_place', 'burial_place')
    date_names = ('birth_date', 'death_date')
    birth_date = date_field('Data urodzenia')
    death_date = date_field('Data śmierci')
    birth_place_name = place_field('Miejsce urodzenia')
    death_place_name = place_field('Miejsce śmierci')
    burial_place_name = place_field('Miejsce pochówku')

    class Meta:
        model = Person
        fields = ['given_names', 'surname', 'birth_surname', 'nickname', 'sex', 'birth_date', 'is_living',
                  'death_date', 'occupation', 'notes', 'photo']
        widgets = {
            'given_names': forms.TextInput(attrs={**W, 'autofocus': True}),
            'surname': forms.TextInput(attrs=W),
            'birth_surname': forms.TextInput(attrs={**W, 'placeholder': 'jeśli inne niż obecne'}),
            'nickname': forms.TextInput(attrs=W),
            'sex': forms.RadioSelect(attrs={'class': 'form-check-input'}),
            'is_living': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'occupation': forms.TextInput(attrs=W),
            'notes': forms.Textarea(attrs={**W, 'rows': 5, 'placeholder': 'Wspomnienia, historia, ciekawostki…'}),
            'photo': forms.ClearableFileInput(attrs={**W, 'accept': 'image/*'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.init_places()
        self.init_dates()
        self.fields['sex'].choices = Person.SEX_CHOICES

    def clean(self):
        cleaned = self.clean_dates(super().clean())
        if cleaned.get('death_date') or cleaned.get('death_place_name') or cleaned.get('burial_place_name'):
            cleaned['is_living'] = False
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        self.save_places(obj)
        if commit:
            obj.save()
        return obj


class RelativeForm(PersonForm):
    """Nowy krewny — albo wskazanie osoby, która już jest w drzewie."""
    existing = forms.ModelChoiceField(queryset=Person.objects.none(), required=False, label='…albo wybierz osobę, która już jest w drzewie',
                                      widget=forms.Select(attrs={'class': 'form-select'}))

    def __init__(self, *args, exclude_pk=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = Person.objects.order_by('surname', 'given_names')
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        self.fields['existing'].queryset = qs
        self.fields['existing'].label_from_instance = lambda p: f'{p.full_name} ({p.years})' if p.years else p.full_name
        for name in ('given_names', 'surname'):
            self.fields[name].required = False

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('existing') and not (cleaned.get('given_names') or cleaned.get('surname')):
            raise forms.ValidationError('Podaj imię lub nazwisko nowej osoby albo wybierz kogoś z listy.')
        return cleaned


class EventForm(PlaceMixin, DateMixin, forms.ModelForm):
    place_fields = ('place',)
    date_names = ('date',)
    date = date_field('Data')
    place_name = place_field('Miejsce')

    class Meta:
        model = Event
        fields = ['type', 'title', 'date', 'description']
        widgets = {
            'type': forms.Select(attrs={'class': 'form-select'}),
            'title': forms.TextInput(attrs=W),
            'description': forms.Textarea(attrs={**W, 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['type'].choices = [c for c in Event.TYPE_CHOICES if c[0] != 'CHR']
        self.init_places()
        self.init_dates()

    def clean(self):
        return self.clean_dates(super().clean())

    def save(self, commit=True):
        obj = super().save(commit=False)
        self.save_places(obj)
        if commit:
            obj.save()
        return obj


class FamilyForm(PlaceMixin, DateMixin, forms.ModelForm):
    place_fields = ('marriage_place',)
    date_names = ('marriage_date',)
    marriage_date = date_field('Data ślubu')
    marriage_place_name = place_field('Miejsce ślubu')

    class Meta:
        model = Family
        fields = ['marriage_date', 'divorced', 'notes']
        widgets = {'divorced': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
                   'notes': forms.Textarea(attrs={**W, 'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.init_places()
        self.init_dates()

    def clean(self):
        return self.clean_dates(super().clean())

    def save(self, commit=True):
        obj = super().save(commit=False)
        self.save_places(obj)
        if commit:
            obj.save()
        return obj


MAX_MEDIA_MB = 30
ALLOWED_EXT = {'jpg', 'jpeg', 'png', 'webp', 'gif', 'pdf', 'tif', 'tiff', 'heic'}


class MediaForm(DateMixin, forms.ModelForm):
    date_names = ('date',)

    class Meta:
        model = Media
        fields = ['file', 'kind', 'title', 'date', 'description']
        widgets = {
            'file': forms.ClearableFileInput(attrs={**W, 'accept': 'image/*,application/pdf'}),
            'kind': forms.Select(attrs={'class': 'form-select'}),
            'title': forms.TextInput(attrs={**W, 'placeholder': 'np. Akt urodzenia, zdjęcie ślubne'}),
            'date': forms.TextInput(attrs={**W, 'placeholder': 'np. 1950'}),
            'description': forms.Textarea(attrs={**W, 'rows': 2}),
        }

    def clean_file(self):
        f = self.cleaned_data['file']
        ext = f.name.rsplit('.', 1)[-1].lower() if '.' in f.name else ''
        if ext not in ALLOWED_EXT:
            raise forms.ValidationError('Dozwolone są zdjęcia (JPG, PNG, WebP…) i PDF.')
        if f.size > MAX_MEDIA_MB * 1024 * 1024:
            raise forms.ValidationError(f'Plik jest większy niż {MAX_MEDIA_MB} MB.')
        return f

    def clean(self):
        cleaned = self.clean_dates(super().clean())
        if cleaned.get('file') and cleaned['file'].name.lower().endswith('.pdf'):
            cleaned['kind'] = 'document'
        return cleaned


class ImportForm(forms.Form):
    file = forms.FileField(label='Plik GEDCOM (.ged)', widget=forms.ClearableFileInput(attrs={**W, 'accept': '.ged,.gedcom,text/plain'}))
    download_photos = forms.BooleanField(label='Pobierz też zdjęcia z MyHeritage (dłużej trwa)', required=False, initial=True,
                                         widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))

    def clean_file(self):
        f = self.cleaned_data['file']
        if f.size > 50 * 1024 * 1024:
            raise forms.ValidationError('Plik jest za duży (limit 50 MB).')
        head = f.read(4096)
        f.seek(0)
        if b'HEAD' not in head[:200].upper():
            raise forms.ValidationError('To nie wygląda na plik GEDCOM (brak nagłówka „0 HEAD”).')
        return f


class TreeSettingsForm(forms.ModelForm):
    class Meta:
        model = TreeSettings
        fields = ['title', 'home_person', 'is_public', 'show_living']
        widgets = {
            'title': forms.TextInput(attrs=W),
            'home_person': forms.Select(attrs={'class': 'form-select'}),
            'is_public': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'show_living': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
