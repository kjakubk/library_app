"""Aplikacja na telefon (PWA): manifest, service worker i strona „brak połączenia”.

Instalacja wymaga HTTPS (wymóg przeglądarek dla service workerów).
"""
import json

from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import cache_control

SW_VERSION = '2026-12-09'


@cache_control(max_age=3600)
def manifest(request):
    return JsonResponse({
        'name': 'Gabinet — kolekcje i portfolio',
        'short_name': 'Gabinet',
        'description': 'Domowe kolekcje, wypożyczenia, lista życzeń i portfolio zdjęć.',
        'lang': 'pl',
        'start_url': '/?zrodlo=aplikacja',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#f5f1e8',
        'theme_color': '#24211c',
        'icons': [
            {'src': static('pwa/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'},
            {'src': static('pwa/icon-512.png'), 'sizes': '512x512', 'type': 'image/png'},
            {'src': static('pwa/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
        'shortcuts': [
            {'name': 'Skanuj książkę', 'short_name': 'Skanuj', 'url': reverse('book_create') + '?skanuj=1',
             'icons': [{'src': static('pwa/icon-192.png'), 'sizes': '192x192'}]},
            {'name': 'Lista życzeń', 'url': reverse('wishlist')},
            {'name': 'Wypożyczenia', 'url': reverse('loan_list')},
            {'name': 'Dodaj zdjęcia', 'url': reverse('add_photo')},
        ],
    }, content_type='application/manifest+json', json_dumps_params={'ensure_ascii': False})


SERVICE_WORKER = """
// Gabinet — service worker. Zawsze najpierw sieć (świeże dane po każdym wdrożeniu);
// pamięć podręczna tylko jako zapas, gdy nie ma połączenia.
const CACHE = 'gabinet-%(version)s';
const OFFLINE_URL = '%(offline)s';
const PRECACHE = [OFFLINE_URL, %(precache)s];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (req.mode === 'navigate') {
    // Strony z danymi nie trafiają do pamięci urządzenia — bez sieci pokazujemy stronę „brak połączenia”.
    event.respondWith(fetch(req).catch(() => caches.match(OFFLINE_URL)));
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
        return res;
      }).catch(() => caches.match(req))
    );
  }
});
"""


def service_worker(request):
    precache = [static(p) for p in (
        'vendor/bootstrap/bootstrap.min.css', 'vendor/bootstrap-icons/bootstrap-icons.min.css',
        'css/app.css', 'pwa/icon-192.png', 'favicon.svg',
    )]
    body = SERVICE_WORKER % {
        'version': SW_VERSION,
        'offline': reverse('offline'),
        'precache': ', '.join(json.dumps(p) for p in precache),
    }
    response = HttpResponse(body, content_type='application/javascript; charset=utf-8')
    response['Cache-Control'] = 'no-cache'
    response['Service-Worker-Allowed'] = '/'
    return response


def offline(request):
    return render(request, 'offline.html')
