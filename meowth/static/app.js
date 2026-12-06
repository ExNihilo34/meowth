/* Meowth dashboard. No framework, nothing loaded from the internet.
   Every piece of text that comes from the server is inserted with textContent. */
(function () {
  "use strict";

  var TOKEN_KEY = "meowth.token";
  var REFRESH_MS = 5000;
  var SERIES_MS = 60000;
  var CONFIRM_SECONDS = 120;
  var COLORS = { a: "#10a5c6", b: "#8672ec", surface: "#06080a", grid: "#1e2830", axis: "#a3b1bc" };

  var token = null;
  var state = null;
  var series = { equity: [], income: [], benchmark: [] };
  var rangeDays = 0;
  var showTables = false;
  var charts = {};
  var armed = null; // { key, code, symbol, deadline, timer }
  var knownKinds = {};
  var failing = false;

  function $(id) { return document.getElementById(id); }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }

  function money(value) {
    var n = Number(value);
    if (!isFinite(n)) { return "n/a"; }
    var text = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return (n < 0 ? "-$" : "$") + text;
  }

  function axisMoney(value) {
    var n = Number(value);
    var size = Math.abs(n);
    if (size >= 1e6) { return "$" + (n / 1e6).toFixed(1) + "M"; }
    if (size >= 1e4) { return "$" + (n / 1e3).toFixed(0) + "K"; }
    return "$" + n.toLocaleString("en-US", { maximumFractionDigits: size < 10 ? 2 : 0 });
  }

  function when(ts) {
    var d = new Date(ts);
    if (isNaN(d.getTime())) { return String(ts); }
    return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function day(ts) {
    var d = new Date(ts);
    if (isNaN(d.getTime())) { return String(ts); }
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  // ---------------------------------------------------------------- access key

  function readToken() {
    var hash = window.location.hash || "";
    var match = /(?:^#|&)token=([^&]+)/.exec(hash);
    if (match) {
      try { window.sessionStorage.setItem(TOKEN_KEY, decodeURIComponent(match[1])); } catch (e) { /* storage off */ }
      token = decodeURIComponent(match[1]);
      if (window.history && window.history.replaceState) {
        window.history.replaceState(null, "", window.location.pathname);
      } else {
        window.location.hash = "";
      }
      return;
    }
    try { token = window.sessionStorage.getItem(TOKEN_KEY); } catch (e) { token = null; }
  }

  function lock() {
    token = null;
    try { window.sessionStorage.removeItem(TOKEN_KEY); } catch (e) { /* storage off */ }
    $("cockpit").hidden = true;
    $("locked").hidden = false;
    $("mode-badge").textContent = "Locked";
    $("mode-badge").className = "badge";
    $("stop-button").hidden = true;
    $("resume-button").hidden = true;
  }

  function api(method, path, body) {
    var options = { method: method, headers: { "Authorization": "Bearer " + token }, cache: "no-store" };
    if (method === "POST") {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body === undefined ? {} : body);
    }
    return fetch(path, options).then(function (response) {
      if (response.status === 401) { lock(); throw new Error("locked"); }
      return response.json().then(function (data) {
        return { ok: response.ok, status: response.status, data: data };
      });
    });
  }

  function notice(text) {
    var strip = $("notice");
    if (!text) { strip.hidden = true; strip.textContent = ""; return; }
    strip.textContent = text;
    strip.hidden = false;
  }

  var flashTimer = null;
  function flash(text) {
    notice(text);
    if (flashTimer) { window.clearTimeout(flashTimer); }
    flashTimer = window.setTimeout(function () { if (!failing) { notice(""); } }, 6000);
  }

  // ---------------------------------------------------------------- state

  function renderState() {
    var s = state;
    var live = s.mode === "live";
    var paused = !!s.live_paused;
    var badge = $("mode-badge");
    badge.textContent = live ? (paused ? "LIVE, PAUSED" : "LIVE") : "PRACTICE";
    badge.className = "badge " + (live ? (paused ? "is-paused" : "is-live") : "is-practice");
    badge.title = live ? "Real money" : "Pretend money";
    $("dry-badge").hidden = !s.dry_run;

    var pausedText = "";
    if (live && paused) {
      pausedText = "Live trading is paused: " + (s.mode_reason || "see the log") +
        ". These are your real positions. Meowth sends no orders until this is fixed.";
    } else if (s.trading_paused) {
      pausedText = "Not trading. " + s.trading_paused + ". The numbers below are practice money.";
    }
    $("paused-text").textContent = pausedText;
    $("paused-strip").hidden = !pausedText;

    var attention = s.attention || [];
    $("attention-strip").hidden = !s.needs_attention;
    var attentionList = $("attention-list");
    clear(attentionList);
    attention.forEach(function (line) { attentionList.appendChild(el("li", null, line)); });

    var notes = (s.notices || []).concat((s.config_warnings || []).map(function (text) { return "Settings: " + text; }));
    var notesList = $("notes");
    clear(notesList);
    notes.forEach(function (text) { notesList.appendChild(el("li", null, text)); });
    notesList.hidden = notes.length === 0;

    var phone = $("phone-note");
    phone.hidden = s.phone_approvals !== "offline";
    phone.textContent = s.phone_approvals === "offline"
      ? "Phone approvals are offline right now (Discord is not connected). Use the buttons here; Meowth keeps trying to reconnect."
      : "";
    $("prices-note").textContent = s.prices_info && s.prices_info.note ? s.prices_info.note : "";

    $("run-state").textContent = (live ? "Real money. " : "Pretend money. ") +
      (paused || s.trading_paused ? "Not trading." : (s.stopped ? "Stopped." : "Running."));
    $("stop-button").hidden = !!s.stopped;
    $("resume-button").hidden = !s.stopped;
    $("stopped-strip").hidden = !s.stopped;

    var income = Number(s.lifetime_income_usd) || 0;
    $("income").textContent = money(income);

    var invested = Number(s.invested_usd) || 0;
    var cap = Number(s.pot_cap_usd) || 0;
    var share = cap > 0 ? Math.max(0, Math.min(1, invested / cap)) : 0;
    $("pot-fill").style.width = (share * 100).toFixed(1) + "%";
    var reserved = Number(s.reserved_usd) || 0;
    var caption = money(invested) + " of the " + money(cap) + " pot cap is invested (" + Math.round(share * 100) + "%)" +
      (reserved > 0 ? "; " + money(reserved) + " more is set aside for open buy orders" : "");
    $("pot-caption").textContent = caption;
    $("pot-meter").setAttribute("aria-label", caption);
    $("invested").textContent = money(invested);
    $("cash").textContent = money(s.cash_usd);
    $("equity").textContent = money(s.equity_usd);

    var unrealized = Number(s.unrealized_pnl_usd) || 0;
    var slot = $("unrealized");
    clear(slot);
    slot.appendChild(deltaNode(unrealized));

    var core = Math.round((Number(s.core_weight) || 0) * 100);
    $("core-note").textContent = core > 0
      ? "Index core: " + core + "% of the pot is held in " + s.core_symbol + " for good. This is set in config.toml; this page cannot change it."
      : "Index core: off (0% held in " + s.core_symbol + " for good). This is set in config.toml; this page cannot change it.";

    renderOrders(s.open_orders || []);
    renderPositions();
    renderApprovals(s.pending_approvals || []);
    $("updated").textContent = "Updated " + new Date().toLocaleTimeString();
  }

  var STATE_WORDS = {
    sending: "being sent",
    submitted: "received by the broker, not filled yet",
    uncertain: "outcome unknown; Meowth is looking it up and will not send it twice",
    not_found: "the broker has no record of it; it will be sent again under the same reference"
  };

  function renderOrders(list) {
    $("orders-panel").hidden = list.length === 0;
    $("orders-count").textContent = list.length ? list.length + (list.length === 1 ? " order" : " orders") : "";
    var body = $("orders-body");
    clear(body);
    list.forEach(function (order) {
      var row = el("tr");
      var head = el("th", null, order.symbol || "?");
      head.scope = "row";
      row.appendChild(head);
      row.appendChild(el("td", null, order.side === "sell" ? "Sell" : "Buy"));
      row.appendChild(el("td", "num", money(order.notional_usd)));
      row.appendChild(el("td", null, when(order.since)));
      var words = order.waiting_for || STATE_WORDS[order.state] || String(order.state);
      var cell = el("td", null, words);
      if (order.stuck && order.settle_command) {
        // Only for an order Meowth has stopped trying to resolve: both commands, neither assumed, no --yes.
        cell.appendChild(el("div", "ask-meta", "Meowth has stopped trying to resolve this order. Check the Robinhood app first, then run ONE of:"));
        cell.appendChild(el("code", "settle-command", order.settle_command));
      } else if (order.still_checking) {
        cell.appendChild(el("div", "ask-meta", "Meowth is still checking this order."));
      }
      row.appendChild(cell);
      body.appendChild(row);
    });
  }

  function deltaNode(amount) {
    if (Math.abs(amount) < 0.005) { amount = 0; }
    var wrap = el("span", "delta" + (amount > 0 ? " is-up" : ""));
    var mark = amount > 0 ? "▲" : (amount < 0 ? "▼" : "■");
    var word = amount > 0 ? "up " : (amount < 0 ? "down " : "");
    wrap.appendChild(el("span", "delta-mark", mark));
    wrap.appendChild(el("span", null, word + money(Math.abs(amount))));
    return wrap;
  }

  // ---------------------------------------------------------------- liquidate (two steps)

  function disarm() {
    if (armed && armed.timer) { window.clearInterval(armed.timer); }
    armed = null;
  }

  function arm(key, symbol) {
    api("POST", "/api/liquidate", { symbol: symbol }).then(function (result) {
      if (!result.ok || !result.data.confirm_code) {
        flash("Liquidate could not be prepared: " + (result.data.error || "unknown reason"));
        return;
      }
      disarm();
      armed = { key: key, code: result.data.confirm_code, symbol: symbol, deadline: Date.now() + CONFIRM_SECONDS * 1000, timer: null };
      armed.timer = window.setInterval(function () {
        if (!armed || Date.now() >= armed.deadline) { disarm(); }
        renderPositions();
      }, 1000);
      renderPositions();
    }).catch(function () { /* handled by the refresh loop */ });
  }

  function confirmLiquidate() {
    if (!armed) { return; }
    var code = armed.code;
    var label = armed.symbol === null ? "every position" : armed.symbol;
    disarm();
    renderPositions();
    api("POST", "/api/liquidate/confirm", { confirm_code: code }).then(function (result) {
      if (!result.ok) {
        flash("Nothing was sold: " + (result.data.error || "the confirmation was not accepted"));
        return;
      }
      var sold = result.data.sold || [];
      var dry = sold.length > 0 && sold.every(function (item) { return item.status === "dry_run"; });
      var done = sold.filter(function (item) { return item.status === "filled"; }).length;
      var waiting = sold.filter(function (item) {
        return item.status === "submitted" || item.status === "open" || item.status === "uncertain" || item.status === "not_found";
      }).length;
      if (sold.length === 0) { flash("Nothing to sell."); }
      else if (dry) { flash("Dry run: nothing was sold. The intended sells are in the activity log."); }
      else if (result.data.ok === false) {
        flash((done + waiting === 0 ? "Nothing was sold. " : "Not everything was sold. ") + (result.data.message || "See the activity log."));
      }
      else if (waiting > 0) { flash("Sell orders sent for " + label + "; " + waiting + " not filled yet. They are listed under Open orders."); }
      else { flash("Sold: " + label + "."); }
      refresh();
    }).catch(function () { /* handled by the refresh loop */ });
  }

  function liquidateControls(key, symbol, label) {
    var slot = el("div", "confirm-slot");
    if (armed && armed.key === key) {
      var seconds = Math.max(0, Math.ceil((armed.deadline - Date.now()) / 1000));
      slot.appendChild(el("span", "confirm-note", "Sure? " + seconds + " s left"));
      var yes = el("button", "btn btn-solid btn-small", symbol === null ? "Confirm: sell everything" : "Confirm: sell all " + symbol);
      yes.type = "button";
      yes.addEventListener("click", confirmLiquidate);
      var no = el("button", "btn btn-plain btn-small", "Keep");
      no.type = "button";
      no.addEventListener("click", function () { disarm(); renderPositions(); });
      slot.appendChild(yes);
      slot.appendChild(no);
    } else {
      var start = el("button", "btn btn-small", label);
      start.type = "button";
      start.addEventListener("click", function () { arm(key, symbol); });
      slot.appendChild(start);
    }
    return slot;
  }

  function renderPositions() {
    if (!state) { return; }
    var positions = state.positions || {};
    var prices = state.prices || {};
    var names = Object.keys(positions).sort();
    var body = $("positions-body");
    clear(body);
    $("positions-table").hidden = names.length === 0;
    $("positions-empty").hidden = names.length !== 0;

    var all = $("liquidate-all");
    clear(all);
    if (names.length > 0) {
      var controls = liquidateControls("*", null, "Liquidate everything");
      while (controls.firstChild) { all.appendChild(controls.firstChild); }
    }

    names.forEach(function (symbol) {
      var held = positions[symbol];
      var price = Number(prices[symbol]);
      var worth = Number(held.quantity) * price;
      var gain = worth - Number(held.cost_basis_usd);
      var row = el("tr");
      var head = el("th", null, symbol);
      head.scope = "row";
      row.appendChild(head);
      row.appendChild(el("td", "num", Number(held.quantity).toLocaleString("en-US", { minimumFractionDigits: 4, maximumFractionDigits: 6 })));
      row.appendChild(el("td", "num", money(price)));
      row.appendChild(el("td", "num", money(worth)));
      row.appendChild(el("td", "num", money(held.cost_basis_usd)));
      var gainCell = el("td", "num");
      gainCell.appendChild(deltaNode(gain));
      row.appendChild(gainCell);
      var action = el("td");
      action.appendChild(liquidateControls(symbol, symbol, "Liquidate " + symbol));
      row.appendChild(action);
      body.appendChild(row);
    });
  }

  // ---------------------------------------------------------------- approvals

  function decide(id, action) {
    api("POST", "/api/approvals/" + encodeURIComponent(id) + "/" + action, {}).then(function (result) {
      if (result.ok) { flash(action === "approve" ? "Approved. " + goesOut() : "Denied. The order will not be placed."); }
      else { flash("No change: " + (result.data.error || "this request can no longer be decided")); }
      refresh();
    }).catch(function () { /* handled by the refresh loop */ });
  }

  // When an approved order is sent, and until when a yes given now can be used.
  function goesOut() {
    var w = (state && state.approval_window) || {};
    if (!w.good_until) { return "Meowth places the order in the next trading window."; }
    return (w.open_now
      ? "Meowth sends the order within a few minutes, while today's trading window is open."
      : "Meowth sends the order when the next trading window opens, " + when(w.next_open) + ".") +
      " Your yes is good until " + when(w.good_until) + "; after that Meowth asks again.";
  }

  function renderApprovals(list) {
    var panel = $("approvals-panel");
    var holder = $("approvals-list");
    clear(holder);
    panel.className = "panel" + (list.length ? " needs-you" : "");
    $("approvals-empty").hidden = list.length !== 0;
    $("approvals-count").textContent = list.length ? list.length + (list.length === 1 ? " order" : " orders") : "";
    list.forEach(function (item) {
      var order = item.order || {};
      var row = el("li");
      var text = el("div");
      var side = order.side === "sell" ? "Sell" : "Buy";
      text.appendChild(el("div", "ask-main", side + " about " + money(order.notional_usd) + " of " + String(order.symbol || "?")));
      var real = order.mode === "live" ? "Real money. " : "Practice money. ";
      text.appendChild(el("div", "ask-meta", real + "Asked " + when(item.created_at) + ", expires " + when(item.expires_at) + "."));
      var w = (state && state.approval_window) || {};
      if (w.good_until) {
        text.appendChild(el("div", "ask-meta", "A yes given now is good until " + when(w.good_until) +
          ", for this fund and about this amount. After that, or if the amount changes, Meowth asks again."));
      }
      row.appendChild(text);
      var buttons = el("div", "ask-buttons");
      var approve = el("button", "btn btn-solid", "Approve");
      approve.type = "button";
      approve.addEventListener("click", function () { decide(item.id, "approve"); });
      var deny = el("button", "btn btn-plain", "Deny");
      deny.type = "button";
      deny.addEventListener("click", function () { decide(item.id, "deny"); });
      buttons.appendChild(approve);
      buttons.appendChild(deny);
      row.appendChild(buttons);
      holder.appendChild(row);
    });
  }

  // ---------------------------------------------------------------- activity

  function renderActivity(rows) {
    var select = $("activity-kind");
    rows.forEach(function (row) {
      if (!knownKinds[row.kind]) {
        knownKinds[row.kind] = true;
        var option = el("option", null, row.kind);
        option.value = row.kind;
        select.appendChild(option);
      }
    });
    var list = $("activity-list");
    clear(list);
    $("activity-empty").hidden = rows.length !== 0;
    rows.forEach(function (row) {
      var item = el("li");
      var head = el("div", "act-head");
      var time = el("time", "act-time", when(row.ts));
      time.dateTime = String(row.ts);
      head.appendChild(time);
      head.appendChild(el("span", "act-kind", row.kind));
      if (row.data && row.data.dry_run) { head.appendChild(el("span", "act-tag", "dry run")); }
      item.appendChild(head);
      item.appendChild(el("div", "act-message", row.message));
      list.appendChild(item);
    });
  }

  function loadActivity() {
    var kind = $("activity-kind").value;
    var path = "/api/activity?limit=200" + (kind ? "&kind=" + encodeURIComponent(kind) : "");
    return api("GET", path).then(function (result) {
      if (result.ok && Array.isArray(result.data)) { renderActivity(result.data); }
    });
  }

  // ---------------------------------------------------------------- summary

  function isoDay(date) {
    var month = String(date.getMonth() + 1);
    var dayOfMonth = String(date.getDate());
    return date.getFullYear() + "-" + (month.length < 2 ? "0" : "") + month + "-" + (dayOfMonth.length < 2 ? "0" : "") + dayOfMonth;
  }

  function localDay(value, endOfDay) {
    var parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    if (!parts) { return null; }
    var moment = endOfDay
      ? new Date(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3]), 23, 59, 59)
      : new Date(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3]), 0, 0, 0);
    return moment.toISOString().slice(0, 19) + "+00:00";
  }

  function summarize(event) {
    event.preventDefault();
    var start = $("summary-start").value;
    var end = $("summary-end").value;
    if (!start || !end) { return; }
    // The ledger keeps UTC times; the two dates are whole days on this PC's clock.
    var from = localDay(start, false);
    var to = localDay(end, true);
    if (!from || !to) { return; }
    api("GET", "/api/summary?start=" + encodeURIComponent(from) + "&end=" + encodeURIComponent(to)).then(function (result) {
      var figures = $("summary-figures");
      clear(figures);
      if (!result.ok) {
        $("summary-text").textContent = "No summary: " + (result.data.error || "check the two dates");
        figures.hidden = true;
        return;
      }
      var s = result.data;
      $("summary-text").textContent = String(s.text).replace(from, start).replace(to, end);
      [["Fills", String(s.fills)], ["Bought", money(s.buys_usd)], ["Sold", money(s.sells_usd)], ["Fees", money(s.fees_usd)],
        ["Dividends", money(s.dividends_usd)], ["Realized profit or loss", money(s.realized_pnl_usd)],
        ["Deposits", money(s.deposits_usd)], ["Withdrawals", money(s.withdrawals_usd)]].forEach(function (pair) {
        figures.appendChild(el("dt", null, pair[0]));
        figures.appendChild(el("dd", null, pair[1]));
      });
      figures.hidden = false;
    }).catch(function () { /* handled by the refresh loop */ });
  }

  // ---------------------------------------------------------------- charts

  function inRange(points) {
    if (!rangeDays) { return points; }
    var cutoff = Date.now() - rangeDays * 86400000;
    return points.filter(function (p) { return new Date(p[0]).getTime() >= cutoff; });
  }

  function columns(primary, secondary) {
    var xs = [], a = [], b = [];
    var lookup = {};
    (secondary || []).forEach(function (p) { lookup[p[0]] = p[1]; });
    primary.forEach(function (p) {
      var t = new Date(p[0]).getTime();
      if (isNaN(t)) { return; }
      xs.push(Math.floor(t / 1000));
      a.push(Number(p[1]));
      b.push(lookup[p[0]] === undefined ? null : Number(lookup[p[0]]));
    });
    return secondary ? [xs, a, b] : [xs, a];
  }

  function readoutPlugin(names, colors) {
    var box = null;
    return {
      hooks: {
        init: function (u) {
          box = el("div", "readout");
          box.hidden = true;
          u.over.appendChild(box);
        },
        setCursor: function (u) {
          var idx = u.cursor.idx;
          if (idx === null || idx === undefined || u.cursor.left < 0) { box.hidden = true; return; }
          clear(box);
          box.appendChild(el("div", "readout-date", day(u.data[0][idx] * 1000)));
          names.forEach(function (name, i) {
            var value = u.data[i + 1][idx];
            if (value === null || value === undefined) { return; }
            var row = el("div", "readout-row");
            var label = el("span", "readout-name");
            var key = el("i", "swatch");
            key.style.borderTopColor = colors[i];
            label.appendChild(key);
            label.appendChild(el("span", null, name));
            row.appendChild(label);
            row.appendChild(el("span", "readout-value", money(value)));
            box.appendChild(row);
          });
          box.hidden = false;
          var width = u.over.clientWidth;
          var left = u.cursor.left + 14;
          if (left + box.offsetWidth > width) { left = Math.max(0, u.cursor.left - box.offsetWidth - 14); }
          box.style.left = left + "px";
          box.style.top = "6px";
        }
      }
    };
  }

  function drawChart(key, data, names, colors) {
    var host = $("chart-" + key);
    if (charts[key]) { charts[key].destroy(); charts[key] = null; }
    clear(host);
    var count = data[0].length;
    if (count === 0) {
      host.appendChild(el("p", "plot-empty", "No points in this range yet. Meowth records one point a day while it runs."));
      return;
    }
    var few = count < 45;
    var lines = names.map(function (name, i) {
      return {
        label: name, stroke: colors[i], width: 2, spanGaps: true,
        points: { show: few, size: 8, fill: colors[i], stroke: COLORS.surface, width: 2 }
      };
    });
    var options = {
      width: Math.max(280, host.clientWidth),
      height: 210,
      legend: { show: false },
      cursor: { y: false, points: { size: 9, fill: function (u, i) { return colors[i - 1]; }, stroke: COLORS.surface, width: 2 } },
      scales: { x: { time: true } },
      series: [{}].concat(lines),
      axes: [
        { stroke: COLORS.axis, font: "12px Bahnschrift, 'Segoe UI', sans-serif", grid: { show: false }, ticks: { stroke: COLORS.grid, width: 1 } },
        {
          stroke: COLORS.axis, font: "12px Bahnschrift, 'Segoe UI', sans-serif", size: 62,
          grid: { stroke: COLORS.grid, width: 1 }, ticks: { show: false },
          values: function (u, ticks) { return ticks.map(axisMoney); }
        }
      ],
      plugins: [readoutPlugin(names, colors)]
    };
    if (count === 1) {
      var x = data[0][0];
      options.scales.x.range = function () { return [x - 86400 * 3, x + 86400 * 3]; };
    }
    charts[key] = new window.uPlot(options, data, host);
  }

  function drawTable(key, data, names) {
    var host = $("table-" + key);
    clear(host);
    host.hidden = !showTables;
    if (!showTables) { return; }
    var table = el("table");
    var head = el("tr");
    var first = el("th", null, "Date");
    first.scope = "col";
    head.appendChild(first);
    names.forEach(function (name) {
      var th = el("th", "num", name);
      th.scope = "col";
      head.appendChild(th);
    });
    var thead = el("thead");
    thead.appendChild(head);
    table.appendChild(thead);
    var body = el("tbody");
    for (var i = data[0].length - 1; i >= 0; i--) {
      var row = el("tr");
      row.appendChild(el("td", null, day(data[0][i] * 1000)));
      for (var j = 1; j < data.length; j++) {
        row.appendChild(el("td", "num", data[j][i] === null ? "" : money(data[j][i])));
      }
      body.appendChild(row);
    }
    table.appendChild(body);
    host.appendChild(table);
  }

  function renderCharts() {
    var equity = inRange(series.equity);
    var benchmark = inRange(series.benchmark);
    var income = inRange(series.income);
    var sets = {
      equity: { data: columns(equity, benchmark), names: ["Meowth", "S&P 500 benchmark"], colors: [COLORS.a, COLORS.b] },
      income: { data: columns(income), names: ["Lifetime income"], colors: [COLORS.a] },
      benchmark: { data: columns(benchmark), names: ["S&P 500 benchmark"], colors: [COLORS.b] }
    };
    Object.keys(sets).forEach(function (key) {
      drawChart(key, sets[key].data, sets[key].names, sets[key].colors);
      drawTable(key, sets[key].data, sets[key].names);
    });
    var note = $("charts-note");
    if (series.equity.length && series.benchmark.length) {
      var lastEquity = series.equity[series.equity.length - 1][1];
      var lastBench = series.benchmark[series.benchmark.length - 1][1];
      var gap = lastEquity - lastBench;
      note.textContent = Math.abs(gap) < 0.005
        ? "Level with the S&P 500 benchmark at the last daily point (" + day(series.equity[series.equity.length - 1][0]) + ")."
        : money(Math.abs(gap)) + (gap > 0 ? " ahead of" : " behind") + " the S&P 500 benchmark at the last daily point (" +
          day(series.equity[series.equity.length - 1][0]) + ").";
    } else {
      note.textContent = "";
    }
  }

  function loadSeries() {
    return Promise.all(["equity", "income", "benchmark"].map(function (metric) {
      return api("GET", "/api/series?metric=" + metric).then(function (result) {
        if (result.ok && Array.isArray(result.data.points)) { series[metric] = result.data.points; }
      });
    })).then(renderCharts);
  }

  // ---------------------------------------------------------------- refresh loop

  function refresh() {
    if (!token) { return Promise.resolve(); }
    return api("GET", "/api/state").then(function (result) {
      if (!result.ok) { throw new Error("state"); }
      if (failing) { failing = false; notice(""); }
      state = result.data;
      $("locked").hidden = true;
      $("cockpit").hidden = false;
      renderState();
      return loadActivity();
    }).catch(function (error) {
      if (error && error.message === "locked") { return; }
      failing = true;
      notice("Meowth is not answering. It may have been stopped or restarted. This page keeps trying; if it stays like this, open the dashboard again with open_dashboard.bat.");
    });
  }

  function post(path, done) {
    api("POST", path, {}).then(function (result) {
      if (result.ok) { flash(done); } else { flash("That did not work: " + (result.data.error || "unknown reason")); }
      refresh();
    }).catch(function () { /* handled by the refresh loop */ });
  }

  function start() {
    readToken();
    if (!token) { lock(); return; }

    var today = new Date();
    $("summary-end").value = isoDay(today);
    $("summary-start").value = isoDay(new Date(today.getFullYear(), today.getMonth(), 1));
    $("summary-form").addEventListener("submit", summarize);
    $("activity-kind").addEventListener("change", function () { loadActivity().catch(function () {}); });
    $("stop-button").addEventListener("click", function () { post("/api/stop", "Stopped. No new buys until you press Resume buying."); });
    $("resume-button").addEventListener("click", function () { post("/api/resume", "Resumed. Buying is allowed again."); });

    Array.prototype.forEach.call(document.querySelectorAll(".chip[data-range]"), function (chip) {
      chip.addEventListener("click", function () {
        rangeDays = Number(chip.getAttribute("data-range")) || 0;
        Array.prototype.forEach.call(document.querySelectorAll(".chip[data-range]"), function (other) {
          other.setAttribute("aria-pressed", other === chip ? "true" : "false");
        });
        renderCharts();
      });
    });
    $("table-toggle").addEventListener("click", function () {
      showTables = !showTables;
      $("table-toggle").setAttribute("aria-pressed", showTables ? "true" : "false");
      $("table-toggle").textContent = showTables ? "Hide tables" : "Show as table";
      renderCharts();
    });

    var resizeTimer = null;
    window.addEventListener("resize", function () {
      if (resizeTimer) { window.clearTimeout(resizeTimer); }
      resizeTimer = window.setTimeout(function () {
        Object.keys(charts).forEach(function (key) {
          var host = $("chart-" + key);
          if (charts[key]) { charts[key].setSize({ width: Math.max(280, host.clientWidth), height: 210 }); }
        });
      }, 150);
    });

    refresh().then(function () { if (token) { return loadSeries(); } }).catch(function () {});
    window.setInterval(function () { if (!document.hidden) { refresh(); } }, REFRESH_MS);
    window.setInterval(function () { if (!document.hidden && token) { loadSeries().catch(function () {}); } }, SERIES_MS);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { refresh(); } });
  }

  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", start); } else { start(); }
})();
