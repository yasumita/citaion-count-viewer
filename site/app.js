/*
 * Citation Count Viewer -- frontend.
 *
 * Every control is built from data/meta.json at load time, so adding a venue
 * or widening the year range in config/venues.toml needs no change here.
 * Paper data is fetched per (venue, year) partition as the filters need it;
 * the query logic itself lives in query.js.
 */
(function () {
  "use strict";

  var DATA_FORMAT = 1;  // the meta.json "format" this script understands
  var Q = window.CCVQuery;

  var meta = null;
  var state = {
    venues: [],      // selected venue keys
    yearFrom: null,
    yearTo: null,
    order: "desc",
    pageSize: 50,
    page: 1
  };
  var loaded = {};        // "venue/year" -> rows, once fetched
  var loading = {};       // "venue/year" -> Promise of rows, so each is requested once
  var sortedCache = { key: null, papers: null };
  var generation = 0;     // bumped per refresh so stale loads don't render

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
    state = Q.stateFromQuery(meta, window.location.search);
  }

  function writeUrl(replace) {
    var url = window.location.pathname + "?" + Q.queryFromState(state);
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
      a.href = Q.paperLink(item.ref);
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

  function partKey(part) {
    return part.venue + "/" + part.year;
  }

  function loadPartition(part) {
    var key = partKey(part);
    if (!loading[key]) {
      // The version changes with every export, so a browser never mixes
      // cached partitions from an older export with the current meta.json.
      var url = "data/papers/" + encodeURIComponent(part.venue) + "/" + part.year +
        ".json?v=" + encodeURIComponent(meta.version);
      loading[key] = fetch(url)
        .then(function (r) {
          if (!r.ok) { throw new Error("could not load " + key + " (HTTP " + r.status + ")"); }
          return r.json();
        })
        .then(function (body) {
          loaded[key] = body.papers;
          return body.papers;
        })
        .catch(function (err) {
          delete loading[key];  // let the next refresh retry it
          throw err;
        });
    }
    return loading[key];
  }

  function sortedFor(parts) {
    var key = state.order + "|" + parts.map(partKey).join(",");
    if (sortedCache.key !== key) {
      sortedCache = {
        key: key,
        papers: Q.sortPapers(meta, parts, function (p) { return loaded[partKey(p)]; }, state.order)
      };
    }
    return sortedCache.papers;
  }

  function show(parts) {
    render(Q.pageOf(sortedFor(parts), state.page, state.pageSize));
    writeUrl(true);  // the page may have been clamped to the last one
  }

  function showError(message) {
    el.table.hidden = true;
    el.empty.hidden = false;
    el.empty.textContent = message;
    el.summary.textContent = "";
    renderPager(el.pagerTop, { total: 0 });
    renderPager(el.pagerBottom, { total: 0 });
  }

  function refresh(replaceHistory) {
    writeUrl(!!replaceHistory);

    // Filters can change faster than partitions download; the generation
    // check keeps a slow, older load from overwriting a newer view.
    var gen = ++generation;
    var parts = Q.partitionsFor(meta, state.venues, state.yearFrom, state.yearTo);
    var pending = parts.filter(function (p) { return !loaded[partKey(p)]; });
    document.body.classList.toggle("loading", pending.length > 0);
    if (pending.length === 0) {
      show(parts);
      return;
    }

    var done = 0;
    el.summary.textContent = "Loading papers…";
    Promise.all(pending.map(function (p) {
      return loadPartition(p).then(function () {
        done++;
        if (gen === generation) {
          el.summary.textContent = "Loading papers… " + done + " / " + pending.length;
        }
      });
    }))
      .then(function () {
        if (gen === generation) { show(parts); }
      })
      .catch(function (err) {
        if (gen === generation) { showError("Error: " + err.message); }
      })
      .finally(function () {
        if (gen === generation) { document.body.classList.remove("loading"); }
      });
  }

  /* -------------------------------- boot -------------------------------- */

  // no-cache: revalidate on every visit, so a new export shows up at once
  // instead of after the host's cache lifetime.
  fetch("data/meta.json", { cache: "no-cache" })
    .then(function (r) {
      if (!r.ok) {
        throw new Error(r.status === 404
          ? "data/meta.json not found. An administrator must run 'cvadmin export'."
          : "HTTP " + r.status);
      }
      return r.json();
    })
    .then(function (data) {
      if (data.format !== DATA_FORMAT) {
        throw new Error("unsupported data format " + data.format + "; try reloading the page");
      }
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
      showError("Could not load configuration: " + err.message);
    });
})();
