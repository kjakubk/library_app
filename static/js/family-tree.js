/* Drzewo genealogiczne: widok rodzinny (jak w MyHeritage) i wachlarz przodków.
   Dane: <script id="treeData" type="application/json"> z genealogy/services.tree_data.
   Bez zewnętrznych bibliotek: karty HTML + linie SVG, przesuwanie, zoom, klik = nowa osoba w środku. */
(function () {
    'use strict';
    var W = 178, H = 78, GX = 22, GY = 70, SLOT = W + GX;

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function TreeView(root) {
        this.root = root;
        this.viewport = root.querySelector('.ft-viewport');
        this.stage = root.querySelector('.ft-stage');
        this.mode = root.dataset.mode || 'family';
        this.addUrls = root.dataset.addUrl || '';        // np. /drzewo/osoba/0/dodaj/RELATION/
        this.editable = root.dataset.editable === '1';
        this.scale = 1; this.tx = 0; this.ty = 0;
        this.bindPanZoom();
        var self = this;
        root.querySelectorAll('[data-ft-zoom]').forEach(function (b) {
            b.addEventListener('click', function () {
                var v = b.dataset.ftZoom;
                if (v === 'fit') { self.fitAll = !self.fitAll; self.center(); } else self.zoomAt(v === 'in' ? 1.2 : 1 / 1.2);
            });
        });
        root.querySelectorAll('[data-ft-mode]').forEach(function (b) {
            b.addEventListener('click', function (e) {
                e.preventDefault();
                self.mode = b.dataset.ftMode;
                root.querySelectorAll('[data-ft-mode]').forEach(function (x) { x.classList.toggle('active', x === b); });
                var url = new URL(location.href); url.searchParams.set('widok', MODE_PARAM[self.mode]);
                history.replaceState(null, '', url);
                // potomkowie są wczytywane dopiero, gdy są potrzebni
                if (self.mode === 'desc' && !self.data.descendants) self.load(self.apiFor(self.data.focus.id), false);
                else self.render();
            });
        });
        this.gens = 'all';
        try { this.gens = localStorage.getItem('ft-gens') || 'all'; } catch (e) {}
        if (root.dataset.print) {  // plakat: stała liczba pokoleń, zawsze całe drzewo na kartce
            this.print = true;
            this.gens = root.dataset.gens || 'all';
            var refit = function () { self.fitAll = true; self.center(); };
            window.addEventListener('beforeprint', refit);
            window.addEventListener('afterprint', refit);
        }
        var gensSel = root.querySelector('[data-ft-gens]');
        if (gensSel) {
            gensSel.value = this.gens;
            gensSel.addEventListener('change', function () {
                self.gens = gensSel.value;
                try { localStorage.setItem('ft-gens', self.gens); } catch (e) {}
                self.render();
            });
        }
        this.bindToolbar();
        window.addEventListener('popstate', function () {
            var id = new URL(location.href).searchParams.get('osoba');
            if (id && self.data && String(self.data.focus.id) !== id) self.load(self.apiFor(id), false);
        });
    }

    /* ------------------------------------------------------------ pasek: szukaj, osoba startowa */
    function csrf() {
        var el = document.querySelector('input[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }

    TreeView.prototype.bindToolbar = function () {
        var self = this, root = this.root;
        var home = root.querySelector('[data-ft-home]');
        if (home) home.addEventListener('click', function () {
            if (root.dataset.homeId) self.load(self.apiFor(root.dataset.homeId), true);
        });
        var star = root.querySelector('[data-ft-sethome]');
        if (star) star.addEventListener('click', function () {
            var id = self.data.focus.id;
            star.disabled = true;
            fetch(root.dataset.sethomeUrl.replace('/0/', '/' + id + '/'), {
                method: 'POST', credentials: 'same-origin',
                headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'fetch' }
            }).then(function (r) { if (!r.ok) throw r; return r.json(); }).then(function () {
                root.dataset.homeId = String(id);
                self.updateToolbar();
            }).catch(function () { alert('Nie udało się zapisać osoby startowej.'); })
              .finally(function () { star.disabled = false; });
        });
        var input = root.querySelector('[data-ft-search]'), box = root.querySelector('[data-ft-results]');
        if (!input || !box) return;
        var timer = null, seq = 0, active = -1;
        function close() { box.hidden = true; active = -1; }
        function pick(a) { if (!a) return; self.load(a.dataset.api, true); input.value = ''; close(); input.blur(); }
        input.addEventListener('input', function () {
            clearTimeout(timer);
            var q = input.value.trim();
            if (q.length < 2) { close(); return; }
            timer = setTimeout(function () {
                var my = ++seq;
                fetch(root.dataset.searchUrl + '?q=' + encodeURIComponent(q), { credentials: 'same-origin' })
                    .then(function (r) { return r.json(); }).then(function (d) {
                        if (my !== seq) return;
                        box.innerHTML = d.results.length ? d.results.map(function (n) {
                            var avatar = n.photo ? '<img src="' + esc(n.photo) + '" alt="">' : esc(n.initials);
                            return '<button type="button" class="ft-result sex-' + esc(n.sex) + '" data-api="' + esc(n.api) + '">' +
                                '<span class="ft-avatar">' + avatar + '</span><span class="min-w-0"><span class="d-block text-truncate fw-semibold">' + esc(n.name) +
                                '</span><small class="text-muted">' + esc(n.years || '') + (n.birth_place ? ' · ' + esc(n.birth_place) : '') + '</small></span></button>';
                        }).join('') : '<div class="ft-noresult">Nikogo nie znaleziono</div>';
                        box.hidden = false; active = -1;
                    });
            }, 180);
        });
        input.addEventListener('keydown', function (e) {
            var items = box.querySelectorAll('.ft-result');
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault();
                if (!items.length) return;
                active = (active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
                items.forEach(function (x, i) { x.classList.toggle('active', i === active); });
            } else if (e.key === 'Enter') {
                e.preventDefault();
                pick(items[active >= 0 ? active : 0]);
            } else if (e.key === 'Escape') { close(); }
        });
        box.addEventListener('mousedown', function (e) { e.preventDefault(); });  // nie gub fokusu przed kliknięciem
        box.addEventListener('click', function (e) { pick(e.target.closest('.ft-result')); });
        input.addEventListener('blur', function () { setTimeout(close, 150); });
    };

    TreeView.prototype.updateToolbar = function () {
        var root = this.root, isHome = root.dataset.homeId === String(this.data.focus.id), self = this;
        var parents = root.querySelector('[data-ft-parents]');
        if (parents) {
            var list = this.data.parent_families || [];
            parents.hidden = list.length < 2;
            parents.innerHTML = list.map(function (c) {
                return '<option value="' + c.id + '"' + (c.id === self.data.parent_family ? ' selected' : '') + '>' + esc(c.label) + '</option>';
            }).join('');
            if (!parents.dataset.bound) {
                parents.dataset.bound = '1';
                parents.addEventListener('change', function () { self.load(self.apiFor(self.data.focus.id), false, parents.value); });
            }
        }
        var home = root.querySelector('[data-ft-home]');
        if (home) home.hidden = !root.dataset.homeId || isHome;
        var star = root.querySelector('[data-ft-sethome]');
        if (star) {
            star.classList.toggle('is-home', isHome);
            star.querySelector('i').className = 'bi ' + (isHome ? 'bi-star-fill' : 'bi-star');
            star.title = isHome ? 'To jest osoba startowa — drzewo otwiera się od niej' : 'Ustaw tę osobę jako startową — drzewo będzie się od niej otwierać';
            var label = star.querySelector('span');
            if (label) label.textContent = isHome ? 'Osoba startowa' : 'Ustaw jako startową';
        }
    };

    var MODE_PARAM = { family: 'rodzina', fan: 'wachlarz', desc: 'potomkowie' };

    TreeView.prototype.apiFor = function (id) {
        return this.root.dataset.api.replace(/\/0\/?$/, '/' + id + '/');
    };

    TreeView.prototype.load = function (url, push, parentFamily) {
        var self = this;
        this.root.classList.add('ft-loading');
        var u0 = new URL(url, location.href);
        if (this.mode === 'desc') u0.searchParams.set('widok', 'potomkowie');
        if (parentFamily) u0.searchParams.set('rodzina', parentFamily);
        fetch(u0.toString(), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (data) {
            self.setData(data);
            if (push) {
                var u = new URL(location.href); u.searchParams.set('osoba', data.focus.id);
                history.pushState(null, '', u);
            }
        }).finally(function () { self.root.classList.remove('ft-loading'); });
    };

    TreeView.prototype.setData = function (data) {
        this.data = data;
        var title = document.querySelector('[data-ft-title]');
        if (title) title.textContent = data.focus.name;
        var profile = document.querySelector('[data-ft-profile]');
        if (profile) { profile.href = data.focus.url || '#'; profile.classList.toggle('d-none', !data.focus.url); }
        this.updateToolbar();
        this.render();
    };

    /* ------------------------------------------------------------ karty */
    TreeView.prototype.card = function (n, x, y, cls) {
        var el = document.createElement('div');
        el.className = 'ft-card sex-' + (n.sex || 'U') + (n.hidden ? ' is-hidden' : '') + (n.living === false ? ' is-dead' : '') + (cls ? ' ' + cls : '');
        el.style.left = (x - W / 2) + 'px';
        el.style.top = (y - H / 2) + 'px';
        var avatar = n.photo ? '<img src="' + esc(n.photo) + '" alt="" loading="lazy">' : '<span>' + esc(n.initials || '?') + '</span>';
        el.innerHTML = '<div class="ft-avatar">' + avatar + '</div><div class="ft-text"><div class="ft-given">' + esc(n.given) +
            '</div><div class="ft-surname">' + esc(n.surname) + (n.birth_surname ? ' <small>z d. ' + esc(n.birth_surname) + '</small>' : '') +
            '</div><div class="ft-years">' + esc(n.years) + (n.relation && n.relation !== 'birth' ? ' · <em>' + ({ adopted: 'adopcja', step: 'pasierb', foster: 'przybrane', half: 'przyrodnie' }[n.relation] || '') + '</em>' : '') + '</div></div>' +
            (n.url ? '<a class="ft-open" href="' + esc(n.url) + '" title="Otwórz profil" aria-label="Profil: ' + esc(n.name) + '"><i class="bi bi-person-lines-fill"></i></a>' : '');
        el.setAttribute('role', 'button');
        el.tabIndex = 0;
        el.title = n.name + (n.years ? ' (' + n.years + ')' : '');
        var self = this;
        if (!cls || cls.indexOf('is-focus') < 0) {
            var go = function (e) { if (e.target.closest('.ft-open')) return; self.load(n.api, true); };
            el.addEventListener('click', go);
            el.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(e); });
        }
        this.stage.appendChild(el);
        this.bounds(x, y);
        return el;
    };

    TreeView.prototype.addCard = function (label, relation, x, y) {
        if (!this.editable || !this.addUrls) return;
        var a = document.createElement('a');
        a.className = 'ft-card ft-add';
        a.href = this.addUrls.replace('/0/', '/' + this.data.focus.id + '/').replace('RELATION', relation);
        a.style.left = (x - W / 2) + 'px';
        a.style.top = (y - H / 2) + 'px';
        a.innerHTML = '<i class="bi bi-plus-circle"></i><span>' + esc(label) + '</span>';
        this.stage.appendChild(a);
        this.bounds(x, y);
    };

    TreeView.prototype.bounds = function (x, y) {
        var b = this.box;
        b.minX = Math.min(b.minX, x - W / 2); b.maxX = Math.max(b.maxX, x + W / 2);
        b.minY = Math.min(b.minY, y - H / 2); b.maxY = Math.max(b.maxY, y + H / 2);
    };

    TreeView.prototype.line = function (points, cls) {
        this.paths.push('<polyline class="' + (cls || '') + '" points="' + points.map(function (p) { return p[0] + ',' + p[1]; }).join(' ') + '"/>');
    };

    /* ------------------------------------------------------------ widok rodzinny */
    /* Przodkowie warstwami: każde pokolenie to jeden rząd. Rodzice chcą stać tuż nad dzieckiem, a rząd jest
       „ściskany” tak, by karty się nie nakładały i zachowały kolejność (linia ojca po lewej, matki po prawej).
       Dzięki temu bliskie pokolenia są zwarte, a szeroko rozchodzą się dopiero najstarsze rzędy. */
    function pack(items) {
        // Najmniejsze przesunięcia przy odstępie >= SLOT (regresja izotoniczna, algorytm PAV)
        var blocks = [];
        items.forEach(function (it, i) {
            blocks.push({ sum: it.ideal - i * SLOT, n: 1, start: i });
            while (blocks.length > 1) {
                var b = blocks[blocks.length - 1], a = blocks[blocks.length - 2];
                if (a.sum / a.n <= b.sum / b.n) break;
                a.sum += b.sum; a.n += b.n; blocks.pop();
            }
        });
        blocks.forEach(function (b) {
            var v = b.sum / b.n;
            for (var j = b.start; j < b.start + b.n; j++) items[j].x = v + j * SLOT;
        });
    }

    TreeView.prototype.placeAncestors = function (focus, groupX, depth) {
        var self = this, prev = [{ n: focus, x: groupX, focusRow: true }], g;
        for (g = 1; g <= depth; g++) {
            var items = [];
            prev.forEach(function (c) {
                var f = c.n.father, m = c.n.mother;
                if (f && m) {
                    items.push({ n: f, ideal: c.x - SLOT / 2, child: c });
                    items.push({ n: m, ideal: c.x + SLOT / 2, child: c, partnerOf: items[items.length - 1] });
                } else if (f || m) {
                    items.push({ n: f || m, ideal: c.x, child: c });
                }
            });
            if (!items.length) break;
            pack(items);
            var py = -g * (H + GY), childTop = py + H + GY - H / 2;
            items.forEach(function (it) {
                var more = g === depth && (it.n.father || it.n.mother);
                self.card(it.n, it.x, py, more ? 'has-more' : '');
            });
            items.forEach(function (it) {
                if (it.partnerOf) return;  // para rysowana od strony ojca
                var mate = items[items.indexOf(it) + 1];
                var couple = mate && mate.partnerOf === it;
                var cx = couple ? (it.x + mate.x) / 2 : it.x;
                if (couple) self.line([[it.x + W / 2, py], [mate.x - W / 2, py]], 'ft-couple');
                var top = couple ? py : py + H / 2, midY = py + H / 2 + GY / 2;
                if (it.child.focusRow) {
                    // osoba w środku: łącznik do niej i jej rodzeństwa
                    var xs = self.siblingXs, lo = Math.min.apply(null, xs.concat([cx])), hi = Math.max.apply(null, xs.concat([cx]));
                    self.line([[cx, top], [cx, midY]]);
                    if (hi > lo) self.line([[lo, midY], [hi, midY]]);
                    xs.forEach(function (tx) { self.line([[tx, midY], [tx, childTop]]); });
                } else {
                    // dalej: krótki pion, skos do dziecka, krótki pion (skosy się nie krzyżują, bo kolejność jest zachowana)
                    var tx2 = it.child.x, a = py + H / 2 + 10, z = childTop - 10;
                    self.line(cx === tx2 ? [[cx, top], [cx, childTop]] : [[cx, top], [cx, a], [tx2, z], [tx2, childTop]]);
                }
            });
            if (g === 1 && this.editable && !focus.hidden) {
                var fItem = items.filter(function (it) { return it.n === focus.father; })[0];
                var mItem = items.filter(function (it) { return it.n === focus.mother; })[0];
                if (!fItem) this.addCard('Dodaj ojca', 'ojciec', mItem.x - SLOT, py);
                if (!mItem) this.addCard('Dodaj matkę', 'matka', fItem.x + SLOT, py);
            }
            prev = items;
        }
        if (g === 1 && this.editable && !focus.hidden) {  // brak rodziców — miejsca na dodanie
            var y1 = -(H + GY), mid = y1 + H / 2 + GY / 2;
            this.addCard('Dodaj ojca', 'ojciec', groupX - SLOT / 2, y1);
            this.addCard('Dodaj matkę', 'matka', groupX + SLOT / 2, y1);
            this.line([[groupX - SLOT / 2, y1 + H / 2], [groupX - SLOT / 2, mid], [groupX + SLOT / 2, mid], [groupX + SLOT / 2, y1 + H / 2]], 'ft-dashed');
            this.line([[groupX, mid], [groupX, -H / 2]], 'ft-dashed');
        }
    };

    TreeView.prototype.renderFamily = function () {
        var d = this.data, self = this, focus = d.focus;
        // Rząd osoby: rodzeństwo po lewej (starsze dalej), partnerzy po prawej
        var sibs = d.siblings || [];
        this.siblingXs = [0];
        sibs.forEach(function (s, i) {
            var x = -(sibs.length - i) * SLOT;
            self.card(s, x, 0, 'is-sibling');
            self.siblingXs.push(x);
        });
        this.card(focus, 0, 0, 'is-focus');
        var partnerXs = [];
        d.families.forEach(function (fam, i) {
            var px = (i + 1) * SLOT;
            partnerXs.push(fam.partner ? px : null);
            if (fam.partner) {
                self.card(fam.partner, px, 0, 'is-partner');
                self.line([[W / 2, 4 * i], [px - W / 2, 4 * i]], 'ft-couple' + (fam.divorced ? ' ft-dashed' : ''));
            }
        });
        if (this.editable && !focus.hidden) this.addCard('Dodaj partnera', 'partner', (d.families.length + 1) * SLOT, 0);

        // Rodzice nad środkiem grupy rodzeństwa (osoba + bracia i siostry)
        var groupX = (Math.min.apply(null, this.siblingXs) + Math.max.apply(null, this.siblingXs)) / 2;
        this.placeAncestors(focus, groupX, this.depthLimit(d.family_depth || 3));

        // Dzieci i wnuki pod parą rodziców
        var cy = H + GY, gy = 2 * (H + GY), cursor = -Infinity;
        d.families.forEach(function (fam, i) {
            var kids = fam.children || [];
            var anchor = partnerXs[i] != null ? partnerXs[i] / 2 : 0;
            if (!kids.length) return;
            var widths = kids.map(function (k) { return Math.max(SLOT, (k.children || []).length * SLOT); });
            var gw = widths.reduce(function (a, b) { return a + b; }, 0);
            var start = Math.max(anchor - gw / 2, cursor), x = start, xs = [];
            widths.forEach(function (w, j) {
                var kx = x + w / 2;
                xs.push(kx);
                self.card(kids[j], kx, cy, 'is-child');
                var grand = kids[j].children || [];
                if (grand.length) {
                    var gx0 = kx - (grand.length - 1) * SLOT / 2, mid = cy + H / 2 + GY / 2;
                    self.line([[kx, cy + H / 2], [kx, mid]]);
                    if (grand.length > 1) self.line([[gx0, mid], [gx0 + (grand.length - 1) * SLOT, mid]]);
                    grand.forEach(function (g, k) {
                        var gx = gx0 + k * SLOT;
                        self.card(g, gx, gy, 'is-grandchild');
                        self.line([[gx, mid], [gx, gy - H / 2]]);
                    });
                }
                x += w;
            });
            cursor = x;
            var top = partnerXs[i] != null ? 4 * i : H / 2, midY = cy - H / 2 - GY / 2;
            self.line([[anchor, top], [anchor, midY]]);
            var lo = Math.min(anchor, xs[0]), hi = Math.max(anchor, xs[xs.length - 1]);
            if (hi > lo) self.line([[lo, midY], [hi, midY]]);
            xs.forEach(function (kx) { self.line([[kx, midY], [kx, cy - H / 2]]); });
        });
        if (this.editable && !focus.hidden) {
            var childX = d.families.length && partnerXs[0] != null ? partnerXs[0] / 2 : 0;
            if (!d.families.some(function (f) { return (f.children || []).length; })) {
                this.addCard('Dodaj dziecko', 'dziecko', childX, cy);
                this.line([[childX, d.families.length && partnerXs[0] != null ? 0 : H / 2], [childX, cy - H / 2]], 'ft-dashed');
            }
        }
    };

    TreeView.prototype.depthLimit = function (available) {
        return this.gens === 'all' ? available : Math.min(available, parseInt(this.gens, 10) || 3);
    };

    function treeDepth(n, limit) {  // ile pokoleń przodków faktycznie jest w danych
        if (!n || limit <= 0) return 0;
        var f = n.father, m = n.mother;
        if (!f && !m) return 0;
        return 1 + Math.max(treeDepth(f, limit - 1), treeDepth(m, limit - 1));
    }

    /* ------------------------------------------------------------ potomkowie */
    // Jednostka = osoba + jej partnerzy obok. Dzieci każdego związku pod tym związkiem; rzędy „ściskane”
    // tak jak u przodków (zachowana kolejność, minimalne przesunięcia), żeby bliskie pokolenia były zwarte.
    function packUnits(units) {
        // środki c_i, szerokości w_i; warunek: c_i - c_{i-1} >= (w_{i-1} + w_i) / 2
        var off = [0];
        for (var i = 1; i < units.length; i++) off.push(off[i - 1] + (units[i - 1].w + units[i].w) / 2);
        var blocks = [];
        units.forEach(function (u, i) {
            blocks.push({ sum: u.ideal - off[i], n: 1, start: i });
            while (blocks.length > 1) {
                var b = blocks[blocks.length - 1], a = blocks[blocks.length - 2];
                if (a.sum / a.n <= b.sum / b.n) break;
                a.sum += b.sum; a.n += b.n; blocks.pop();
            }
        });
        blocks.forEach(function (b) {
            var v = b.sum / b.n;
            for (var j = b.start; j < b.start + b.n; j++) units[j].c = v + off[j];
        });
    }

    TreeView.prototype.renderDescendants = function () {
        var self = this, root = this.data.descendants;
        if (!root) return;
        var depth = this.depthLimit(40);
        function unitOf(n, ideal) {
            var partners = (n.unions || []).filter(function (u) { return u.partner; }).length;
            return { n: n, w: (1 + partners) * SLOT, ideal: ideal };
        }
        var row = [unitOf(root, 0)], level = 0;
        row[0].c = 0;
        while (row.length) {
            var y = level * (H + GY), next = [];
            row.forEach(function (u) {
                // osoba po lewej, partnerzy po prawej
                var px = u.c - u.w / 2 + SLOT / 2, k = 0;
                u.px = px;
                self.card(u.n, px, y, level === 0 ? 'is-focus' : '');
                u.unions = [];
                (u.n.unions || []).forEach(function (un) {
                    var mid = px;
                    if (un.partner) {
                        k += 1;
                        var qx = px + k * SLOT;
                        self.card(un.partner, qx, y, 'is-partner');
                        self.line([[px + W / 2, y + 4 * (k - 1)], [qx - W / 2, y + 4 * (k - 1)]], 'ft-couple' + (un.divorced ? ' ft-dashed' : ''));
                        mid = (px + qx) / 2 - (k > 1 ? 0 : 0);
                    }
                    u.unions.push({ mid: mid, top: un.partner ? y + 4 * (k - 1) : y + H / 2, kids: [] });
                    if (level + 1 > depth) {
                        if ((un.children || []).length) u.more = true;
                        return;
                    }
                    var kids = un.children || [], widths = kids.map(function (c) { return unitOf(c, 0).w; });
                    var total = widths.reduce(function (a, b) { return a + b; }, 0), x = mid - total / 2;
                    kids.forEach(function (c, i) {
                        var unit = unitOf(c, x + widths[i] / 2);
                        x += widths[i];
                        unit.parentUnion = u.unions[u.unions.length - 1];
                        unit.parentUnion.kids.push(unit);
                        next.push(unit);
                    });
                });
            });
            if (!next.length) break;
            packUnits(next);
            level += 1;
            var cy = level * (H + GY), midY = cy - H / 2 - GY / 2;
            // łączniki: od związku w dół, belka nad dziećmi, piony do dzieci
            row.forEach(function (u) {
                u.unions.forEach(function (un) {
                    if (!un.kids.length) return;
                    var xs = un.kids.map(function (k) { return k.c - k.w / 2 + SLOT / 2; });
                    var lo = Math.min.apply(null, xs), hi = Math.max.apply(null, xs), barMid = (lo + hi) / 2;
                    if (Math.abs(barMid - un.mid) < 1 || (un.mid >= lo && un.mid <= hi)) {
                        self.line([[un.mid, un.top], [un.mid, midY]]);
                    } else {
                        self.line([[un.mid, un.top], [un.mid, un.top + 14], [barMid, midY - 6], [barMid, midY]]);
                    }
                    if (hi > lo || un.mid < lo || un.mid > hi) self.line([[Math.min(lo, un.mid >= lo && un.mid <= hi ? un.mid : lo), midY], [Math.max(hi, un.mid >= lo && un.mid <= hi ? un.mid : hi), midY]]);
                    xs.forEach(function (kx) { self.line([[kx, midY], [kx, cy - H / 2]]); });
                });
            });
            row = next;
        }
        if (this.editable && !root.hidden && !(root.unions || []).some(function (u) { return (u.children || []).length; })) {
            this.addCard('Dodaj dziecko', 'dziecko', 0, H + GY);
            this.line([[0, H / 2], [0, GY + H / 2]], 'ft-dashed');
        }
    };

    /* ------------------------------------------------------------ wachlarz przodków */
    TreeView.prototype.renderFan = function () {
        // Wachlarz: tyle kręgów, ile jest pokoleń (min. 4, maks. 8 — dalej segmenty są za wąskie)
        var d = this.data, self = this, r0 = 78, ring = [0, 74, 70, 64, 56, 50, 46, 42, 40];
        var gens = Math.max(4, Math.min(8, this.depthLimit(treeDepth(d.focus, 8))));
        var radii = [r0]; for (var g = 1; g <= gens; g++) radii.push(radii[g - 1] + ring[g]);
        var R = radii[gens], svg = [];
        function pt(r, a) { return [r * Math.cos(a), r * Math.sin(a)]; }
        function arc(r1, r2, a1, a2) {
            var p1 = pt(r2, a1), p2 = pt(r2, a2), p3 = pt(r1, a2), p4 = pt(r1, a1), large = (a2 - a1) > Math.PI ? 1 : 0;
            return 'M' + p1 + ' A' + r2 + ',' + r2 + ' 0 ' + large + ' 1 ' + p2 + ' L' + p3 + ' A' + r1 + ',' + r1 + ' 0 ' + large + ' 0 ' + p4 + 'Z';
        }
        var slots = [[d.focus]];
        for (var gg = 1; gg <= gens; gg++) {
            var row = [];
            slots[gg - 1].forEach(function (n) { row.push(n ? n.father || null : null, n ? n.mother || null : null); });
            slots.push(row);
        }
        var start = Math.PI, span = Math.PI;  // półkole nad osobą: od lewej (ojciec) do prawej (matka)
        for (var k = 1; k <= gens; k++) {
            var count = Math.pow(2, k), step = span / count;
            slots[k].forEach(function (n, i) {
                var a1 = start + i * step, a2 = a1 + step, mid = (a1 + a2) / 2;
                var side = i < count / 2 ? 'pat' : 'mat';
                var cls = 'fan-seg fan-' + side + ' fan-g' + k + (n ? '' : ' fan-empty') + (n && n.hidden ? ' fan-hidden' : '');
                svg.push('<path class="' + cls + '" d="' + arc(radii[k - 1] + 1, radii[k], a1 + 0.004, a2 - 0.004) + '"' + (n ? ' data-api="' + esc(n.api) + '"' : '') + '><title>' + esc(n ? n.name + (n.years ? ' (' + n.years + ')' : '') : '') + '</title></path>');
                if (!n) return;
                var rm = (radii[k - 1] + radii[k]) / 2, p = pt(rm, mid), deg = mid * 180 / Math.PI;
                var rot = k <= 2 ? deg + 90 : deg + 180;  // pierwsze kręgi: tekst poziomo w łuku, dalsze: wzdłuż promienia
                if (k > 2 && (deg > 270 || deg < 90)) rot -= 180;
                var arcLen = rm * step;  // szerokość segmentu w pikselach — przy dalszych pokoleniach mało miejsca
                var label = k <= 4 ? n.given : (arcLen >= 13 ? (k <= 6 ? n.given : (n.initials || '')) : '');
                var sub = k <= 3 ? n.surname : (k === 4 ? (n.years || '') : (k <= 6 && arcLen >= 26 ? n.surname : ''));
                var years = k <= 3 ? n.years : '';
                svg.push('<g class="fan-text fan-tg' + k + '" transform="translate(' + p[0].toFixed(1) + ',' + p[1].toFixed(1) + ') rotate(' + rot.toFixed(1) + ')">' +
                    '<text y="' + (years ? -8 : -2) + '" class="fan-name">' + esc(label) + '</text>' +
                    (sub ? '<text y="' + (years ? 6 : 11) + '" class="fan-sub">' + esc(sub) + '</text>' : '') +
                    (years ? '<text y="19" class="fan-years">' + esc(years) + '</text>' : '') + '</g>');
            });
        }
        var f = d.focus;
        svg.push('<path class="fan-center sex-' + (f.sex || 'U') + '" d="' + arc(0.01, r0, Math.PI, 2 * Math.PI) + '"/>');
        svg.push('<text class="fan-focus-name" y="-44">' + esc(f.given) + '</text><text class="fan-focus-sub" y="-26">' + esc(f.surname) + '</text><text class="fan-years" y="-10">' + esc(f.years) + '</text>');
        var el = document.createElement('div');
        el.className = 'ft-fan';
        el.style.left = (-R) + 'px'; el.style.top = (-R) + 'px';
        el.innerHTML = '<svg width="' + (2 * R) + '" height="' + (R + 20) + '" viewBox="' + (-R) + ' ' + (-R) + ' ' + (2 * R) + ' ' + (R + 20) + '">' + svg.join('') + '</svg>';
        el.addEventListener('click', function (e) {
            var seg = e.target.closest('[data-api]');
            if (seg) self.load(seg.getAttribute('data-api'), true);
        });
        this.stage.appendChild(el);
        this.box = { minX: -R, maxX: R, minY: -R, maxY: 20 };
    };

    /* ------------------------------------------------------------ rysowanie i przesuwanie */
    TreeView.prototype.render = function () {
        this.fitAll = !!this.print;
        this.stage.innerHTML = '';
        this.paths = [];
        this.box = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity };
        if (this.mode === 'fan') {
            this.renderFan();
        } else {
            if (this.mode === 'desc') this.renderDescendants(); else this.renderFamily();
            var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            var b = this.box, pad = 40;
            svg.setAttribute('class', 'ft-lines');
            svg.setAttribute('width', b.maxX - b.minX + 2 * pad);
            svg.setAttribute('height', b.maxY - b.minY + 2 * pad);
            svg.setAttribute('viewBox', (b.minX - pad) + ' ' + (b.minY - pad) + ' ' + (b.maxX - b.minX + 2 * pad) + ' ' + (b.maxY - b.minY + 2 * pad));
            svg.style.left = (b.minX - pad) + 'px';
            svg.style.top = (b.minY - pad) + 'px';
            svg.innerHTML = this.paths.join('');
            this.stage.insertBefore(svg, this.stage.firstChild);
        }
        this.center();
    };

    TreeView.prototype.apply = function () {
        this.stage.style.transform = 'translate(' + this.tx + 'px,' + this.ty + 'px) scale(' + this.scale + ')';
    };

    TreeView.prototype.center = function () {
        var vw = this.viewport.clientWidth, vh = this.viewport.clientHeight, b = this.box;
        var bw = b.maxX - b.minX + 80, bh = b.maxY - b.minY + 80;
        var fit = Math.min(1, vw / bw, vh / bh);
        if (this.fitAll && (this.mode !== 'fan' || this.print)) {  // „pokaż całe drzewo”
            this.scale = Math.max(0.06, fit);
            this.tx = vw / 2 - ((b.minX + b.maxX) / 2) * this.scale;
            this.ty = vh / 2 - ((b.minY + b.maxY) / 2) * this.scale;
            this.apply();
            return;
        }
        this.scale = Math.max(0.35, fit);
        if (this.mode === 'fan') {
            this.tx = vw / 2; this.ty = vh / 2 + (b.maxY - b.minY) * this.scale / 2 - 20 * this.scale;
        } else if (this.mode === 'desc') {
            // potomkowie: osoba u góry, pokolenia w dół
            if (this.scale < 0.62) this.scale = 0.62;
            this.tx = vw / 2 - (this.scale >= fit ? ((b.minX + b.maxX) / 2) * this.scale : 0);
            this.ty = 50 + (H / 2) * this.scale;
        } else if (this.scale < 0.62) {
            // Duże drzewo / telefon: czytelna skala, wybrana osoba w poziomie na środku, a w pionie nisko —
            // żeby od razu było widać dzieci i kilka pokoleń przodków (dalsze przesuwa się palcem/myszą)
            this.scale = 0.62;
            this.tx = vw / 2;
            this.ty = Math.max(vh * 0.38, vh - 40 - b.maxY * this.scale);
        } else {
            this.tx = vw / 2 - ((b.minX + b.maxX) / 2) * this.scale;
            this.ty = vh / 2 - ((b.minY + b.maxY) / 2) * this.scale;
        }
        this.apply();
    };

    TreeView.prototype.zoomAt = function (factor, cx, cy) {
        var vw = this.viewport.clientWidth, vh = this.viewport.clientHeight;
        cx = cx == null ? vw / 2 : cx; cy = cy == null ? vh / 2 : cy;
        var ns = Math.max(0.06, Math.min(2.5, this.scale * factor)), f = ns / this.scale;
        this.tx = cx - (cx - this.tx) * f; this.ty = cy - (cy - this.ty) * f; this.scale = ns;
        this.apply();
    };

    TreeView.prototype.bindPanZoom = function () {
        var self = this, vp = this.viewport, pointers = {}, last = null, pinch = null, moved = false;
        vp.addEventListener('wheel', function (e) {
            e.preventDefault();
            var r = vp.getBoundingClientRect();
            self.zoomAt(e.deltaY < 0 ? 1.12 : 1 / 1.12, e.clientX - r.left, e.clientY - r.top);
        }, { passive: false });
        vp.addEventListener('pointerdown', function (e) {
            if (e.button !== 0) return;
            pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
            last = { x: e.clientX, y: e.clientY }; moved = false;
        });
        vp.addEventListener('pointermove', function (e) {
            if (!pointers[e.pointerId]) return;
            pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
            var ids = Object.keys(pointers);
            if (ids.length === 2) {
                var a = pointers[ids[0]], b = pointers[ids[1]], dist = Math.hypot(a.x - b.x, a.y - b.y);
                if (pinch) { var r = vp.getBoundingClientRect(); self.zoomAt(dist / pinch, (a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top); }
                pinch = dist; moved = true;
                return;
            }
            var dx = e.clientX - last.x, dy = e.clientY - last.y;
            if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
            if (!moved) { try { vp.setPointerCapture(e.pointerId); } catch (x) {} }
            moved = true; vp.classList.add('dragging');
            self.tx += dx; self.ty += dy; last = { x: e.clientX, y: e.clientY };
            self.apply();
        });
        function end(e) {
            delete pointers[e.pointerId];
            if (Object.keys(pointers).length < 2) pinch = null;
            vp.classList.remove('dragging');
        }
        vp.addEventListener('pointerup', end);
        vp.addEventListener('pointercancel', end);
        // Kliknięcie po przeciągnięciu nie zmienia osoby
        vp.addEventListener('click', function (e) { if (moved) { e.stopPropagation(); e.preventDefault(); moved = false; } }, true);
        window.addEventListener('resize', function () { self.center(); });
    };

    document.addEventListener('DOMContentLoaded', function () {
        var root = document.querySelector('[data-family-tree]');
        var data = document.getElementById('treeData');
        if (!root || !data) return;
        var view = new TreeView(root);
        view.setData(JSON.parse(data.textContent));
    });
})();
