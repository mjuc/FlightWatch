/* FlightWatch — searchable airport picker (vanilla JS, no dependencies).
 *
 * Usage (see templates/_macros.html → airport_picker):
 *   <div class="ap" data-ap data-name="origins" data-multiple="true">
 *     <input type="hidden" name="origins" value="">
 *     <div class="ap-chips"></div>
 *     <input class="ap-search" type="text" autocomplete="off">
 *     <div class="ap-menu"></div>
 *   </div>
 *
 * Data: static/airports.json — [code, name, city, country] rows.
 */
(function () {
    'use strict';

    var airportsPromise = null;

    // Polish exonyms / common alternatives so typing in Polish finds airports.
    // Keys are matched against the airport's English name/city/country.
    var ALIASES = {
        'warszawa': 'warsaw', 'londyn': 'london', 'rzym': 'rome', 'paryz': 'paris',
        'monachium': 'munich', 'praga': 'prague', 'wieden': 'vienna', 'ateny': 'athens',
        'lizbona': 'lisbon', 'madryt': 'madrid', 'walencja': 'valencia', 'sewilla': 'seville',
        'budapeszt': 'budapest', 'bukareszt': 'bucharest', 'stambul': 'istanbul',
        'bruksela': 'brussels', 'kopenhaga': 'copenhagen', 'sztokholm': 'stockholm',
        'kijow': 'kyiv', 'wilno': 'vilnius', 'edynburg': 'edinburgh', 'nowy jork': 'new york',
        'majorka': 'majorca', 'teneryfa': 'tenerife', 'kreta': 'crete', 'korfu': 'corfu',
        'rodos': 'rhodes', 'cypr': 'cyprus', 'malta': 'malta', 'zurych': 'zurich',
        'genewa': 'geneva', 'florencja': 'florence', 'wenecja': 'venice', 'neapol': 'naples',
        'marsylia': 'marseille', 'lyon': 'lyon', 'nicea': 'nice', 'porto': 'porto',
        'krakow': 'krakow', 'gdansk': 'gdansk', 'wroclaw': 'wroclaw', 'poznan': 'poznan'
    };

    function normalize(s) {
        return String(s).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    }

    function escapeHtml(s) {
        return String(s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function loadAirports() {
        if (!airportsPromise) {
            airportsPromise = fetch('/static/airports.json')
                .then(function (r) { return r.json(); })
                .then(function (rows) {
                    var list = rows.map(function (r) {
                        var code = r[0], name = r[1], city = r[2], country = r[3];
                        return {
                            code: code,
                            label: name + ' (' + code + ')',
                            sub: [city, country].filter(Boolean).join(', '),
                            search: normalize(code + ' ' + name + ' ' + city + ' ' + country)
                        };
                    });
                    var map = {};
                    list.forEach(function (a) { map[a.code] = a; });
                    return { list: list, map: map };
                });
        }
        return airportsPromise;
    }

    function initPicker(root, data) {
        var multiple = root.dataset.multiple === 'true';
        var hidden = root.querySelector('input[type="hidden"]');
        var search = root.querySelector('.ap-search');
        var chips = root.querySelector('.ap-chips');
        var menu = root.querySelector('.ap-menu');

        var list = data.list, byCode = data.map;
        var selected = hidden.value.split(',')
            .map(function (s) { return s.trim().toUpperCase(); })
            .filter(Boolean);
        var shown = [];
        var active = -1;

        function renderChips() {
            if (!multiple || !chips) return;
            chips.innerHTML = '';
            selected.forEach(function (code) {
                var a = byCode[code];
                var chip = document.createElement('span');
                chip.className = 'ap-chip';
                chip.title = a ? a.label : code;
                chip.textContent = code;
                var btn = document.createElement('button');
                btn.type = 'button';
                btn.textContent = '\u00d7';
                btn.setAttribute('aria-label', 'usuń ' + code);
                btn.addEventListener('mousedown', function (e) { e.preventDefault(); });
                btn.addEventListener('click', function () { removeCode(code); });
                chip.appendChild(btn);
                chips.appendChild(chip);
            });
        }

        function sync() {
            hidden.value = selected.join(',');
            renderChips();
            if (!multiple) {
                var code = selected[0];
                var a = code && byCode[code];
                search.value = a ? a.label : (code || '');
            }
        }

        function removeCode(code) {
            selected = selected.filter(function (c) { return c !== code; });
            sync();
        }

        function filter(term) {
            if (!normalize(term).split(/\s+/).filter(Boolean).length) return list.slice(0, 40);
            // groups: each token OR its alias must match; a word matches if itself
            // or any of its alias alternatives is present
            var groups = normalize(term).split(/\s+/).filter(Boolean).map(function (t) {
                var alts = [t];
                var mapped = ALIASES[t];
                if (mapped) alts.push(mapped);
                if (t.length >= 3) {
                    for (var pl in ALIASES) {
                        if (pl.indexOf(t) === 0 && alts.indexOf(ALIASES[pl]) === -1) {
                            alts.push(ALIASES[pl]);
                        }
                    }
                }
                return alts;
            });
            var out = [];
            for (var i = 0; i < list.length; i++) {
                var a = list[i];
                if (groups.every(function (alts) {
                    return alts.some(function (alt) { return a.search.indexOf(alt) !== -1; });
                })) {
                    a._score = score(a, groups);
                    out.push(a);
                }
            }
            out.sort(function (x, y) { return x._score - y._score; });
            return out.slice(0, 40);
        }

        // Lower score = better match: code/name prefix beats a substring match
        function score(a, groups) {
            var s = 100;
            var code = a.search.slice(0, 3);
            var first = groups[0];
            if (first.some(function (alt) { return code === alt; })) s = 0;
            else if (first.some(function (alt) { return a.search.slice(0, alt.length) === alt; })) s = 10;
            else if (first.some(function (alt) { return a.search.indexOf(' ' + alt) !== -1; })) s = 20;
            else s = 50;
            return s + (a.sub ? 0 : 1);
        }

        function renderMenu() {
            menu.innerHTML = '';
            if (!shown.length) {
                menu.classList.remove('open');
                return;
            }
            shown.forEach(function (a, i) {
                var item = document.createElement('div');
                item.className = 'ap-item' + (i === active ? ' active' : '');
                item.innerHTML = '<span class="ap-label">' + escapeHtml(a.label) + '</span>' +
                    '<div class="ap-sub">' + escapeHtml(a.sub) + '</div>';
                item.addEventListener('mousedown', function (e) { e.preventDefault(); choose(a.code); });
                menu.appendChild(item);
            });
            menu.classList.add('open');
            var act = menu.querySelector('.ap-item.active');
            if (act) act.scrollIntoView({ block: 'nearest' });
        }

        function closeMenu() {
            shown = []; active = -1;
            menu.classList.remove('open');
            menu.innerHTML = '';
        }

        function updateFromInput() {
            shown = filter(search.value);
            active = shown.length ? 0 : -1;
            renderMenu();
        }

        function choose(code) {
            if (multiple) {
                if (selected.indexOf(code) === -1) selected.push(code);
                search.value = '';
                sync();
                closeMenu();
                search.focus();
            } else {
                selected = [code];
                sync();
                closeMenu();
            }
            root.classList.remove('ap-invalid');
        }

        search.addEventListener('input', updateFromInput);

        search.addEventListener('focus', function () {
            if (!multiple) search.select();
            updateFromInput();
        });

        search.addEventListener('blur', function () {
            setTimeout(closeMenu, 120);
        });

        search.addEventListener('keydown', function (e) {
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                if (!shown.length) updateFromInput();
                if (shown.length) {
                    active = (active + 1) % shown.length;
                    renderMenu();
                }
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                if (shown.length) {
                    active = (active - 1 + shown.length) % shown.length;
                    renderMenu();
                }
            } else if (e.key === 'Enter') {
                if (shown.length && active >= 0) {
                    e.preventDefault();
                    choose(shown[active].code);
                } else {
                    var raw = search.value.trim().toUpperCase();
                    if (/^[A-Z]{3}$/.test(raw)) {
                        e.preventDefault();
                        choose(raw);
                    }
                }
            } else if (e.key === 'Escape') {
                closeMenu();
            } else if (e.key === 'Backspace' && multiple && search.value === '' && selected.length) {
                removeCode(selected[selected.length - 1]);
            }
        });

        var form = root.closest('form');
        if (form) {
            form.addEventListener('submit', function (e) {
                if (!hidden.value) {
                    e.preventDefault();
                    root.classList.add('ap-invalid');
                    search.focus();
                }
            });
        }

        sync();
    }

    function initAll() {
        var roots = document.querySelectorAll('[data-ap]');
        if (!roots.length) return;
        loadAirports().then(function (data) {
            roots.forEach(function (root) { initPicker(root, data); });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAll);
    } else {
        initAll();
    }
})();
