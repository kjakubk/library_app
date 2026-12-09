"""Łączenie dwóch wpisów tej samej osoby: zostaje `keep`, dane z `drop` uzupełniają puste pola,
wydarzenia/zdjęcia/rodziny/dzieci przechodzą na `keep`, a powtórzone rodziny są scalane."""
from django.db import transaction
from django.db.models import Q

from .models import ChildLink, DismissedDuplicate, Event, Family, Media, TreeSettings

TEXT_FIELDS = ['given_names', 'surname', 'birth_surname', 'nickname', 'birth_date', 'death_date', 'occupation']
FK_FIELDS = ['birth_place', 'death_place', 'burial_place']


def _merge_family(keep, drop):
    """Dwie rodziny tych samych partnerów → jedna."""
    for link in list(drop.child_links.all()):
        if keep.child_links.filter(child_id=link.child_id).exists():
            link.delete()
        else:
            link.family = keep
            link.save(update_fields=['family'])
    if not keep.marriage_date and drop.marriage_date:
        keep.marriage_date = drop.marriage_date
    if not keep.marriage_place_id and drop.marriage_place_id:
        keep.marriage_place_id = drop.marriage_place_id
    if drop.notes and drop.notes not in keep.notes:
        keep.notes = '\n\n'.join(x for x in (keep.notes, drop.notes) if x)
    keep.divorced = keep.divorced or drop.divorced
    keep.save()
    drop.delete()


def _dedupe_families(person):
    """Scal rodziny, w których `person` ma tego samego partnera (albo obie są bez partnera i bez dzieci)."""
    fams = list(Family.objects.filter(Q(partner1=person) | Q(partner2=person)).order_by('pk'))
    by_partner = {}
    for fam in fams:
        other = fam.partner2_id if fam.partner1_id == person.pk else fam.partner1_id
        if other is None:
            continue
        if other in by_partner:
            _merge_family(by_partner[other], fam)
        else:
            by_partner[other] = fam
    # rodziny pochodzenia: dwie rodziny z tymi samymi rodzicami
    parent_fams = {}
    for link in list(ChildLink.objects.filter(child=person).select_related('family')):
        key = frozenset(x for x in (link.family.partner1_id, link.family.partner2_id) if x)
        if not key:
            continue
        if key in parent_fams and parent_fams[key].pk != link.family_id:
            _merge_family(parent_fams[key], link.family)
        else:
            parent_fams[key] = link.family


@transaction.atomic
def merge_people(keep, drop):
    if keep.pk == drop.pk:
        raise ValueError('To ta sama osoba.')
    for f in TEXT_FIELDS:
        if not getattr(keep, f) and getattr(drop, f):
            setattr(keep, f, getattr(drop, f))
    for f in FK_FIELDS:
        if not getattr(keep, f + '_id') and getattr(drop, f + '_id'):
            setattr(keep, f + '_id', getattr(drop, f + '_id'))
    if keep.sex == 'U' and drop.sex != 'U':
        keep.sex = drop.sex
    if drop.notes and drop.notes not in keep.notes:
        keep.notes = '\n\n'.join(x for x in (keep.notes, drop.notes) if x)
    if not keep.photo and drop.photo:
        keep.photo = drop.photo.name
    keep.is_living = keep.is_living and drop.is_living
    if not keep.gedcom_id:
        keep.gedcom_id = drop.gedcom_id
    keep.save()

    Event.objects.filter(person=drop).update(person=keep)
    Media.objects.filter(person=drop).update(person=keep)
    for media in Media.objects.filter(people=drop):
        media.people.remove(drop)
        if media.person_id != keep.pk:
            media.people.add(keep)
    Family.objects.filter(partner1=drop).update(partner1=keep)
    Family.objects.filter(partner2=drop).update(partner2=keep)
    for link in list(ChildLink.objects.filter(child=drop)):
        if ChildLink.objects.filter(family_id=link.family_id, child=keep).exists():
            link.delete()
        else:
            link.child = keep
            link.save(update_fields=['child'])
    # rodzina, w której keep byłby partnerem samego siebie (np. scalenie małżonków) — wyczyść
    Family.objects.filter(partner1=keep, partner2=keep).update(partner2=None)
    _dedupe_families(keep)

    TreeSettings.objects.filter(home_person=drop).update(home_person=keep)
    DismissedDuplicate.objects.filter(Q(person_a=drop) | Q(person_b=drop)).delete()
    drop.delete()
    return keep


def dismiss(a, b):
    x, y = sorted((a.pk, b.pk))
    DismissedDuplicate.objects.get_or_create(person_a_id=x, person_b_id=y)
