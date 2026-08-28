/*
 * Citation Count Viewer -- frontend.
 *
 * Every control is built from /api/meta at load time, so adding a venue or
 * widening the year range in config/venues.toml needs no change here.
 */
(function () {
  "use strict";

  var meta = null;
  var state = {
    venues: [],      // selected venue keys
    yearFrom: null,
    yearTo: null,
    order: "desc",
    pageSize: 50,
    page: 1
  };
  var inFlight = null;

  var el = {
    toggles: document.getElementById("venue-toggles"),
    allBtn: document.getElementById("venues-all"),
    noneBtn: document.getElementById("venues-none"),
    yearFrom: document.getElementById("year-from"),
    yearTo: document.getElementById("year-to"),
    order: document.getElementById("order"),
    pageSize: document.getElementById("page-size"),
    summary: document.getElementById("summary"),
    tbody: document.getElementById("papers-body"),
    empty: document.getElementById("empty"),
    table: document.getElementById("papers"),
    pagerTop: document.getElementById("pager-top"),
    pagerBottom: document.getElementById("pager-bottom"),
    lastRefresh: document.getElementById("last-refresh")
  };

  function fmt(n) {
    return n.toLocaleString("en-US");
  }

  /* ---------- URL state: makes any view shareable and Back work ---------- */

  function readUrl() {
    var q = new URLSearchParams(window.location.search);
    var keys = meta.venues.map(function (v) { return v.key; });

    if (q.has("venues")) {
      var raw = q.get("venues");
      state.venues = raw === "" ? [] : raw.split(",").filter(function (k) {
        return keys.indexOf(k) !== -1;
      });
    } else {
      state.venues = keys.slice();
    }

    var years = meta.years;
    function year(name, fallback) {
      var v = parseInt(q.get(name), 10);
      return (!isNaN(v) && v >= years.min && v <= years.max) ? v : fallback;
    }
    state.yearFrom = year("year_from", years.min);
    state.yearTo = year("year_to", years.max);
    if (state.yearFrom > state.yearTo) {
      state.yearTo = state.yearFrom;
    }

    state.order = q.get("order") === "asc" ? "asc" : "desc";

    var size = parseInt(q.get("page_size"), 10);
    state.pageSize = meta.page_sizes.indexOf(size) !== -1
      ? size : meta.default_page_size;

    var page = parseInt(q.get("page"), 10);
    state.page = (!isNaN(page) && page >= 1) ? page : 1;
  }

  function writeUrl(replace) {
    var q = new URLSearchParams();
    q.set("venues", state.venues.join(","));
    q.set("year_from", state.yearFrom);
    q.set("year_to", state.yearTo);
    q.set("order", state.order);
    q.set("page_size", state.pageSize);
    q.set("page", state.page);
    var url = window.location.pathname + "?" + q.toString();
    if (replace) {
      window.history.replaceState(null, "", url);
    } else {
      window.history.pushState(null, "", url);
    }
  }

  /* ---------------------------- control build --------------------------- */

  function buildVenues() {
    el.toggles.textContent = "";
    meta.venues.forEach(function (venue) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "venue-toggle";
      btn.dataset.key = venue.key;
      btn.title = fmt(venue.count) + " papers stored";

      var mark = document.createElement("span");
      mark.className = "mark";
      mark.setAttribute("aria-hidden", "true");

      var label = document.createElement("span");
      label.textContent = venue.label;

      var count = document.createElement("span");
      count.className = "count";
      count.textContent = fmt(venue.count);

      btn.appendChild(mark);
      btn.appendChild(label);
      btn.appendChild(count);
      btn.addEventListener("click", function () {
        var i = state.venues.indexOf(venue.key);
        if (i === -1) { state.venues.push(venue.key); } else { state.venues.splice(i, 1); }
        state.page = 1;
        syncVenueButtons();
        refresh();
      });
      el.toggles.appendChild(btn);
    });
    syncVenueButtons();
  }

  function syncVenueButtons() {
    Array.prototype.forEach.call(el.toggles.children, function (btn) {
      var on = state.venues.indexOf(btn.dataset.key) !== -1;
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.querySelector(".mark").textContent = on ? "✓" : "·";
    });
  }

  function buildYearSelects() {
    [el.yearFrom, el.yearTo].forEach(function (select) {
      select.textContent = "";
      for (var y = meta.years.min; y <= meta.years.max; y++) {
        var opt = document.createElement("option");
        opt.value = String(y);
        opt.textContent = String(y);
        select.appendChild(opt);
      }
    });
    el.yearFrom.value = String(state.yearFrom);
    el.yearTo.value = String(state.yearTo);

    // Keep the range from inverting: moving one end past the other pushes it.
    el.yearFrom.addEventListener("change", function () {
      state.yearFrom = parseInt(el.yearFrom.value, 10);
      if (state.yearFrom > state.yearTo) {
        state.yearTo = state.yearFrom;
        el.yearTo.value = String(state.yearTo);
      }
      state.page = 1;
      refresh();
    });
    el.yearTo.addEventListener("change", function () {
      state.yearTo = parseInt(el.yearTo.value, 10);
      if (state.yearTo < state.yearFrom) {
        state.yearFrom = state.yearTo;
        el.yearFrom.value = String(state.yearFrom);
      }
      state.page = 1;
      refresh();
    });
  }

  function buildPageSizes() {
    el.pageSize.textContent = "";
    meta.page_sizes.forEach(function (n) {
      var opt = document.createElement("option");
      opt.value = String(n);
      opt.textContent = String(n);
      el.pageSize.appendChild(opt);
    });
    el.pageSize.value = String(state.pageSize);
    el.pageSize.addEventListener("change", function () {
      state.pageSize = parseInt(el.pageSize.value, 10);
      state.page = 1;
      refresh();
    });

    el.order.value = state.order;
    el.order.addEventListener("change", function () {
      state.order = el.order.value;
      state.page = 1;
      refresh();
    });

    el.allBtn.addEventListener("click", function () {
      state.venues = meta.venues.map(function (v) { return v.key; });
      state.page = 1;
      syncVenueButtons();
      refresh();
    });
    el.noneBtn.addEventListener("click", function () {
      state.venues = [];
      state.page = 1;
      syncVenueButtons();
      refresh();
    });
  }

  /* ------------------------------ rendering ----------------------------- */

  function renderPager(container, data) {
    container.textContent = "";
    if (data.total === 0) { return; }

    function button(label, targetPage, disabled, aria) {
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.disabled = disabled;
      b.setAttribute("aria-label", aria);
      if (!disabled) {
        b.addEventListener("click", function () {
          state.page = targetPage;
          refresh();
          window.scrollTo({ top: 0, behavior: "smooth" });
        });
      }
      return b;
    }

    var first = data.page <= 1;
    var last = data.page >= data.total_pages;
    container.appendChild(button("«", 1, first, "First page"));
    container.appendChild(button("‹", data.page - 1, first, "Previous page"));

    var indicator = document.createElement("span");
    indicator.className = "page-indicator";
    indicator.textContent = "Page " + fmt(data.page) + " / " + fmt(data.total_pages);
    container.appendChild(indicator);

    container.appendChild(button("›", data.page + 1, last, "Next page"));
    container.appendChild(button("»", data.total_pages, last, "Last page"));
  }

  function render(data) {
    state.page = data.page;

    el.tbody.textContent = "";
    var startRank = (data.page - 1) * data.page_size;

    data.items.forEach(function (item, i) {
      var tr = document.createElement("tr");

      var rank = document.createElement("td");
      rank.className = "col-rank";
      rank.textContent = fmt(startRank + i + 1);

      var title = document.createElement("td");
      title.className = "col-title";
      var a = document.createElement("a");
      a.href = item.link;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = item.title;   // textContent, never innerHTML: titles are data
      title.appendChild(a);

      var venue = document.createElement("td");
      venue.className = "col-venue";
      venue.textContent = item.venue;

      var year = document.createElement("td");
      year.className = "col-year";
      year.textContent = String(item.year);

      var cites = document.createElement("td");
      cites.className = "col-cites";
      cites.textContent = fmt(item.citation_count);

      tr.appendChild(rank);
      tr.appendChild(title);
      tr.appendChild(venue);
      tr.appendChild(year);
      tr.appendChild(cites);
      el.tbody.appendChild(tr);
    });

    var none = data.total === 0;
    el.table.hidden = none;
    el.empty.hidden = !none;
    if (none) {
      el.empty.textContent = state.venues.length === 0
        ? "No venues selected. Turn on at least one venue above."
        : "No papers match these filters.";
    }

    if (none) {
      el.summary.textContent = "0 papers";
    } else {
      var from = startRank + 1;
      var to = startRank + data.items.length;
      el.summary.textContent = "";
      var strong = document.createElement("strong");
      strong.textContent = fmt(data.total);
      el.summary.appendChild(document.createTextNode("Showing " + fmt(from) + "–" + fmt(to) + " of "));
      el.summary.appendChild(strong);
      el.summary.appendChild(document.createTextNode(" papers"));
    }

    renderPager(el.pagerTop, data);
    renderPager(el.pagerBottom, data);
  }

  /* ------------------------------- fetching ----------------------------- */

  function refresh(replaceHistory) {
    writeUrl(!!replaceHistory);

    // Abort any request still in flight: filters can change faster than the
    // server answers, and a stale response must not overwrite a newer one.
    if (inFlight) { inFlight.abort(); }
    var controller = new AbortController();
    inFlight = controller;
    document.body.classList.add("loading");

    var q = new URLSearchParams();
    q.set("venues", state.venues.join(","));
    q.set("year_from", state.yearFrom);
    q.set("year_to", state.yearTo);
    q.set("order", state.order);
    q.set("page", state.page);
    q.set("page_size", state.pageSize);

    fetch("/api/papers?" + q.toString(), { signal: controller.signal })
      .then(function (r) {
        if (!r.ok) { return r.json().then(function (b) { throw new Error(b.detail || r.statusText); }); }
        return r.json();
      })
      .then(function (data) {
        if (controller !== inFlight) { return; }
        render(data);
        writeUrl(true);  // page may have been clamped server-side
      })
      .catch(function (err) {
        if (err.name === "AbortError") { return; }
        el.table.hidden = true;
        el.empty.hidden = false;
        el.empty.textContent = "Error: " + err.message;
        el.summary.textContent = "";
      })
      .finally(function () {
        if (controller === inFlight) {
          inFlight = null;
          document.body.classList.remove("loading");
        }
      });
  }

  /* -------------------------------- boot -------------------------------- */

  fetch("/api/meta")
    .then(function (r) {
      if (!r.ok) { return r.json().then(function (b) { throw new Error(b.detail || r.statusText); }); }
      return r.json();
    })
    .then(function (data) {
      meta = data;
      readUrl();
      buildVenues();
      buildYearSelects();
      buildPageSizes();

      if (meta.last_refresh) {
        el.lastRefresh.textContent =
          "Last updated " + meta.last_refresh.replace("T", " ").replace("+00:00", "") +
          " UTC • " + fmt(meta.total_papers) + " papers indexed.";
      }

      window.addEventListener("popstate", function () {
        readUrl();
        syncVenueButtons();
        el.yearFrom.value = String(state.yearFrom);
        el.yearTo.value = String(state.yearTo);
        el.order.value = state.order;
        el.pageSize.value = String(state.pageSize);
        refresh(true);
      });

      refresh(true);
    })
    .catch(function (err) {
      el.summary.textContent = "";
      el.table.hidden = true;
      el.empty.hidden = false;
      el.empty.textContent = "Could not load configuration: " + err.message;
    });
})();
