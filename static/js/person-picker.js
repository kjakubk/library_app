/* Wybór osoby z drzewa wyszukiwarką (zamiast listy tysięcy osób).
   <div data-person-picker data-search="/drzewo/szukaj/" data-name="existing" data-value="12" data-label="Jan Kowalski (1900–1970)"></div>
   Tworzy pole tekstowe z podpowiedziami i ukryte pole <input name="…"> z identyfikatorem osoby.
   data-submit="1" — wysyła formularz od razu po wyborze. */
(function () {
    'use strict';
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function init(box) {
        var hidden = box.querySelector('input[type=hidden]');
        if (!hidden) {
            hidden = document.createElement('input');
            hidden.type = 'hidden'; hidden.name = box.dataset.name;
            box.appendChild(hidden);
        }
        if (box.dataset.value) hidden.value = box.dataset.value;
        box.classList.add('pp');
        box.insertAdjacentHTML('afterbegin',
            '<div class="pp-field"><i class="bi bi-search"></i><input type="search" class="form-control" autocomplete="off" placeholder="' +
            esc(box.dataset.placeholder || 'Wpisz imię lub nazwisko…') + '"><button type="button" class="pp-clear" aria-label="Wyczyść" hidden><i class="bi bi-x-lg"></i></button></div>' +
            '<div class="ft-results pp-results" hidden></div>');
        var input = box.querySelector('input[type=search]'), results = box.querySelector('.pp-results'), clear = box.querySelector('.pp-clear');
        if (box.dataset.label) { input.value = box.dataset.label; clear.hidden = false; }
        var timer, seq = 0, active = -1;
        function close() { results.hidden = true; active = -1; }
        function choose(btn) {
            if (!btn) return;
            hidden.value = btn.dataset.id;
            input.value = btn.dataset.label;
            clear.hidden = false;
            close();
            hidden.dispatchEvent(new Event('change', { bubbles: true }));
            if (box.dataset.submit) box.closest('form').submit();
        }
        clear.addEventListener('click', function () { hidden.value = ''; input.value = ''; clear.hidden = true; input.focus(); });
        input.addEventListener('input', function () {
            hidden.value = '';
            clear.hidden = !input.value;
            clearTimeout(timer);
            var q = input.value.trim();
            if (q.length < 2) { close(); return; }
            timer = setTimeout(function () {
                var my = ++seq;
                fetch(box.dataset.search + '?q=' + encodeURIComponent(q), { credentials: 'same-origin' })
                    .then(function (r) { return r.json(); }).then(function (d) {
                        if (my !== seq) return;
                        var exclude = box.dataset.exclude;
                        var list = d.results.filter(function (n) { return String(n.id) !== exclude; });
                        results.innerHTML = list.length ? list.map(function (n) {
                            var label = n.name + (n.years ? ' (' + n.years + ')' : '');
                            var avatar = n.photo ? '<img src="' + esc(n.photo) + '" alt="">' : esc(n.initials);
                            return '<button type="button" class="ft-result sex-' + esc(n.sex) + '" data-id="' + n.id + '" data-label="' + esc(label) + '">' +
                                '<span class="ft-avatar">' + avatar + '</span><span class="min-w-0"><span class="d-block text-truncate fw-semibold">' + esc(n.name) +
                                '</span><small class="text-muted">' + esc(n.years || '') + (n.birth_place ? ' · ' + esc(n.birth_place) : '') + '</small></span></button>';
                        }).join('') : '<div class="ft-noresult">Nikogo nie znaleziono</div>';
                        results.hidden = false; active = -1;
                    });
            }, 180);
        });
        input.addEventListener('keydown', function (e) {
            var items = results.querySelectorAll('.ft-result');
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault();
                if (!items.length) return;
                active = (active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
                items.forEach(function (x, i) { x.classList.toggle('active', i === active); });
            } else if (e.key === 'Enter' && !results.hidden) {
                e.preventDefault();
                choose(items[active >= 0 ? active : 0]);
            } else if (e.key === 'Escape') { close(); }
        });
        results.addEventListener('mousedown', function (e) { e.preventDefault(); });
        results.addEventListener('click', function (e) { choose(e.target.closest('.ft-result')); });
        input.addEventListener('blur', function () { setTimeout(close, 150); });
    }

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('[data-person-picker]').forEach(init);
    });
})();
