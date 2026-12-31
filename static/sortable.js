/* Click-to-sort tables.
 *
 * Any <table class="sortable">: clicking a <th> sorts the body rows by that
 * column, toggling ascending/descending on repeated clicks.
 *
 * Cell values are taken from a data-sort attribute when present (useful for
 * cells with links or pretty formatting), otherwise from the cell text.
 * Numbers (e.g. "479.0 PLN"), dates formatted DD-MM-YYYY and plain text are
 * detected automatically.
 */
(function () {
    "use strict";

    function cellValue(cell) {
        if (cell.dataset && cell.dataset.sort !== undefined) {
            return { v: cell.dataset.sort, auto: true };
        }
        return { v: (cell.textContent || "").trim(), auto: false };
    }

    function parseValue(raw) {
        var s = (raw || "").trim();
        if (s === "") return { type: "empty", num: 0, str: "" };

        // DD-MM-YYYY anywhere in the string ("GDN 19-03-2027 · 16:30");
        // a trailing HH:MM (if present) breaks ties within the same day.
        var dm = s.match(/(\d{2})-(\d{2})-(\d{4})(?:[^\d]*(\d{1,2}):(\d{2}))?/);
        if (dm) {
            var ms = Date.UTC(+dm[3], +dm[2] - 1, +dm[1]);
            if (dm[4] !== undefined) ms += ((+dm[4]) * 60 + (+dm[5])) * 60000;
            return { type: "num", num: ms, str: s };
        }

        // first number in the string ("479.0 PLN")
        var nm = s.replace(",", ".").match(/-?\d+(?:\.\d+)?/);
        if (nm) {
            return { type: "num", num: parseFloat(nm[0]), str: s };
        }

        return { type: "str", num: 0, str: s.toLowerCase() };
    }

    function compare(a, b) {
        if (a.type === "empty" && b.type === "empty") return 0;
        if (a.type === "empty") return 1;      // empties sink to the bottom
        if (b.type === "empty") return -1;
        if (a.type === "num" && b.type === "num") return a.num - b.num;
        if (a.type === "num" && b.type === "str") return -1;
        if (a.type === "str" && b.type === "num") return 1;
        return a.str.localeCompare(b.str, "pl");
    }

    function sortTable(table, thIndex, dir) {
        var tbody = table.tBodies[0];
        if (!tbody) return;
        var rows = Array.prototype.slice.call(tbody.rows)
            .filter(function (r) {
                return r.cells.length && r.cells[0].tagName !== "TH";
            });
        rows.sort(function (ra, rb) {
            var ca = ra.cells[thIndex], cb = rb.cells[thIndex];
            if (!ca || !cb) return 0;
            var va = parseValue(cellValue(ca).v);
            var vb = parseValue(cellValue(cb).v);
            // empties always last regardless of direction
            if (va.type === "empty" && vb.type !== "empty") return 1;
            if (vb.type === "empty" && va.type !== "empty") return -1;
            return compare(va, vb) * dir;
        });
        rows.forEach(function (r) { tbody.appendChild(r); });
    }

    function initTable(table) {
        var headerRow = table.tHead && table.tHead.rows[0];
        if (!headerRow) {
            // some templates put the header row in <tbody> — find the row
            // whose cells are all <th>
            for (var i = 0; i < table.rows.length; i++) {
                var cells = table.rows[i].cells;
                if (cells.length && cells[0].tagName === "TH") {
                    headerRow = table.rows[i];
                    break;
                }
            }
        }
        if (!headerRow) return;

        for (var i = 0; i < headerRow.cells.length; i++) {
            (function (idx, th) {
                if (th.tagName !== "TH") return;
                th.classList.add("sortable-head");
                th.title = "Kliknij, aby sortować";
                th.addEventListener("click", function () {
                    var dir = th.dataset.sortDir === "asc" ? -1 : 1;
                    // clear arrows on siblings
                    Array.prototype.forEach.call(
                        headerRow.cells, function (c) {
                            if (c !== th) {
                                delete c.dataset.sortDir;
                                c.classList.remove("sortable-asc",
                                                  "sortable-desc");
                            }
                        });
                    th.dataset.sortDir = dir === 1 ? "asc" : "desc";
                    th.classList.toggle("sortable-asc", dir === 1);
                    th.classList.toggle("sortable-desc", dir === -1);
                    sortTable(table, idx, dir);
                });
            })(i, headerRow.cells[i]);
        }
    }

    document.addEventListener("DOMContentLoaded", function () {
        Array.prototype.forEach.call(
            document.querySelectorAll("table.sortable"), initTable);
    });
})();
