/*
 * Citation Count Viewer -- query logic over the exported data.
 *
 * GitHub Pages serves static files only, so the filtering, sorting and paging
 * that a server used to do happen here, over the partition files written by
 * `cvadmin export`. Nothing in this file touches the DOM, so the test suite
 * runs it under Node too (tests/test_query_js.py).
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  } else {
    root.CCVQuery = api;
  }
}(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var ARXIV = "arXiv:";

  /* Expand a row's compact link target (see src/citation_viewer/export.py). */
  function paperLink(ref) {
    if (ref.indexOf(ARXIV) === 0) {
      return "https://arxiv.org/abs/" + ref.slice(ARXIV.length);
    }
    if (/^https?:\/\//.test(ref)) {
      return ref;
    }
    return "https://www.semanticscholar.org/paper/" + encodeURIComponent(ref);
  }

  /*
   * Footer text saying how current the citation counts are. A refresh can
   * cover only some years, so different partitions may have been fetched on
   * different days; meta.fetched_range spans them all.
   */
  function freshnessText(meta) {
    var range = meta.fetched_range;
    if (!range) {
      return "";
    }
    var oldest = range.oldest.slice(0, 10);
    var newest = range.newest.slice(0, 10);
    if (oldest === newest) {
      return "Citation counts as of " + newest + " (UTC).";
    }
    return "Citation counts fetched between " + oldest + " and " + newest +
      " (UTC), depending on venue and year.";
  }

  /* ---------------- URL query string <-> view state ---------------- */

  /*
   * Read the view state from a query string, repairing anything a hand-edited
   * or stale URL may hold: unknown or repeated venues are dropped, and years
   * outside the configured range, unsupported page sizes and bad page numbers
   * fall back to their defaults. A missing `venues` means all venues; an empty
   * one means none (the user switched every venue off).
   */
  function stateFromQuery(meta, search) {
    var q = new URLSearchParams(search);
    var keys = meta.venues.map(function (v) { return v.key; });

    var venues = [];
    if (q.has("venues")) {
      q.get("venues").split(",").forEach(function (k) {
        if (keys.indexOf(k) !== -1 && venues.indexOf(k) === -1) { venues.push(k); }
      });
    } else {
      venues = keys.slice();
    }

    var years = meta.years;
    function year(name, fallback) {
      var v = parseInt(q.get(name), 10);
      return (!isNaN(v) && v >= years.min && v <= years.max) ? v : fallback;
    }
    var yearFrom = year("year_from", years.min);
    var yearTo = year("year_to", years.max);
    if (yearFrom > yearTo) { yearTo = yearFrom; }

    var size = parseInt(q.get("page_size"), 10);
    var page = parseInt(q.get("page"), 10);

    return {
      venues: venues,
      yearFrom: yearFrom,
      yearTo: yearTo,
      order: q.get("order") === "asc" ? "asc" : "desc",
      pageSize: meta.page_sizes.indexOf(size) !== -1 ? size : meta.default_page_size,
      page: (!isNaN(page) && page >= 1) ? page : 1
    };
  }

  function queryFromState(state) {
    var q = new URLSearchParams();
    q.set("venues", state.venues.join(","));
    q.set("year_from", state.yearFrom);
    q.set("year_to", state.yearTo);
    q.set("order", state.order);
    q.set("page_size", state.pageSize);
    q.set("page", state.page);
    return q.toString();
  }

  /* ----------------------------- querying ----------------------------- */

  /*
   * The non-empty partitions a selection covers, in a fixed order: venues as
   * listed in meta.json, then years ascending. Empty partitions have no file.
   */
  function partitionsFor(meta, venues, yearFrom, yearTo) {
    var out = [];
    meta.venues.forEach(function (v) {
      if (venues.indexOf(v.key) === -1) { return; }
      var counts = meta.partitions[v.key] || {};
      for (var y = yearFrom; y <= yearTo; y++) {
        if (counts[y]) { out.push({ venue: v.key, year: y }); }
      }
    });
    return out;
  }

  /*
   * Merge partitions into one list sorted by citation count.
   *
   * `parts` comes from partitionsFor() and `rowsFor(part)` returns that
   * partition's rows. Array.prototype.sort is stable (ES2019) and rows go in
   * in a fixed order, so tied papers always keep the same relative order:
   * paging through ties never repeats or skips a paper, and a shared URL
   * shows everyone the same page.
   */
  function sortPapers(meta, parts, rowsFor, order) {
    var labels = {};
    meta.venues.forEach(function (v) { labels[v.key] = v.label; });

    var papers = [];
    parts.forEach(function (part) {
      rowsFor(part).forEach(function (row) {
        papers.push({
          title: row[0],
          citation_count: row[1],
          ref: row[2],
          venue_key: part.venue,
          venue: labels[part.venue],
          year: part.year
        });
      });
    });

    var sign = order === "asc" ? 1 : -1;
    papers.sort(function (a, b) { return sign * (a.citation_count - b.citation_count); });
    return papers;
  }

  /* One page of a sorted list; a page past the end clamps to the last one. */
  function pageOf(sorted, page, pageSize) {
    var total = sorted.length;
    var totalPages = Math.max(1, Math.ceil(total / pageSize));
    var current = Math.min(Math.max(1, page), totalPages);
    var start = (current - 1) * pageSize;
    return {
      total: total,
      page: current,
      page_size: pageSize,
      total_pages: totalPages,
      items: sorted.slice(start, start + pageSize)
    };
  }

  return {
    paperLink: paperLink,
    freshnessText: freshnessText,
    stateFromQuery: stateFromQuery,
    queryFromState: queryFromState,
    partitionsFor: partitionsFor,
    sortPapers: sortPapers,
    pageOf: pageOf
  };
}));
