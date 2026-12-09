"""Naprawa tekstów zaimportowanych ze złym kodowaniem (UTF-8 odczytane jako latin-1: „KopiÅ\x84ska” → „Kopińska”)."""

FIELDS = {
    'Person': ['given_names', 'surname', 'birth_surname', 'nickname', 'occupation', 'notes', 'birth_date', 'death_date'],
    'Event': ['title', 'description', 'date'],
    'Family': ['notes', 'marriage_date'],
    'Media': ['title', 'description', 'date'],
    'TreeSettings': ['title'],
}
PLACE_LINKS = [('Person', 'birth_place'), ('Person', 'death_place'), ('Person', 'burial_place'),
               ('Event', 'place'), ('Family', 'marriage_place')]


def fix_text(value):
    if not value or value.isascii():
        return value
    try:
        fixed = value.encode('latin-1').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value  # już poprawne polskie znaki (np. „ł” nie istnieje w latin-1)
    return fixed


def repair(get_model):
    changed = 0
    for model_name, fields in FIELDS.items():
        model = get_model('genealogy', model_name)
        for obj in model.objects.all().iterator():
            updates = {}
            for f in fields:
                old = getattr(obj, f)
                new = fix_text(old)
                if new != old:
                    updates[f] = new
            if updates:
                model.objects.filter(pk=obj.pk).update(**updates)  # bez save(): daty sortowania się nie zmieniają
                changed += 1
    Place = get_model('genealogy', 'Place')
    for place in list(Place.objects.all()):
        new = fix_text(place.name)
        if new == place.name:
            continue
        target = Place.objects.filter(name=new).exclude(pk=place.pk).first()
        if target is None:
            Place.objects.filter(pk=place.pk).update(name=new)
        else:
            # Ponowny import już utworzył poprawne miejsce — przepnij powiązania i usuń zepsute
            for model_name, field in PLACE_LINKS:
                get_model('genealogy', model_name).objects.filter(**{field: place}).update(**{field: target})
            if target.lat is None and place.lat is not None:
                Place.objects.filter(pk=target.pk).update(lat=place.lat, lon=place.lon)
            place.delete()
        changed += 1
    return changed
