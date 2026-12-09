/* Mała mapa OpenStreetMap bez zewnętrznych bibliotek: kafelki, przesuwanie, zoom i grupowanie zdjęć.
   Dane: <script id="mapPoints" type="application/json">[{lat, lon, title, thumb, date, url}, …]</script> */
(function () {
    'use strict';
    var TILE = 256, MIN_Z = 2, MAX_Z = 18, CLUSTER_PX = 46;
    // Serwery kafelków: pierwszy z ustawień (MAP_TILE_URL), potem zapasowe. {s} = a/b/c, {z}/{x}/{y} = kafelek.
    var FALLBACK_TILES = [
        { url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', attr: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>' },
        { url: 'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png', attr: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>, © <a href="https://carto.com/attributions" target="_blank" rel="noopener">CARTO</a>' }
    ];

    function project(lat, lon, z) {
        var s = TILE * Math.pow(2, z);
        var sin = Math.sin(lat * Math.PI / 180);
        return {
            x: (lon + 180) / 360 * s,
            y: (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * s
        };
    }

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function init(el, points) {
        var sources = FALLBACK_TILES.slice();
        var custom = el.getAttribute('data-tiles');
        if (custom) sources.unshift({ url: custom, attr: el.getAttribute('data-tiles-attr') || FALLBACK_TILES[0].attr });
        var source = 0, loadedCount = 0, failedCount = 0;

        el.innerHTML = '<div class="mm-tiles"></div><div class="mm-pins"></div>' +
            '<div class="mm-zoom"><button type="button" aria-label="Przybliż">+</button><button type="button" aria-label="Oddal">−</button></div>' +
            '<div class="mm-attr"></div><div class="mm-note" hidden></div>';
        var tilesEl = el.querySelector('.mm-tiles'), pinsEl = el.querySelector('.mm-pins');
        var attrEl = el.querySelector('.mm-attr'), noteEl = el.querySelector('.mm-note');
        attrEl.innerHTML = sources[0].attr;

        function tileUrl(z, x, y) {
            return sources[source].url.replace('{s}', 'abc'[(x + y) % 3]).replace('{z}', z).replace('{x}', x).replace('{y}', y);
        }

        function onTileLoad() {
            loadedCount++;
            noteEl.hidden = true;
        }

        function onTileError() {
            failedCount++;
            // Żaden kafelek się nie wczytał, a kilka już odmówiło — przełącz na zapasowy serwer.
            if (!loadedCount && failedCount >= 4) {
                if (source < sources.length - 1) {
                    source++;
                    failedCount = 0;
                    attrEl.innerHTML = sources[source].attr;
                    draw();
                } else {
                    noteEl.hidden = false;
                    noteEl.textContent = 'Nie udało się wczytać podkładu mapy (serwer kafelków odrzuca połączenie albo brak internetu). Zdjęcia są pokazane na pustym tle.';
                }
            }
        }
        var popup = null;
        var z, cx, cy; // środek widoku w pikselach świata na poziomie z

        function fit() {
            var w = el.clientWidth, h = el.clientHeight;
            for (z = MAX_Z - 3; z > MIN_Z; z--) {
                var xs = points.map(function (p) { return project(p.lat, p.lon, z); });
                var minX = Math.min.apply(null, xs.map(function (p) { return p.x; })), maxX = Math.max.apply(null, xs.map(function (p) { return p.x; }));
                var minY = Math.min.apply(null, xs.map(function (p) { return p.y; })), maxY = Math.max.apply(null, xs.map(function (p) { return p.y; }));
                if (maxX - minX < w - 120 && maxY - minY < h - 120) { cx = (minX + maxX) / 2; cy = (minY + maxY) / 2; return; }
            }
            var c = project(points[0].lat, points[0].lon, z); cx = c.x; cy = c.y;
        }

        function draw() {
            var w = el.clientWidth, h = el.clientHeight, n = Math.pow(2, z);
            var left = cx - w / 2, top = cy - h / 2;
            var x0 = Math.floor(left / TILE), y0 = Math.floor(top / TILE);
            var x1 = Math.floor((left + w) / TILE), y1 = Math.floor((top + h) / TILE);
            var frag = document.createDocumentFragment();
            for (var tx = x0; tx <= x1; tx++) {
                for (var ty = y0; ty <= y1; ty++) {
                    if (ty < 0 || ty >= n) continue;
                    var wx = ((tx % n) + n) % n;
                    var im = document.createElement('img');
                    im.alt = '';
                    im.draggable = false;
                    // Serwery OpenStreetMap wymagają nagłówka Referer, a aplikacja domyślnie go nie wysyła
                    // (Referrer-Policy: same-origin) — dla kafelków wysyłamy sam adres strony głównej.
                    im.referrerPolicy = 'strict-origin-when-cross-origin';
                    im.decoding = 'async';
                    im.onload = onTileLoad;
                    im.onerror = onTileError;
                    im.src = tileUrl(z, wx, ty);
                    im.style.left = Math.round(tx * TILE - left) + 'px';
                    im.style.top = Math.round(ty * TILE - top) + 'px';
                    frag.appendChild(im);
                }
            }
            tilesEl.replaceChildren(frag);

            // Grupowanie bliskich zdjęć w jeden znacznik
            var clusters = [];
            points.forEach(function (p) {
                var pt = project(p.lat, p.lon, z);
                var sx = pt.x - left, sy = pt.y - top;
                var c = null;
                for (var i = 0; i < clusters.length; i++) {
                    if (Math.abs(clusters[i].x - sx) < CLUSTER_PX && Math.abs(clusters[i].y - sy) < CLUSTER_PX) { c = clusters[i]; break; }
                }
                if (c) c.items.push(p); else clusters.push({ x: sx, y: sy, items: [p] });
            });
            var pins = document.createDocumentFragment();
            clusters.forEach(function (c) {
                if (c.x < -60 || c.y < -60 || c.x > w + 60 || c.y > h + 60) return;
                var b = document.createElement('button');
                b.type = 'button';
                b.className = 'mm-pin';
                b.style.left = c.x + 'px';
                b.style.top = c.y + 'px';
                if (c.items[0].thumb) b.style.backgroundImage = 'url("' + c.items[0].thumb + '")';
                else b.classList.add('mm-pin-plain');  // punkt bez zdjęcia (np. miejsce w drzewie genealogicznym)
                b.setAttribute('aria-label', c.items.length + ' × ' + c.items[0].title);
                if (c.items.length > 1) b.innerHTML = '<span>' + c.items.length + '</span>';
                b.addEventListener('click', function (e) { e.stopPropagation(); showPopup(c); });
                pins.appendChild(b);
            });
            pinsEl.replaceChildren(pins);
            if (popup) { popup.remove(); popup = null; }
        }

        function showPopup(c) {
            if (popup) popup.remove();
            popup = document.createElement('div');
            popup.className = 'mm-popup';
            popup.style.left = c.x + 'px';
            popup.style.top = c.y + 'px';
            var first = c.items[0];
            popup.innerHTML = '<div class="small fw-semibold mb-1 text-truncate">' + esc(first.title) +
                (c.items.length > 1 ? ' <span class="text-muted fw-normal">+ ' + (c.items.length - 1) + '</span>' : '') + '</div>' +
                (first.thumb ? '<div class="mm-strip">' + c.items.slice(0, 30).map(function (p) {
                    return '<a href="' + esc(p.url) + '" title="' + esc(p.title + (p.date ? ' · ' + p.date : '')) + '"><img src="' + esc(p.thumb) + '" alt=""></a>';
                }).join('') + '</div>' : '<div class="mm-list">' + c.items.slice(0, 40).map(function (p) {
                    // Punkty bez zdjęć (np. miejsca z drzewa): lista linków
                    return '<a href="' + esc(p.url) + '"><span>' + esc(p.title) + '</span>' + (p.date ? '<small>' + esc(p.date) + '</small>' : '') + '</a>';
                }).join('') + '</div>');
            popup.addEventListener('mousedown', function (e) { e.stopPropagation(); });
            popup.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
            el.appendChild(popup);
        }

        function zoomAt(delta, px, py) {
            var nz = Math.max(MIN_Z, Math.min(MAX_Z, z + delta));
            if (nz === z) return;
            var w = el.clientWidth, h = el.clientHeight;
            px = px == null ? w / 2 : px; py = py == null ? h / 2 : py;
            var f = Math.pow(2, nz - z);
            var wx = cx - w / 2 + px, wy = cy - h / 2 + py;
            cx = wx * f - px + w / 2;
            cy = wy * f - py + h / 2;
            z = nz;
            draw();
        }

        var btns = el.querySelectorAll('.mm-zoom button');
        btns[0].addEventListener('click', function (e) { e.stopPropagation(); zoomAt(1); });
        btns[1].addEventListener('click', function (e) { e.stopPropagation(); zoomAt(-1); });
        el.addEventListener('wheel', function (e) {
            e.preventDefault();
            var r = el.getBoundingClientRect();
            zoomAt(e.deltaY < 0 ? 1 : -1, e.clientX - r.left, e.clientY - r.top);
        }, { passive: false });
        el.addEventListener('dblclick', function (e) {
            var r = el.getBoundingClientRect();
            zoomAt(1, e.clientX - r.left, e.clientY - r.top);
        });

        // Przesuwanie myszą i palcem (Pointer Events), szczypanie dwoma palcami = zoom
        var drag = null, pointers = {}, pinchDist = null;
        el.addEventListener('pointerdown', function (e) {
            if (e.target.closest('.mm-pin, .mm-zoom, .mm-popup, .mm-attr')) return;
            pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
            el.setPointerCapture(e.pointerId);
            drag = { x: e.clientX, y: e.clientY, cx: cx, cy: cy, moved: false };
            el.classList.add('dragging');
        });
        el.addEventListener('pointermove', function (e) {
            if (!pointers[e.pointerId]) return;
            pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
            var ids = Object.keys(pointers);
            if (ids.length === 2) {
                var a = pointers[ids[0]], b = pointers[ids[1]];
                var d = Math.hypot(a.x - b.x, a.y - b.y);
                if (pinchDist && Math.abs(d - pinchDist) > 60) { zoomAt(d > pinchDist ? 1 : -1); pinchDist = d; }
                else if (!pinchDist) pinchDist = d;
                return;
            }
            if (!drag) return;
            var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
            if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
            cx = drag.cx - dx; cy = drag.cy - dy;
            tilesEl.style.transform = pinsEl.style.transform = 'translate(' + dx + 'px,' + dy + 'px)';
        });
        function end(e) {
            delete pointers[e.pointerId];
            if (Object.keys(pointers).length < 2) pinchDist = null;
            if (!drag) return;
            el.classList.remove('dragging');
            tilesEl.style.transform = pinsEl.style.transform = '';
            var moved = drag.moved;
            drag = null;
            if (moved) draw();
            else if (popup) { popup.remove(); popup = null; }
        }
        el.addEventListener('pointerup', end);
        el.addEventListener('pointercancel', end);
        window.addEventListener('resize', draw);

        fit();
        draw();
    }

    document.addEventListener('DOMContentLoaded', function () {
        var el = document.getElementById('photoMap'), data = document.getElementById('mapPoints');
        if (!el || !data) return;
        var points = JSON.parse(data.textContent || '[]').filter(function (p) { return isFinite(p.lat) && isFinite(p.lon); });
        if (points.length) init(el, points);
    });
})();
