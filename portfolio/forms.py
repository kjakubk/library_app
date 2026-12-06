from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.contrib.auth import password_validation
from .models import Album, Photo, PortfolioSite


MAX_UPLOAD_FILES = 50
MAX_UPLOAD_MB = 60


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    """Pole na wiele zdjęć naraz (każdy plik sprawdzany jak zwykłe ImageField)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultipleImageInput(attrs={'class': 'form-control', 'accept': 'image/*', 'multiple': True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else ([data] if data else [])
        if not files:
            raise forms.ValidationError('Wybierz co najmniej jedno zdjęcie.')
        if len(files) > MAX_UPLOAD_FILES:
            raise forms.ValidationError(f'Naraz można dodać maksymalnie {MAX_UPLOAD_FILES} zdjęć.')
        cleaned = []
        for f in files:
            if f.size > MAX_UPLOAD_MB * 1024 * 1024:
                raise forms.ValidationError(f'Plik {f.name} jest większy niż {MAX_UPLOAD_MB} MB.')
            cleaned.append(super().clean(f, initial))
        return cleaned


class PhotoUploadForm(forms.Form):
    """Dodawanie jednego lub wielu zdjęć ze wspólnymi danymi (album, miejsce, tagi)."""
    images = MultipleImageField(label='Zdjęcia')
    album = forms.ModelChoiceField(queryset=Album.objects.order_by('sort_order', 'name'), required=False,
                                   empty_label='— bez albumu —', label='Album',
                                   widget=forms.Select(attrs={'class': 'form-select rounded-3'}))
    title = forms.CharField(max_length=200, required=False, label='Tytuł',
                            widget=forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. Poranek nad Słupią'}))
    description = forms.CharField(required=False, label='Opis / historia zdjęcia',
                                  widget=forms.Textarea(attrs={'class': 'form-control rounded-3', 'rows': 3}))
    location = forms.CharField(max_length=200, required=False, label='Miejsce',
                               widget=forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. Tatry, Morskie Oko'}))
    tags = forms.CharField(max_length=300, required=False, label='Tagi',
                           widget=forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'krajobraz, góry, złota godzina'}))
    is_featured = forms.BooleanField(required=False, label='Wyróżnione',
                                     widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))


class PhotoEditForm(forms.ModelForm):
    """Formularz edycji istniejącego zdjęcia (bez pola image)."""
    class Meta:
        model = Photo
        fields = [
            'album', 'title', 'description',
            'location', 'taken_at', 'tags', 'is_featured', 'sort_order',
            'camera', 'lens', 'focal_length', 'aperture', 'shutter_speed', 'iso',
        ]
        widgets = {
            'album': forms.Select(attrs={'class': 'form-select rounded-3'}),
            'title': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'Tytuł zdjęcia'}),
            'description': forms.Textarea(attrs={'class': 'form-control rounded-3', 'rows': 3}),
            'location': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. Tatry, Morskie Oko'}),
            'taken_at': forms.DateInput(attrs={'class': 'form-control rounded-3', 'type': 'date'}),
            'tags': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'krajobraz, góry, złota godzina'}),
            'is_featured': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'sort_order': forms.NumberInput(attrs={'class': 'form-control rounded-3', 'min': 0}),
            'camera': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. Canon EOS R5'}),
            'lens': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. EF 50mm f/1.8'}),
            'focal_length': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. 50mm'}),
            'aperture': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. f/2.8'}),
            'shutter_speed': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. 1/500s'}),
            'iso': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. 400'}),
        }


class AlbumForm(forms.ModelForm):
    class Meta:
        model = Album
        fields = ['name', 'description', 'intro', 'layout', 'cover_photo', 'is_public']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'np. Finlandia 2026, Geocaching...'}),
            'description': forms.TextInput(attrs={'class': 'form-control rounded-3', 'placeholder': 'Jedno zdanie pod tytułem (opcjonalnie)'}),
            'intro': forms.Textarea(attrs={'class': 'form-control rounded-3', 'rows': 5,
                                           'placeholder': 'Kilka akapitów wstępu do serii — oddzielaj je pustą linią.'}),
            'layout': forms.Select(attrs={'class': 'form-select rounded-3'}),
            'cover_photo': forms.Select(attrs={'class': 'form-select rounded-3'}),
            'is_public': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
        labels = {'description': 'Podtytuł', 'cover_photo': 'Zdjęcie okładki'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cover_photo'].required = False
        self.fields['cover_photo'].empty_label = '— pierwsze zdjęcie albumu —'


class PortfolioSiteForm(forms.ModelForm):
    class Meta:
        model = PortfolioSite
        fields = ['title', 'intro', 'is_public', 'show_exif', 'show_location', 'allow_indexing']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control rounded-3'}),
            'intro': forms.Textarea(attrs={'class': 'form-control rounded-3', 'rows': 4}),
            'is_public': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'show_exif': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'show_location': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'allow_indexing': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class LoginForm(AuthenticationForm):
    username = forms.CharField(widget=forms.TextInput(attrs={
        'class': 'form-control form-control-lg',
        'placeholder': 'Nazwa użytkownika lub e-mail'
    }))
    password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'form-control form-control-lg',
        'placeholder': 'Hasło'
    }))


class UserAdminCreateForm(forms.ModelForm):
    """Formularz dodawania nowego użytkownika z poziomu panelu po zalogowaniu."""
    password = forms.CharField(
        label="Hasło",
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Wpisz hasło dla użytkownika'})
    )
    password_confirm = forms.CharField(
        label="Powtórz hasło",
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Powtórz hasło'})
    )
    is_administrator = forms.BooleanField(
        label="Nadaj uprawnienia administratora (Superuser / Staff)",
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )

    class Meta:
        model = User
        fields = ['username', 'email']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'np. anna, marek'}),
            'email': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'opcjonalnie (np. anna@przyklad.pl)'}),
        }

    def clean_username(self):
        username = self.cleaned_data.get('username', '').strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("Użytkownik o takim loginie już istnieje w bazie!")
        return username

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        password_confirm = cleaned_data.get('password_confirm')

        if password and password_confirm and password != password_confirm:
            self.add_error('password_confirm', "Hasła nie są identyczne!")
        elif password:
            candidate = User(username=cleaned_data.get('username', ''), email=cleaned_data.get('email', ''))
            try:
                password_validation.validate_password(password, candidate)
            except forms.ValidationError as e:
                self.add_error('password', e)

        return cleaned_data


class UserAdminPasswordChangeForm(forms.Form):
    """Formularz zmiany hasła użytkownika z poziomu panelu."""
    new_password = forms.CharField(
        label="Nowe hasło",
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Wpisz nowe hasło'})
    )
    new_password_confirm = forms.CharField(
        label="Powtórz nowe hasło",
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Powtórz nowe hasło'})
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get('new_password')
        p2 = cleaned_data.get('new_password_confirm')
        if p1 and p2 and p1 != p2:
            self.add_error('new_password_confirm', "Podane hasła nie są identyczne!")
        elif p1:
            try:
                password_validation.validate_password(p1, self.user)
            except forms.ValidationError as e:
                self.add_error('new_password', e)
        return cleaned_data
