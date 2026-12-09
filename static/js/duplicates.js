/* Ostrzeżenie „Chyba już to masz” w formularzach kolekcji.
   Sprawdza na bieżąco (także po automatycznym wypełnieniu pól, np. ze skanera ISBN). */
(function () {
    'use strict';
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    document.addEventListener('DOMContentLoaded', function () {
        var box = document.querySelector('[data-dup-check]');
        if (!box || !box.dataset.key || !box.dataset.fields) return;
        var form = box.closest('form');
        if (!form) return;
        form.prepend(box);  // ostrzeżenie na górze formularza, a nie przy polach zakupu
        var list = box.querySelector('[data-dup-list]');
        var fields = box.dataset.fields.split(',');
        var last = null, timer = null;

        function snapshot() {
            var params = new URLSearchParams({ key: box.dataset.key });
            if (box.dataset.exclude) params.set('exclude', box.dataset.exclude);
            var any = false;
            fields.forEach(function (name) {
                var el = form.elements[name];
                var v = el && el.value ? el.value.trim() : '';
                if (v) { params.set(name, v); any = true; }
            });
            return any ? params.toString() : '';
        }

        function check() {
            var q = snapshot();
            if (q === last) return;
            last = q;
            if (!q) { box.classList.add('d-none'); return; }
            fetch(box.dataset.url + '?' + q, { credentials: 'same-origin' })
                .then(function (r) { return r.ok ? r.json() : { matches: [] }; })
                .then(function (data) {
                    var m = data.matches || [];
                    if (!m.length) { box.classList.add('d-none'); return; }
                    list.innerHTML = m.map(function (d) {
                        return '<a href="' + esc(d.url) + '" target="_blank" rel="noopener">' + esc(d.title) +
                            (d.meta ? ' — ' + esc(d.meta) : '') + ' (' + esc(d.number) + ')</a>';
                    }).join(', ');
                    box.classList.remove('d-none');
                })
                .catch(function () {});
        }

        form.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(check, 500); });
        form.addEventListener('change', check);
        // Pola wypełniane przez skrypty (np. dane z ISBN) nie wysyłają zdarzeń — sprawdzamy co 1,5 s
        setInterval(check, 1500);
        last = snapshot();  // stan początkowy już sprawdził serwer
    });
})();
