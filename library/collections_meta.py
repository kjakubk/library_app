"""
Wspólny opis kolekcji: nazwa, ikona, kolor akcentu, prefiks numeru katalogowego, adresy.
Używany przez nawigację, stronę główną i wyszukiwarkę globalną.
"""
from .models import Antique, BoardGame, Book, ConsoleHardware, DigitalGame, Porcelain, VideoGame, VinylRecord

COLLECTIONS = [
    {
        'key': 'book', 'model': Book, 'name': 'Książki', 'icon': 'bi-book', 'prefix': 'KSI',
        'list_url': 'book_list', 'add_url': 'book_create', 'path': '/kolekcje/ksiazki',
        'date_field': 'date_added', 'images': ['image'],
        'title': lambda o: o.title or 'Bez tytułu', 'meta': lambda o: o.authors or '',
        'search': ['title', 'authors', 'isbn', 'publisher'],
        'detail_url': ('book_detail', True),
    },
    {
        'key': 'vinyl', 'model': VinylRecord, 'name': 'Płyty winylowe', 'icon': 'bi-vinyl', 'prefix': 'WIN',
        'list_url': 'vinyl_list', 'add_url': 'vinyl_create', 'path': '/kolekcje/winyle',
        'date_field': 'created_at', 'images': ['front_cover', 'back_cover'],
        'title': lambda o: o.title, 'meta': lambda o: o.artist,
        'search': ['artist', 'title', 'label'],
        'detail_url': ('vinyl_edit', True),
    },
    {
        'key': 'porcelain', 'model': Porcelain, 'name': 'Porcelana', 'icon': 'bi-cup-hot', 'prefix': 'POR',
        'list_url': 'porcelain_list', 'add_url': 'porcelain_create', 'path': '/kolekcje/porcelana',
        'date_field': 'created_at', 'images': ['image_1', 'signature_image'],
        'title': lambda o: o.name, 'meta': lambda o: o.signature or o.style or '',
        'search': ['name', 'signature', 'style'],
        'detail_url': ('porcelain_edit', True),
    },
    {
        'key': 'videogame', 'model': VideoGame, 'name': 'Gry wideo', 'icon': 'bi-controller', 'prefix': 'GRY',
        'list_url': 'video_game_list', 'add_url': 'video_game_create', 'path': '/kolekcje/gry-wideo',
        'date_field': 'created_at', 'images': ['cover_image', 'media_image'],
        'title': lambda o: o.title, 'meta': lambda o: o.platform or '',
        'search': ['title', 'platform', 'genre'],
        'detail_url': ('video_game_edit', True),
    },
    {
        'key': 'digital', 'model': DigitalGame, 'name': 'Gry cyfrowe', 'icon': 'bi-cloud', 'prefix': 'CYF',
        'list_url': 'digital_game_list', 'add_url': 'digital_game_create', 'path': '/kolekcje/gry-cyfrowe',
        'date_field': 'created_at', 'images': ['cover_image'],
        'title': lambda o: o.title, 'meta': lambda o: o.platform or '',
        'search': ['title', 'platform', 'genre'],
        'detail_url': ('digital_game_edit', True),
    },
    {
        'key': 'boardgame', 'model': BoardGame, 'name': 'Gry planszowe', 'icon': 'bi-dice-5', 'prefix': 'PLA',
        'list_url': 'board_game_list', 'add_url': 'board_game_create', 'path': '/kolekcje/planszowki',
        'date_field': 'created_at', 'images': ['box_image', 'board_image'],
        'title': lambda o: o.title, 'meta': lambda o: o.publisher or o.category or '',
        'search': ['title', 'publisher', 'category'],
        'detail_url': ('board_game_edit', True),
    },
    {
        'key': 'console', 'model': ConsoleHardware, 'name': 'Konsole i akcesoria', 'icon': 'bi-joystick', 'prefix': 'KON',
        'list_url': 'console_list', 'add_url': 'console_create', 'path': '/kolekcje/konsole',
        'date_field': 'created_at', 'images': ['image'],
        'title': lambda o: o.name, 'meta': lambda o: o.manufacturer or o.category or '',
        'search': ['name', 'manufacturer', 'category'],
        'detail_url': ('console_update', True),
    },
    {
        'key': 'antique', 'model': Antique, 'name': 'Antyki', 'icon': 'bi-hourglass-split', 'prefix': 'ANT',
        'list_url': 'antique_list', 'add_url': 'antique_create', 'path': '/kolekcje/antyki',
        'date_field': 'created_at', 'images': ['image'],
        'title': lambda o: o.name, 'meta': lambda o: o.material or o.style or '',
        'search': ['name', 'material', 'style'],
        'detail_url': ('antique_update', True),
    },
]

BY_KEY = {c['key']: c for c in COLLECTIONS}


def first_image(obj, fields):
    for f in fields:
        img = getattr(obj, f, None)
        if img:
            return img
    return None


def collection_for_path(path):
    for c in COLLECTIONS:
        if path.startswith(c['path']):
            return c
    return None
