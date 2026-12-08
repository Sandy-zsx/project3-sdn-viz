/* T27：P3 流量压测面板 + T30 实时利用率折线图。
   数据全部来自真实 P3 控制器 / 引擎；不做 Mock。 */
(function () {
  "use strict";

  var $ = function (sel) { return document.querySelector(sel); };
  // P3 flow_manager 用 ceil(duration+5) 写 OpenFlow hard_timeout（uint16）。
  var TRACE_DURATION_S = 60000;
  var SAFE_MAX_DURATION_S = 65530;
  var S = {
    ready: false,
    reason: "",
    running: false,
    active: 0,
    startedAt: null,
    startedEver: false,
    stoppedAt: null,
    applied: null,        // {rate, flows}
    busy: false,
    stopping: false,
    chart: null,
    chartError: "",
    chartPhase: "idle",
    chartPolling: false,
    chartResetAt: null,
    lastChartError: "",
    lastError: "",
    validatedOnce: false,
    polling: false,
    lastValidationKey: "",
    lastActive: null,
    lastTotals: null,
    lastRunning: null,
    lastSummaryAt: 0,
    lastActiveLogAt: 0,
    seenErrors: {},
    seenFlowIds: {},
    strategy: "",
    strategyDirty: false,
    traceDoneLogged: false,
    engineDownLogged: false,
    statusErrorLogged: false,
    capturePolling: false,
    captureAt: 0,
    captureMissingLogged: false
  };

  function livePaused() {
    return document.hidden ||
      document.body.classList.contains("is-showcase");
  }

  function pane() { return $("#paneTraffic"); }
  function paneActive() {
    var el = pane();
    return !!el && !el.hidden && el.classList.contains("is-active");
  }

  function fmtElapsed(startedAt) {
    if (!startedAt) return "—";
    var sec = Math.max(0, Math.floor(Date.now() / 1000 - Number(startedAt)));
    if (sec < 60) return sec + " s";
    var m = Math.floor(sec / 60), s = sec % 60;
    if (m < 60) return m + " m " + s + " s";
    return Math.floor(m / 60) + " h " + (m % 60) + " m";
  }

  function fmtUtil(v) {
    if (v == null || !isFinite(Number(v))) return "无数据";
    var n = Number(v);
    if (n === 0) return "0%";
    if (Math.abs(n) < 0.01) return n.toFixed(3) + "%";
    if (Math.abs(n) < 1) return n.toFixed(2) + "%";
    return n.toFixed(1) + "%";
  }

  function fmtClock(ts) {
    if (ts == null || !isFinite(Number(ts))) return "";
    var ms = Number(ts);
    if (ms < 1e12) ms *= 1000;   // 兼容秒/毫秒
    var d = new Date(ms);
    if (!isFinite(d.getTime())) return "";
    return ("0" + d.getHours()).slice(-2) + ":" +
      ("0" + d.getMinutes()).slice(-2) + ":" +
      ("0" + d.getSeconds()).slice(-2);
  }

  function term(tag, cls, text) {
    var d = window.__demo;
    if (d && typeof d.addTerm === "function") {
      d.addTerm(tag, cls || "", text);
    }
  }

  function failedChecks(err) {
    var checks = err && err.checks;
    if (!checks || typeof checks !== "object") return "";
    return Object.keys(checks).filter(function (key) {
      return checks[key] && checks[key].ok === false;
    }).map(function (key) {
      return key + "：" + (checks[key].detail || "失败");
    }).join("；");
  }

  function logValidation(ready, reason) {
    var key = (ready ? "1" : "0") + "|" + (reason || "");
    if (key === S.lastValidationKey) return;
    S.lastValidationKey = key;
    term("P3", ready ? "ok" : "ret",
      "P3 校验" + (ready ? "通过：" : "未通过：") + (reason || "—"));
  }

  function logProgress(data) {
    if (!data) return;
    var errors = Array.isArray(data.errors) ? data.errors : [];
    var fresh = [];
    var runStart = Number(data.started_at || 0);
    if (data.running || S.startedEver) {
      errors.forEach(function (item) {
        var msg = item && (item.message || item.error || String(item));
        var key = String((item && item.ts) || "") + "|" + msg;
        if (!msg || S.seenErrors[key]) return;
        // 页面上一次运行留下的错误不要把新一轮终端刷脏
        if (item && item.ts && runStart &&
            Number(item.ts) < runStart - 1) return;
        S.seenErrors[key] = true;
        fresh.push(msg);
      });
    }
    fresh.slice(0, 3).forEach(function (msg) {
      term("P3", "ret", "引擎错误：" + msg);
    });
    if (fresh.length > 3) {
      term("P3", "ret", "另有 " + (fresh.length - 3) + " 条引擎错误");
    }

    var totals = data.totals || {};
    if (S.lastTotals) {
      var ds = Number(totals.started || 0) - Number(S.lastTotals.started || 0);
      var df = Number(totals.finished || 0) - Number(S.lastTotals.finished || 0);
      var dk = Number(totals.skipped || 0) - Number(S.lastTotals.skipped || 0);
      if (ds || df || dk) {
        term("P3", "", "累计：启动 +" + ds + " / 完成 +" + df +
          " / 跳过 +" + dk);
      }
    }
    S.lastTotals = {
      started: Number(totals.started || 0),
      finished: Number(totals.finished || 0),
      skipped: Number(totals.skipped || 0)
    };

    var active = Number(data.active_flows || 0);
    var now = Date.now();
    if (S.lastActive !== active && (now - S.lastActiveLogAt > 1000 ||
        active === 0)) {
      var target = (S.applied && S.applied.flows) ||
        (data.config && data.config.max_concurrent_flows) || "?";
      if (active !== 0 || S.lastActive) {
        term("P3", active > 0 ? "ok" : "ret",
          "活跃流 " + active + " / " + target + " · 已运行 " +
          fmtElapsed(data.started_at));
      }
      S.lastActive = active;
      S.lastActiveLogAt = now;
    }
    if ((data.running && now - S.lastSummaryAt > 10000) ||
        (data.running && !S.lastSummaryAt)) {
      S.lastSummaryAt = now;
      if (data.running) {
        term("P3", "", "运行摘要：活跃 " + active + " · 启动 " +
          (totals.started == null ? "—" : totals.started) + " · 完成 " +
          (totals.finished == null ? "—" : totals.finished) + " · 跳过 " +
          (totals.skipped == null ? "—" : totals.skipped) + " · 已运行 " +
          fmtElapsed(data.started_at));
      }
    }
    if (data.running && data.trace_done && !S.traceDoneLogged) {
      S.traceDoneLogged = true;
      term("P3", "ok", "trace 已全部下发（" +
        (data.trace_flows == null ? "?" : data.trace_flows) + " 条）");
    }
    if (S.lastRunning === true && !data.running) {
      if (!S.stopping) term("P3", "", "引擎已停止 · 活跃流=" + active);
      S.stoppedAt = Date.now();
      S.lastSummaryAt = 0;
      S.traceDoneLogged = false;
    }
    S.lastRunning = !!data.running;
  }

  function kickLive() {
    var d = window.__demo;
    if (d && typeof d.refreshLive === "function") d.refreshLive();
  }

  function api(path, options) {
    var opts = options || {};
    var init = { method: opts.method || "GET", cache: "no-store" };
    if (opts.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(opts.body);
    }
    return fetch(path, init).then(function (resp) {
      return resp.text().then(function (text) {
        var data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (e) { data = {}; }
        if (!resp.ok) {
          var err = new Error(data.message || data.error ||
            ("HTTP " + resp.status));
          err.status = resp.status;
          err.checks = data.checks;
          err.code = data.error;
          throw err;
        }
        return data;
      });
    });
  }

  function setDot(kind, text) {
    var dot = $("#p3StatusDot");
    if (dot) {
      dot.className = "p3-dot" + (kind ? " " + kind : "");
    }
    var label = $("#p3StatusText");
    if (label) label.textContent = text;
  }

  function setNotice(text) {
    var el = $("#p3Notice");
    if (!el) return;
    el.hidden = !text;
    el.textContent = text || "";
  }

  function setError(text) {
    S.lastError = text || "";
    var el = $("#p3LastError");
    if (el) el.textContent = S.lastError ? ("最近错误：" + S.lastError) : "";
  }

  function readParams() {
    var rate = Number($("#p3RateNum") && $("#p3RateNum").value);
    var flows = Number($("#p3FlowsNum") && $("#p3FlowsNum").value);
    rate = isFinite(rate) ? Math.max(1, Math.min(10, rate)) : 5;
    flows = isFinite(flows) ? Math.max(1, Math.min(30, Math.round(flows))) : 10;
    return { rate: rate, flows: flows };
  }

  function paramsChanged() {
    if (!S.applied) return true;
    var p = readParams();
    return Math.abs(p.rate - S.applied.rate) > 1e-9 ||
      p.flows !== S.applied.flows;
  }

  function readCaptureMeta() {
    var labelEl = $("#p3LoadLabel");
    var noteEl = $("#p3LoadNote");
    var label = labelEl ? labelEl.value : "heavy";
    if (["heavy", "light", "custom"].indexOf(label) < 0) label = "custom";
    var note = noteEl ? String(noteEl.value || "").trim().slice(0, 80) : "";
    return { load_label: label, note: note };
  }

  function updateButtons() {
    var ready = S.ready && !S.busy;
    var start = $("#p3Start");
    var stop = $("#p3Stop");
    var restart = $("#p3Restart");
    if (start) start.disabled = !(ready && !S.running);
    if (stop) stop.disabled = !(S.running || S.busy);
    if (restart) {
      restart.disabled = !(ready && S.running && paramsChanged());
    }
    if (S.running && paramsChanged()) {
      setNotice("参数已修改，请点击【重新启动】生效");
    } else if (S.running) {
      setNotice("");
    } else if (!S.busy) {
      setNotice("");
    }
  }

  function renderStatus(data) {
    if (!data) return;
    S.running = !!data.running;
    if (S.running) S.startedEver = true;
    S.active = Number(data.active_flows || 0);
    S.startedAt = data.started_at || null;
    var errors = Array.isArray(data.errors) ? data.errors : [];
    var runStart = Number(data.started_at || 0);
    var currentErrors = (S.startedEver || data.running)
      ? errors.filter(function (item) {
          return !item.ts || !runStart || Number(item.ts) >= runStart - 1;
        })
      : [];
    if (currentErrors.length) {
      var last = currentErrors[currentErrors.length - 1];
      setError(last.message || last.error || String(last));
    } else {
      setError("");
    }
    logProgress(data);
    var target = (S.applied && S.applied.flows) ||
      (data.config && data.config.max_concurrent_flows) || null;
    var active = $("#p3Active");
    if (active) {
      active.textContent = target ? (S.active + " / " + target) : String(S.active);
    }
    var totals = data.totals || {};
    var totalsEl = $("#p3Totals");
    if (totalsEl) {
      totalsEl.textContent = (totals.started == null ? "—" : totals.started) +
        " / " + (totals.finished == null ? "—" : totals.finished) +
        " / " + (totals.skipped == null ? "—" : totals.skipped);
    }
    var elapsed = $("#p3Elapsed");
    if (elapsed) elapsed.textContent = S.running ? fmtElapsed(S.startedAt) : "—";
    var applied = $("#p3Applied");
    if (applied) {
      applied.textContent = S.applied
        ? (S.applied.rate + " Mbps × " + S.applied.flows + " 条" +
           (S.applied.src ? " · " + S.applied.src + "→" + S.applied.dst : ""))
        : "—";
    }
    if (S.running) {
      var text = "压测运行中 · " + S.active +
        (target ? " / " + target : "") + " 条活跃流";
      if (errors.length) text += " · 错误 " + errors.length;
      if (S.active === 0 && errors.length) text = "压测异常 · 0 条活跃流（见错误）";
      setDot(S.active > 0 ? "is-run" : "is-bad", text);
    } else if (S.ready) {
      setDot("is-ok", "已就绪（idle）");
    } else {
      setDot("is-bad", "P3 压测不可用");
    }
    updateButtons();
  }

  function strategyLabel(name) {
    return name === "mst" ? "MST" : name === "custom" ? "Custom" : "SPF";
  }

  function syncStrategy(name, force) {
    if (!name) return;
    S.strategy = name;
    var badge = $("#p3Strategy");
    if (badge) badge.textContent = strategyLabel(name);
    var sel = $("#p3StrategySelect");
    if (sel && (force || !S.strategyDirty)) sel.value = name;
    var btn = $("#p3StrategyApply");
    if (btn && sel) btn.disabled = !sel.value || sel.value === S.strategy;
  }

  function refreshStrategy() {
    return api("/api/algo/status").then(function (data) {
      syncStrategy(data.strategy, true);
      var msg = $("#p3StrategyMsg");
      if (msg) msg.textContent = "当前策略：" + strategyLabel(data.strategy) +
        " · 只影响之后的新流；已建立的流不会重排。";
      return data;
    }).catch(function (err) {
      var msg = $("#p3StrategyMsg");
      if (msg) msg.textContent = "策略读取失败：" + err.message;
      var btn = $("#p3StrategyApply");
      if (btn) btn.disabled = true;
      return null;
    });
  }

  function applyStrategy() {
    var sel = $("#p3StrategySelect");
    if (!sel) return Promise.resolve(false);
    var target = sel.value;
    var btn = $("#p3StrategyApply");
    if (btn) btn.disabled = true;
    var msg = $("#p3StrategyMsg");
    if (msg) msg.textContent = "正在切换为 " + strategyLabel(target) + "…";
    return api("/api/algo/switch", {
      method: "POST", body: { strategy: target }
    }).then(function (data) {
      S.strategyDirty = false;
      syncStrategy(data.strategy || target, true);
      if (msg) msg.textContent = "已切换为 " + strategyLabel(S.strategy) +
        " · 只影响之后的新流。";
      term("ALGO", "ok", "路由策略已切换为 " + strategyLabel(S.strategy));
      return true;
    }).catch(function (err) {
      S.strategyDirty = false;
      if (sel) sel.value = S.strategy;
      if (msg) msg.textContent = "切换失败：" + err.message +
        "（当前仍为 " + strategyLabel(S.strategy) + "）";
      term("ALGO", "ret", "路由策略切换失败：" + err.message);
      var b = $("#p3StrategyApply");
      if (b) b.disabled = S.strategy === sel.value;
      return false;
    });
  }

  function refreshValidation() {
    return api("/api/p3/validate").then(function (data) {
      S.validatedOnce = true;
      S.ready = !!data.p3_ready;
      S.reason = data.reason || "";
      var reason = $("#p3ReadyReason");
      if (reason) {
        reason.textContent = S.ready
          ? ("P3 校验通过：" + (data.reason || "满足压测要求"))
          : ("P3 校验未通过：" + (S.reason || "未知原因"));
      }
      if (!S.running) {
        setDot(S.ready ? "is-ok" : "is-bad",
          S.ready ? "已就绪（idle）" : "P3 压测不可用");
      }
      logValidation(S.ready, S.reason);
      updateButtons();
      return data;
    }).catch(function (err) {
      S.ready = false;
      S.reason = err.message;
      var reason = $("#p3ReadyReason");
      if (reason) reason.textContent = "P3 校验失败：" + err.message;
      setDot("is-bad", "P3 压测不可用");
      logValidation(false, err.message);
      updateButtons();
      return null;
    });
  }

  function refreshStatus() {
    if (S.polling) return Promise.resolve();
    S.polling = true;
    return api("/api/traffic/status").then(function (data) {
      renderStatus(data);
      return data;
    }).catch(function (err) {
      setError(err.message);
      if (!S.running) setDot("is-bad", "流量引擎不可达");
      return null;
    }).finally(function () { S.polling = false; });
  }

  function refreshCapture(force) {
    var now = Date.now();
    if (S.capturePolling || (!force && now - S.captureAt < 4000)) {
      return Promise.resolve();
    }
    S.capturePolling = true;
    S.captureAt = now;
    var el = $("#p3Capture");
    return api("/api/captures/status").then(function (data) {
      if (!el) return;
      if (data && data.active) {
        el.textContent = "采集中 " + data.active.id +
          " · " + data.active.label +
          " · " + (data.active.samples || 0) + " 样本";
      } else if (data && data.last) {
        el.textContent = "最近 " + data.last.id +
          " · " + (data.last.label || "—") +
          " · " + ((data.last.summary && data.last.summary.samples) || 0) +
          " 样本";
      } else {
        el.textContent = "未开始";
      }
    }).catch(function (err) {
      if (el) el.textContent = "采集接口不可用（需重启 Flask）";
      if (!S.captureMissingLogged) {
        S.captureMissingLogged = true;
        term("TRAFFIC", "ret", "采集接口不可用：" + err.message +
          "（修改后端后需重启 Flask）");
      }
    }).finally(function () { S.capturePolling = false; });
  }

  function refreshHealth() {
    return api("/api/health").then(function (data) {
      var p3 = data.p3 || {};
      var tr = (data.agent && data.agent.p3_traffic) || {};
      if (p3.strategy) syncStrategy(p3.strategy, false);
      if (typeof tr.p3_ready === "boolean") {
        S.ready = tr.p3_ready;
        S.reason = tr.reason || S.reason;
        var reason = $("#p3ReadyReason");
        if (reason) {
          reason.textContent = S.ready
            ? ("P3 校验通过：" + (tr.reason || "满足压测要求"))
            : ("P3 校验未通过：" + (tr.reason || "未知原因"));
        }
        if (!S.running) {
          setDot(S.ready ? "is-ok" : "is-bad",
            S.ready ? "已就绪（idle）" : "P3 压测不可用");
        }
        logValidation(S.ready, S.reason);
        updateButtons();
      }
    }).catch(function () { /* health 失败不覆盖校验结果 */ });
  }

  function currentPair() {
    var d = window.__demo;
    var P = d && d.state && d.state.ping;
    var src = P && P.src ? P.src : "h1";
    var dst = P && P.dst ? P.dst : "h4";
    if (!src || !dst || src === dst) {
      src = "h1";
      dst = "h4";
    }
    return { src: src, dst: dst };
  }

  function syncPairLabel() {
    var pair = currentPair();
    var el = $("#p3Pair");
    if (el) el.textContent = pair.src + " → " + pair.dst;
    return pair;
  }

  function buildTrace(rate, flows, pair) {
    var p = pair || currentPair();
    var stamp = Date.now();
    var items = [];
    for (var i = 0; i < flows; i++) {
      items.push({
        id: "ui" + stamp + "-" + i,
        t: 0,
        src: p.src,
        dst: p.dst,
        rate_mbps: rate,
        // P3 hard_timeout=ceil(duration+5)，OpenFlow uint16 上限 65535
        duration_s: Math.min(TRACE_DURATION_S, SAFE_MAX_DURATION_S)
      });
    }
    return {
      profile: "small",
      max_concurrent_flows: flows,
      trace: { flows: items }
    };
  }

  function startTraffic() {
    if (!S.ready || S.busy) return Promise.resolve(false);
    var p = readParams();
    var pair = currentPair();
    S.busy = true;
    setNotice("");
    setError("");
    S.seenErrors = {};
    S.lastTotals = null;
    S.lastActive = null;
    S.lastRunning = null;
    S.lastSummaryAt = 0;
    S.lastActiveLogAt = 0;
    S.traceDoneLogged = false;
    updateButtons();
    var meta = readCaptureMeta();
    var body = buildTrace(p.rate, p.flows, pair);
    body.sdnviz = meta;
    term("TRAFFIC", "", "启动压测：" + pair.src + " → " + pair.dst +
      " · " + p.rate + " Mbps × " + p.flows + " 条 · trace " +
      TRACE_DURATION_S + "s · 采集标签 " + meta.load_label);
    return api("/api/traffic/start", {
      method: "POST", body: body
    }).then(function (data) {
      S.applied = { rate: p.rate, flows: p.flows,
                    src: pair.src, dst: pair.dst };
      S.running = true;
      S.startedEver = true;
      S.stoppedAt = null;
      S.chartResetAt = Date.now() / 1000 - 2;
      setChartIdle("启动中 · 等待 P3 采样…");
      setNotice("");
      term("TRAFFIC", "ok", "压测已启动：" + pair.src + " → " + pair.dst +
        " · " + p.rate + " Mbps × " + p.flows + " 条" +
        (data && data.trace_flows != null
          ? "（trace " + data.trace_flows + " 条）" : ""));
      if (data && data.capture) {
        term("TRAFFIC", "ok", "采集已开始：" + data.capture.id +
          " · 标签 " + data.capture.label);
      } else if (data && data.capture_error) {
        term("TRAFFIC", "ret", "采集未启动：" + data.capture_error);
      }
      kickLive();
      refreshCapture(true);
      return Promise.all([refreshStatus(), refreshValidation(),
                          refreshChart()]);
    }).catch(function (err) {
      setError(err.message);
      var detail = failedChecks(err);
      term("TRAFFIC", "ret", "启动压测失败：" + err.message +
        (detail ? "（" + detail + "）" : ""));
      setChartIdle("启动失败 · " + err.message);
      return false;
    }).finally(function () {
      S.busy = false;
      updateButtons();
    });
  }

  function waitStopped(deadlineMs) {
    var end = Date.now() + (deadlineMs || 12000);
    function tick() {
      return api("/api/traffic/status").then(function (data) {
        renderStatus(data);
        if (!data.running && Number(data.active_flows || 0) === 0) return true;
        if (Date.now() >= end) return false;
        return new Promise(function (resolve) {
          setTimeout(function () { resolve(tick()); }, 400);
        });
      }).catch(function () {
        return Date.now() >= end ? false : new Promise(function (resolve) {
          setTimeout(function () { resolve(tick()); }, 600);
        });
      });
    }
    return tick();
  }

  function stopTraffic(silent) {
    if (S.busy) return Promise.resolve(false);
    S.busy = true;
    S.stopping = true;
    updateButtons();
    if (!silent) term("TRAFFIC", "", "停止压测（当前活跃 " + S.active + " 条）");
    return api("/api/traffic/stop", { method: "POST", body: {} })
      .catch(function (err) {
        // P3 代理可能先返回 503 而引擎仍在清理，继续轮询
        if (!silent) term("TRAFFIC", "ret", "停止请求返回：" + err.message);
        return null;
      })
      .then(function (stopped) { return waitStopped(12000)
        .then(function (ok) { return { ok: ok, stopped: stopped }; }); })
      .then(function (result) {
        var ok = result.ok;
        S.running = !ok;
        if (!ok) {
          setError("停止超时：引擎仍有活跃流，请稍后重试");
          term("TRAFFIC", "ret", "停止压测超时：仍有 " + S.active + " 条活跃流");
        } else {
          S.running = false;
          S.active = 0;
          S.startedAt = null;
          S.stoppedAt = Date.now();
          setNotice("");
          kickLive();
          if (!silent) {
            var info = result.stopped || {};
            term("TRAFFIC", "ok", "压测已停止" +
              (info.stopped_flows != null
                ? "（清理 " + info.stopped_flows + " 条流 / " +
                  (info.killed == null ? "?" : info.killed) + " 个进程）" : ""));
            if (info.capture) {
              term("TRAFFIC", "ok", "采集已保存：" + info.capture.id +
                " · " + (info.capture.summary && info.capture.summary.samples ||
                         "0") + " 个样本");
            } else if (info.capture_error) {
              term("TRAFFIC", "ret", "采集保存失败：" + info.capture_error);
            }
          }
        }
        return refreshStatus().then(function () {
          refreshChart();
          refreshCapture(true);
          return ok;
        });
      })
      .finally(function () {
        S.busy = false;
        S.stopping = false;
        updateButtons();
      });
  }

  function restartTraffic() {
    if (!S.ready || S.busy) return;
    var p = readParams();
    var old = S.applied;
    term("TRAFFIC", "", "重启压测：" +
      (old ? (old.rate + "→" + p.rate + " Mbps，" +
              old.flows + "→" + p.flows + " 条") :
             (p.rate + " Mbps × " + p.flows + " 条")));
    stopTraffic(true).then(function (ok) {
      if (!ok) return;
      term("TRAFFIC", "", "旧压测已停止，按新参数启动");
      startTraffic();
    });
  }

  function syncPair(numId, rangeId) {
    var num = $("#" + numId);
    var range = $("#" + rangeId);
    if (!num || !range) return;
    function fromNum() {
      var v = Number(num.value);
      if (!isFinite(v)) return;
      range.value = v;
      updateButtons();
    }
    function fromRange() {
      num.value = range.value;
      updateButtons();
    }
    num.addEventListener("input", fromNum);
    range.addEventListener("input", fromRange);
    num.addEventListener("change", fromNum);
    range.addEventListener("change", fromRange);
  }

  function ensureChart() {
    if (S.chart) return S.chart;
    if (!window.echarts || !$("#p3Chart")) return null;
    S.chart = window.echarts.init($("#p3Chart"), null, { renderer: "canvas" });
    S.chart.setOption({
      animationDuration: 220,
      grid: { left: 34, right: 10, top: 26, bottom: 22 },
      legend: { top: 0, textStyle: { fontSize: 10 } },
      tooltip: { trigger: "axis", valueFormatter: fmtUtil },
      xAxis: { type: "category", data: [], axisLabel: { fontSize: 9 } },
      yAxis: {
        type: "value", name: "%", nameTextStyle: { fontSize: 9 },
        axisLabel: { fontSize: 9 }, splitLine: { opacity: 0.18 }
      },
      graphic: [{
        id: "p3empty", type: "text", left: "center", top: "middle",
        silent: true, invisible: true,
        style: { fill: "#8a9099", fontSize: 11, text: "" }
      }],
      series: [
        { id: "max", name: "最大利用率", type: "line", smooth: true,
          showSymbol: false, data: [], lineStyle: { width: 2 },
          itemStyle: { color: "#CC8898" } },
        { id: "avg", name: "平均利用率", type: "line", smooth: true,
          showSymbol: false, data: [], lineStyle: { width: 1.6 },
          itemStyle: { color: "#5D9FBD" } }
      ]
    });
    window.addEventListener("resize", function () {
      if (S.chart) S.chart.resize();
    });
    return S.chart;
  }

  function setChartIdle(text) {
    var chart = ensureChart();
    if (!chart) return;
    S.chartPhase = /启动中|运行中/.test(text) ? "starting" : "idle";
    chart.setOption({
      xAxis: { data: [] },
      series: [{ id: "max", data: [] }, { id: "avg", data: [] }],
      graphic: [{ id: "p3empty", invisible: false, style: { text: text } }]
    });
    var note = $("#p3ChartNote");
    if (note) note.textContent = text;
  }

  function setChartLive(labels, maxv, avgv) {
    var chart = ensureChart();
    if (!chart) return;
    S.chartPhase = "live";
    chart.setOption({
      xAxis: { data: labels },
      series: [{ id: "max", data: maxv }, { id: "avg", data: avgv }],
      graphic: [{ id: "p3empty", invisible: true }]
    });
  }

  function sampleTs(sample) {
    var raw = sample && (sample.ts != null ? sample.ts : sample.t);
    var ts = Number(raw);
    if (!isFinite(ts)) return null;
    return ts > 1e12 ? ts / 1000 : ts;   // 统一成秒
  }

  function refreshChart() {
    if (!paneActive() || livePaused()) return Promise.resolve();
    var chart = ensureChart();
    if (!chart) {
      var missing = $("#p3ChartNote");
      if (missing && !window.echarts) {
        missing.textContent = "ECharts 未加载：检查 static/vendor/echarts.min.js";
      }
      return Promise.resolve();
    }
    var stoppedRecently = S.stoppedAt &&
      (Date.now() - S.stoppedAt < 10000);
    if (!S.running && !stoppedRecently) {
      setChartIdle(S.startedEver ? "空闲 · 无流量" : "等待压测启动");
      return Promise.resolve();
    }
    if (S.chartPolling) return Promise.resolve();
    S.chartPolling = true;
    return api("/api/metrics/history?limit=60").then(function (data) {
      var samples = (data.samples || []).slice();
      var labels = [];
      var maxv = [];
      var avgv = [];
      var resetAt = S.chartResetAt;
      if (resetAt != null) {
        samples = samples.filter(function (s) {
          var ts = sampleTs(s);
          return ts == null || ts >= resetAt;
        });
      }
      // 丢掉启动前的空闲点：从第一个有活跃流/非零利用率的采样开始，
      // 保留一个前驱点作参照。
      var first = -1;
      for (var i = 0; i < samples.length; i++) {
        var s = samples[i];
        if (Number(s.active_flows || 0) > 0 ||
            Number(s.max_util || 0) > 0.05) {
          first = i;
          break;
        }
      }
      if (first > 0) samples = samples.slice(first - 1);
      samples.forEach(function (s) {
        var ts = sampleTs(s);
        labels.push(ts == null ? "" : fmtClock(ts));
        maxv.push(s.max_util == null ? null : Number(s.max_util));
        avgv.push(s.avg_util == null ? null : Number(s.avg_util));
      });
      var note = $("#p3ChartNote");
      var hasTraffic = maxv.some(function (v) {
        return v != null && Math.abs(v) > 0.01;
      });
      if (!samples.length || (!hasTraffic && S.running)) {
        var hasErrors = S.lastError && S.active === 0;
        setChartIdle(hasErrors
          ? "运行中 · 暂无活跃流（见最近错误）"
          : "运行中 · 等待 P3 采样…");
      } else if (!hasTraffic && !S.running) {
        setChartIdle("空闲 · 无流量");
      } else {
        setChartLive(labels, maxv, avgv);
        if (note) {
          note.textContent = "最近 " + samples.length + " 个采样 · 策略 " +
            (data.strategy || "—") + " · 活跃流 " +
            (data.active_flows == null ? "—" : data.active_flows);
        }
      }
      S.chartError = "";
      S.lastChartError = "";
    }).catch(function (err) {
      S.chartError = err.message;
      var note = $("#p3ChartNote");
      if (note) note.textContent = "指标读取失败：" + err.message;
      if (S.lastChartError !== err.message) {
        S.lastChartError = err.message;
        term("P3", "ret", "指标读取失败：" + err.message);
      }
      return null;
    }).finally(function () {
      S.chartPolling = false;
    });
  }

  function bind() {
    if (!$("#paneTraffic")) return;
    syncPair("p3RateNum", "p3Rate");
    syncPair("p3FlowsNum", "p3Flows");
    var stratSel = $("#p3StrategySelect");
    var stratBtn = $("#p3StrategyApply");
    if (stratSel) stratSel.addEventListener("change", function () {
      S.strategyDirty = true;
      if (stratBtn) stratBtn.disabled = !stratSel.value || stratSel.value === S.strategy;
    });
    if (stratBtn) stratBtn.addEventListener("click", applyStrategy);
    var start = $("#p3Start");
    var stop = $("#p3Stop");
    var restart = $("#p3Restart");
    if (start) start.addEventListener("click", startTraffic);
    if (stop) stop.addEventListener("click", function () { stopTraffic(false); });
    if (restart) restart.addEventListener("click", restartTraffic);

    var tab = $("#tabTraffic");
    if (tab) {
      tab.addEventListener("click", function () {
        syncPairLabel();
        refreshStatus();
        refreshHealth();
        refreshValidation();
        refreshStrategy();
        refreshCapture(false);
        setTimeout(refreshChart, 50);
        setTimeout(function () { if (S.chart) S.chart.resize(); }, 120);
      });
    }
    syncPairLabel();
    document.addEventListener("visibilitychange", function () {
      if (!livePaused() && paneActive()) {
        refreshChart();
        refreshStatus();
      }
    });
    document.addEventListener("appviewchange", function (ev) {
      if (ev.detail && ev.detail.view === "live" && paneActive()) {
        refreshStatus();
        refreshHealth();
        refreshValidation();
        refreshChart();
      }
    });

    refreshHealth();
    refreshStatus();
    refreshStrategy();
    setInterval(function () {
      if (livePaused()) return;
      refreshStatus();
    }, 1500);
    setInterval(function () {
      if (livePaused()) return;
      refreshHealth();
    }, 5000);
    setInterval(function () {
      if (!paneActive() || livePaused()) return;
      if (!S.validatedOnce) refreshValidation();
      var recentStop = S.stoppedAt &&
        (Date.now() - S.stoppedAt < 10000);
      if (S.running || recentStop) {
        refreshChart();
      } else if (S.chartPhase !== "idle") {
        setChartIdle(S.startedEver ? "空闲 · 无流量" : "等待压测启动");
      }
    }, 2000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }

  window.__p3ui = {
    get state() { return S; },
    start: startTraffic,
    stop: stopTraffic,
    restart: restartTraffic,
    refreshValidation: refreshValidation,
    refreshChart: refreshChart,
    buildTrace: buildTrace
  };
})();
