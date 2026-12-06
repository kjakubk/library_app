/* Portfolio zdjęć: przeglądarka pełnoekranowa, zaznaczanie, „pokaż więcej”, układanie kolejności.
   Bez zależności (Sortable tylko do układania kolejności, jeśli jest załadowany). */
(function () {
    'use strict';

    var LABELS = {
        prev: 'Poprzednie zdjęcie', next: 'Następne zdjęcie', close: 'Zamknij', info: 'Informacje o zdjęciu',
        date: 'Data', place: 'Miejsce', camera: 'Aparat', lens: 'Obiektyw', exif: 'Ustawienia', album: 'Album',
        edit: 'Edytuj opis', original: 'Pobierz oryginał', untitled: 'Bez tytułu'
    };

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    /* ------------------------------------------------------------------ przeglądarka */
    var lb, img, panel, counter, items = [], index = -1, touchX = null, touchY = null;

    function buildLightbox() {
        lb = document.createElement('div');
        lb.className = 'lb';
        lb.setAttribute('role', 'dialog');
        lb.setAttribute('aria-modal', 'true');
        lb.setAttribute('aria-label', 'Podgląd zdjęcia');
        var narrow = window.matchMedia('(max-width: 991.98px)').matches;
        if (narrow || localStorage.getItem('lbPanel') === 'off') lb.classList.add('no-panel');
        lb.innerHTML =
            '<div class="lb-stage">' +
            '<span class="lb-counter"></span>' +
            '<button class="lb-btn lb-prev" type="button" aria-label="' + LABELS.prev + '"><i class="bi bi-chevron-left"></i></button>' +
            '<img alt="">' +
            '<button class="lb-btn lb-next" type="button" aria-label="' + LABELS.next + '"><i class="bi bi-chevron-right"></i></button>' +
            '<button class="lb-btn lb-info-btn" type="button" aria-label="' + LABELS.info + '" title="Informacje (i)"><i class="bi bi-info-lg"></i></button>' +
            '<button class="lb-btn lb-close" type="button" aria-label="' + LABELS.close + '" title="Zamknij (Esc)"><i class="bi bi-x-lg"></i></button>' +
            '</div><aside class="lb-panel"></aside>';
        document.body.appendChild(lb);
        img = lb.querySelector('img');
        panel = lb.querySelector('.lb-panel');
        counter = lb.querySelector('.lb-counter');
        lb.querySelector('.lb-prev').addEventListener('click', function () { show(index - 1); });
        lb.querySelector('.lb-next').addEventListener('click', function () { show(index + 1); });
        lb.querySelector('.lb-close').addEventListener('click', close);
        lb.querySelector('.lb-info-btn').addEventListener('click', togglePanel);
        lb.querySelector('.lb-stage').addEventListener('click', function (e) { if (e.target === this) close(); });
        img.addEventListener('load', function () { img.classList.remove('loading'); });

        var stage = lb.querySelector('.lb-stage');
        stage.addEventListener('touchstart', function (e) {
            if (e.touches.length !== 1) return;
            touchX = e.touches[0].clientX; touchY = e.touches[0].clientY;
        }, { passive: true });
        stage.addEventListener('touchend', function (e) {
            if (touchX === null) return;
            var dx = e.changedTouches[0].clientX - touchX, dy = e.changedTouches[0].clientY - touchY;
            touchX = null;
            if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) show(index + (dx < 0 ? 1 : -1));
            else if (dy > 90 && Math.abs(dy) > Math.abs(dx)) close();
        });
    }

    function togglePanel() {
        lb.classList.toggle('no-panel');
        try { localStorage.setItem('lbPanel', lb.classList.contains('no-panel') ? 'off' : 'on'); } catch (e) {}
    }

    function collect() {
        items = Array.prototype.slice.call(document.querySelectorAll('[data-lb]'));
    }

    function row(label, value) {
        return value ? '<dt>' + label + '</dt><dd>' + esc(value) + '</dd>' : '';
    }

    function renderPanel(d) {
        var html = '<h2>' + esc(d.title || LABELS.untitled) + '</h2>';
        if (d.desc) html += '<div class="lb-desc">' + esc(d.desc) + '</div>';
        html += '<dl>' + row(LABELS.date, d.date) + row(LABELS.place, d.place) + row(LABELS.camera, d.camera) +
            row(LABELS.lens, d.lens) + row(LABELS.exif, d.exif) + '</dl>';
        if (d.album) html += '<p class="mt-3 mb-1 small">' + LABELS.album + ': <a href="' + esc(d.albumUrl) + '">' + esc(d.album) + '</a></p>';
        if (d.edit || d.original) {
            html += '<div class="d-flex flex-wrap gap-2 mt-3">';
            if (d.edit) html += '<a class="btn btn-sm btn-outline-light" href="' + esc(d.edit) + '?next=' + encodeURIComponent(location.pathname + location.search) + '"><i class="bi bi-pencil me-1"></i>' + LABELS.edit + '</a>';
            if (d.original) html += '<a class="btn btn-sm btn-outline-light" href="' + esc(d.original) + '" download><i class="bi bi-download me-1"></i>' + LABELS.original + '</a>';
            html += '</div>';
        }
        panel.innerHTML = html;
    }

    function preload(i) {
        var el = items[i];
        if (!el) return;
        var p = new Image();
        p.sizes = '100vw';
        p.srcset = el.dataset.srcset || '';
        p.src = el.dataset.src;
    }

    function show(i) {
        if (!items.length) return;
        index = (i + items.length) % items.length;
        var d = items[index].dataset;
        img.classList.add('loading');
        img.sizes = '100vw';
        img.srcset = d.srcset || '';
        img.src = d.src;
        img.alt = d.title || '';
        lb.style.setProperty('--c', d.color || '#111');
        counter.textContent = (index + 1) + ' / ' + items.length;
        renderPanel(d);
        preload(index + 1);
        preload(index - 1);
        if (history.replaceState) history.replaceState(null, '', '#z-' + d.id);
    }

    function open(el) {
        if (!lb) buildLightbox();
        collect();
        var i = items.indexOf(el);
        if (i < 0) return;
        lb.classList.add('open');
        document.documentElement.style.overflow = 'hidden';
        show(i);
        lb.querySelector('.lb-close').focus({ preventScroll: true });
    }

    function close() {
        if (!lb || !lb.classList.contains('open')) return;
        lb.classList.remove('open');
        document.documentElement.style.overflow = '';
        var current = items[index];
        if (history.replaceState) history.replaceState(null, '', location.pathname + location.search);
        if (current) current.focus({ preventScroll: false });
    }

    document.addEventListener('keydown', function (e) {
        if (!lb || !lb.classList.contains('open')) return;
        if (e.key === 'Escape') close();
        else if (e.key === 'ArrowRight') show(index + 1);
        else if (e.key === 'ArrowLeft') show(index - 1);
        else if (e.key === 'i' || e.key === 'I') togglePanel();
    });

    document.addEventListener('click', function (e) {
        var link = e.target.closest('[data-lb]');
        if (!link || e.metaKey || e.ctrlKey || e.shiftKey) return;
        if (document.body.classList.contains('selecting') || document.body.classList.contains('sorting')) return;
        e.preventDefault();
        open(link);
    });

    function openFromHash() {
        var m = /^#z-(\d+)$/.exec(location.hash);
        if (!m) return;
        var el = document.querySelector('[data-lb][data-id="' + m[1] + '"]');
        if (el) open(el);
    }

    /* ------------------------------------------------------------------ zaznaczanie */
    function updateSelection() {
        var checked = document.querySelectorAll('.jselect input:checked');
        document.querySelectorAll('.jitem').forEach(function (fig) {
            var box = fig.querySelector('.jselect input');
            fig.classList.toggle('is-selected', !!(box && box.checked));
        });
        document.querySelectorAll('[data-selected-count]').forEach(function (el) { el.textContent = checked.length; });
    }

    document.addEventListener('click', function (e) {
        var toggle = e.target.closest('[data-toggle-select]');
        if (toggle) {
            var on = document.body.classList.toggle('selecting');
            toggle.classList.toggle('active', on);
            if (!on) document.querySelectorAll('.jselect input').forEach(function (b) { b.checked = false; });
            updateSelection();
            return;
        }
        if (!document.body.classList.contains('selecting')) return;
        var all = e.target.closest('[data-select-all]');
        if (all) {
            var boxes = document.querySelectorAll('.jselect input');
            var anyUnchecked = Array.prototype.some.call(boxes, function (b) { return !b.checked; });
            boxes.forEach(function (b) { b.checked = anyUnchecked; });
            updateSelection();
            return;
        }
        var fig = e.target.closest('.jitem');
        if (fig && !e.target.matches('.jselect input')) {
            e.preventDefault();
            var box = fig.querySelector('.jselect input');
            if (box) box.checked = !box.checked;
            updateSelection();
        }
    });
    document.addEventListener('change', function (e) { if (e.target.matches('.jselect input')) updateSelection(); });

    document.addEventListener('change', function (e) {
        if (!e.target.matches('[data-bulk-action]')) return;
        var form = e.target.form;
        form.querySelectorAll('[data-bulk-field]').forEach(function (el) {
            el.classList.toggle('d-none', el.getAttribute('data-bulk-field').split(' ').indexOf(e.target.value) < 0);
        });
        var target = form.querySelector('[name="album"]');
        if (target) form.querySelector('[data-new-album]').classList.toggle('d-none', !(e.target.value === 'album' && target.value === 'nowy'));
    });
    document.addEventListener('change', function (e) {
        if (!e.target.matches('.bulk-bar [name="album"]')) return;
        e.target.form.querySelector('[data-new-album]').classList.toggle('d-none', e.target.value !== 'nowy');
    });
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!form.matches('[data-bulk-form]')) return;
        var action = form.querySelector('[data-bulk-action]').value;
        var count = document.querySelectorAll('.jselect input:checked').length;
        if (!count) { e.preventDefault(); alert('Zaznacz najpierw zdjęcia.'); return; }
        if (action === 'delete' && !confirm('Usunąć ' + count + ' zdjęć? Tego nie da się cofnąć.')) e.preventDefault();
    });

    /* ------------------------------------------------------------------ pokaż więcej */
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-load-more]');
        if (!btn) return;
        e.preventDefault();
        btn.disabled = true;
        var label = btn.innerHTML;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Wczytuję…';
        fetch(btn.getAttribute('data-load-more'), { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
            .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
            .then(function (html) {
                var tmp = document.createElement('div');
                tmp.innerHTML = html;
                var grid = document.querySelector(btn.getAttribute('data-target'));
                var next = tmp.querySelector('[data-next-page]');
                tmp.querySelectorAll('.jitem').forEach(function (el) { grid.appendChild(el); });
                markLoaded(grid);
                if (next && next.getAttribute('data-next-page')) {
                    btn.setAttribute('data-load-more', next.getAttribute('data-next-page'));
                    btn.disabled = false;
                    btn.innerHTML = label;
                } else {
                    btn.closest('[data-load-more-wrap]').remove();
                }
                updateSelection();
            })
            .catch(function () { btn.disabled = false; btn.innerHTML = label; });
    });

    function markLoaded(root) {
        (root || document).querySelectorAll('img[loading="lazy"]').forEach(function (im) {
            if (im.complete) im.classList.add('loaded');
            else im.addEventListener('load', function () { im.classList.add('loaded'); }, { once: true });
        });
    }

    /* ------------------------------------------------------------------ układanie kolejności */
    function csrf() {
        var m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
        if (m) return decodeURIComponent(m[1]);
        var input = document.querySelector('[name=csrfmiddlewaretoken]');
        return input ? input.value : '';
    }

    var sortable = null;
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-sort-toggle]');
        if (!btn) return;
        var grid = document.querySelector(btn.getAttribute('data-sort-toggle'));
        var url = btn.getAttribute('data-sort-url');
        if (!sortable) {
            if (!window.Sortable) { alert('Brak biblioteki do przeciągania.'); return; }
            document.body.classList.add('sorting');
            sortable = new window.Sortable(grid, { animation: 150, draggable: btn.getAttribute('data-sort-items') || '.jitem' });
            btn.dataset.label = btn.innerHTML;
            btn.innerHTML = '<i class="bi bi-check2 me-1"></i>Zapisz kolejność';
            btn.classList.add('btn-primary');
            return;
        }
        var ids = Array.prototype.map.call(grid.querySelectorAll('[data-sort-id]'), function (el) { return el.getAttribute('data-sort-id'); });
        btn.disabled = true;
        fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify({ ids: ids })
        }).then(function (r) { return r.json(); }).then(function () {
            sortable.destroy(); sortable = null;
            document.body.classList.remove('sorting');
            btn.disabled = false;
            btn.innerHTML = '<i class="bi bi-check2-all me-1"></i>Zapisano';
            btn.classList.remove('btn-primary');
            setTimeout(function () { btn.innerHTML = btn.dataset.label; }, 1800);
        }).catch(function () { btn.disabled = false; alert('Nie udało się zapisać kolejności.'); });
    });

    /* ------------------------------------------------------------------ kopiowanie linków */
    document.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-copy]');
        if (!btn) return;
        var text = btn.getAttribute('data-copy');
        var done = function () { var old = btn.innerHTML; btn.innerHTML = '<i class="bi bi-check2 me-1"></i>Skopiowano'; setTimeout(function () { btn.innerHTML = old; }, 1500); };
        if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done);
        else { var t = document.createElement('textarea'); t.value = text; document.body.appendChild(t); t.select(); try { document.execCommand('copy'); done(); } catch (x) {} t.remove(); }
    });

    document.addEventListener('click', function (e) {
        if (document.body.classList.contains('sorting') && e.target.closest('[data-sort-id]')) e.preventDefault();
    }, true);

    document.addEventListener('DOMContentLoaded', function () {
        markLoaded();
        openFromHash();
    });
    window.addEventListener('hashchange', openFromHash);
})();
