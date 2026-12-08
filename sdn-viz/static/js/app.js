/* 迁移自 ui-demo.html 的内联脚本；M1 起在此替换数据层。 */
(function () {
  "use strict";

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var html = document.documentElement;
  var REDUCE_MOTION = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  var COARSE = !!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches);

  var THEME_KEY = "sdnviz.demo.theme";
  var DARK_KEY = "sdnviz.demo.dark";

  var LIVE_POS_KEY = "sdnviz.live.positions";
  var TERM_MAX_LINES = 400;

  /* ------------------------------------------------------------------ *
   * 主题
   * ------------------------------------------------------------------ */
  var theme = localStorage.getItem(THEME_KEY) === "b" ? "b" : "a";
  var darkPref = localStorage.getItem(DARK_KEY);
  var isDark = false;

  var ICON_MOON = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M13.4 9.6A5.6 5.6 0 0 1 6.4 2.6a5.6 5.6 0 1 0 7 7Z"/></svg>';
  var ICON_SUN = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><circle cx="8" cy="8" r="3.1"/><path d="M8 1v1.8M8 13.2V15M1 8h1.8M13.2 8H15M2.9 2.9l1.3 1.3M11.8 11.8l1.3 1.3M13.1 2.9l-1.3 1.3M4.2 11.8l-1.3 1.3"/></svg>';

  function systemDark() {
    return !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  }

  function applyTheme() {
    html.dataset.theme = theme;
    if (darkPref === null) html.removeAttribute("data-dark");
    else html.dataset.dark = darkPref;
    isDark = darkPref === null ? systemDark() : darkPref === "true";

    $("#themeLabel").textContent = theme.toUpperCase();
    var darkBtn = $("#darkToggle");
    darkBtn.setAttribute("aria-pressed", String(isDark));
    darkBtn.title = isDark ? "切换到浅色模式" : "切换到深色模式";
    $("#darkIcon").innerHTML = isDark ? ICON_SUN : ICON_MOON;

    resetIcons();
    if (network) recompute(true);
  }

  $("#themeToggle").addEventListener("click", function () {
    theme = theme === "a" ? "b" : "a";
    localStorage.setItem(THEME_KEY, theme);
    applyTheme();
  });

  $("#darkToggle").addEventListener("click", function () {
    darkPref = isDark ? "false" : "true";
    localStorage.setItem(DARK_KEY, darkPref);
    applyTheme();
  });

  if (window.matchMedia) {
    var mq = window.matchMedia("(prefers-color-scheme: dark)");
    var onScheme = function () { if (darkPref === null) applyTheme(); };
    if (mq.addEventListener) mq.addEventListener("change", onScheme);
    else if (mq.addListener) mq.addListener(onScheme);
  }

  function cssVar(name) {
    return getComputedStyle(html).getPropertyValue(name).trim();
  }

  function palette() {
    return {
      primary: cssVar("--primary"),
      secondary: cssVar("--secondary"),
      accent: cssVar("--accent"),
      fwd: cssVar("--path-fwd"),
      ret: cssVar("--path-ret"),
      amber: cssVar("--path-amber"),
      utilLow: cssVar("--util-low"),
      utilMid: cssVar("--util-mid"),
      utilHigh: cssVar("--util-high"),
      utilOver: cssVar("--util-over"),
      nodeBg: isDark ? "#1a1c24" : "#ffffff",
      nodeBorder: cssVar("--primary"),
      /* 深色主题下默认的 #3a3d44 标签几乎看不见，改用接近正文的浅色 */
      nodeLabel: isDark ? "#e4e7f0" : "#3a3d44",
      dimLabel: isDark ? "rgba(228,231,240,.62)" : "rgba(58,61,68,.58)",
      mutedBorder: isDark ? "rgba(255,255,255,.22)" : "rgba(80,86,98,.16)",
      dimNodeBg: isDark ? "rgba(255,255,255,.55)" : "rgba(255,255,255,.52)",
      /* 深色底上的空闲边原来只有 .17，整张网偏暗；提高到 .34 仍不抢流量高亮 */
      edge: isDark ? "rgba(210,218,240,.34)" : "rgba(76,83,95,.20)",
      edgeHi: isDark ? "rgba(228,233,248,.64)" : "rgba(76,83,95,.42)",
      /* 非聚焦边只做轻微虚化：保留可读性，不要把背景网压成一片空白 */
      edgeDim: isDark ? "rgba(210,218,240,.22)" : "rgba(76,83,95,.13)",
      labelEdge: isDark ? "#c9ccd6" : "#5a606b",
      labelHalo: isDark ? "rgba(20,21,26,.88)" : "rgba(244,245,246,.92)",
      glow: cssVar("--glow")
    };
  }

  /* ------------------------------------------------------------------ *
   * 节点图标：内联 SVG data URI（发光烘焙进 SVG，不用逐帧 shadowBlur）
   * 状态：normal（普通）/ selected（选中、悬停、拖动、路径）/ alarm（链路 >80%）
   * ------------------------------------------------------------------ */
  var iconCache = {};
  var ALARM_UTIL = 0.8;
  var ALARM_INK = "#c0475a";

  function parseRgb(color) {
    var s = String(color || "").trim();
    var m = /^#([0-9a-f]{3})$/i.exec(s);
    if (m) {
      return [
        parseInt(m[1].charAt(0) + m[1].charAt(0), 16),
        parseInt(m[1].charAt(1) + m[1].charAt(1), 16),
        parseInt(m[1].charAt(2) + m[1].charAt(2), 16)
      ];
    }
    m = /^#([0-9a-f]{6})$/i.exec(s);
    if (m) {
      return [
        parseInt(m[1].slice(0, 2), 16),
        parseInt(m[1].slice(2, 4), 16),
        parseInt(m[1].slice(4, 6), 16)
      ];
    }
    m = /^rgba?\(([^)]+)\)$/i.exec(s);
    if (m) {
      var parts = m[1].split(",");
      return [Number(parts[0]) || 0, Number(parts[1]) || 0, Number(parts[2]) || 0];
    }
    return [120, 122, 132];
  }

  function relLuminance(c) {
    var v = c.map(function (x) {
      var s = Math.max(0, Math.min(255, x)) / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
  }

  function contrastRatio(a, b) {
    var la = relLuminance(a);
    var lb = relLuminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }

  /* 主题 token 本身就是浅色系（#B6A9C8 / #9DBFC3），直接画图标发虚。
     浅色主题先把颜色加深一档，再按 WCAG 非文本 3:1 兜底；
     深色主题保持原色（对深底对比度已足够），不足时向白色补光。 */
  function iconTone(color) {
    var bg = parseRgb(cssVar("--bg-base") ||
      (isDark ? "#14151A" : "#F4F5F6"));
    var anchor = isDark ? [246, 247, 250] : [30, 26, 38];
    var tone = parseRgb(color);
    if (!isDark) tone = mixColor(tone, anchor, 0.24);
    var guard = 0;
    while (contrastRatio(tone, bg) < 3.0 && guard < 24) {
      tone = mixColor(tone, anchor, 0.08);
      guard++;
    }
    return rgbStr(tone);
  }

  function iconDataUri(group, state) {
    var P = palette();
    if (state !== "selected" && state !== "alarm" && state !== "path" &&
        state !== "over") state = "normal";
    var key = group + "|" + state + "|" + P.primary + "|" +
      P.secondary + "|" + P.fwd + "|" + P.amber + "|" + P.utilOver + "|" +
      (isDark ? "d" : "l");
    if (iconCache[key]) return iconCache[key];

    var isSwitch = group === "switch";
    var main;
    if (state === "alarm") main = iconTone(ALARM_INK);
    else if (state === "over") main = iconTone(P.utilOver || "#987EBC");
    else if (state === "path") main = iconTone(P.amber);
    else if (state === "selected") main = iconTone(P.fwd);
    else main = iconTone(isSwitch ? P.primary : P.secondary);

    var fill = isDark ? "rgba(26,28,36,0.94)" : "rgba(255,255,255,0.95)";
    var inner = isDark ? "rgba(255,255,255,0.10)" : "rgba(80,86,98,0.06)";
    var glow = (state === "alarm" || state === "over") ? 4.6 :
      (state === "selected" || state === "path") ? 3.6 : 1.8;
    var opacity = (state === "alarm" || state === "over") ? 0.9 :
      (state === "selected" || state === "path") ? 0.78 : 0.4;
    var sw = state === "normal" ? 1.8 : 2.4;

    var shape;
    if (isSwitch) {
      /* 六边形芯片：外框 + 内 die + 八根引脚 + 中心触点 */
      shape =
        '<path d="M32 7 54 19.5v25L32 57 10 44.5v-25Z" ' +
        'fill="' + fill + '" stroke="' + main + '" stroke-width="' + sw +
        '" stroke-linejoin="round"/>' +
        '<rect x="21" y="21" width="22" height="22" rx="5" ' +
        'fill="' + inner + '" stroke="' + main + '" stroke-width="1.3"/>' +
        '<path d="M21 27h-6M21 37h-6M43 27h6M43 37h6M27 21v-5M37 21v-5' +
        'M27 43v5M37 43v5" stroke="' + main + '" stroke-width="1.3" ' +
        'opacity="0.72" stroke-linecap="round"/>' +
        '<circle cx="32" cy="32" r="3.4" fill="' + main + '"/>';
    } else {
      /* 极简笔记本：屏幕 + `>_` + 梯形键盘底座 */
      shape =
        '<rect x="13" y="12" width="38" height="30" rx="4.5" ' +
        'fill="' + fill + '" stroke="' + main + '" stroke-width="' + sw + '"/>' +
        '<path d="M22 23l5 4.5-5 4.5" stroke="' + main + '" stroke-width="2.2" ' +
        'fill="none" stroke-linecap="round" stroke-linejoin="round"/>' +
        '<path d="M31 32h8" stroke="' + main + '" stroke-width="2.2" ' +
        'stroke-linecap="round" opacity="0.85"/>' +
        '<path d="M10 42h44l-3 6H13Z" fill="' + fill + '" stroke="' + main +
        '" stroke-width="' + sw + '" stroke-linejoin="round"/>' +
        '<path d="M26 45.5h12" stroke="' + main + '" stroke-width="1.4" ' +
        'opacity="0.5" stroke-linecap="round"/>';
    }

    if (state === "alarm" || state === "over") {
      shape +=
        '<circle cx="51" cy="13" r="8.5" fill="' + main + '" ' +
        'stroke="' + (isDark ? "#14151A" : "#ffffff") + '" stroke-width="2"/>' +
        '<path d="M51 9v5.2M51 17.3v.2" stroke="#ffffff" stroke-width="2" ' +
        'stroke-linecap="round"/>';
    }

    var ring = "";
    if (state === "selected" || state === "path" || state === "over") {
      ring = isSwitch
        ? '<path d="M32 3 58 17.5v29L32 61 6 46.5v-29Z" fill="none" ' +
          'stroke="' + main + '" stroke-width="1" opacity="0.35"/>'
        : '<rect x="3" y="2" width="58" height="58" rx="14" fill="none" ' +
          'stroke="' + main + '" stroke-width="1" opacity="0.3"/>';
    }

    /* T8 景深：先一层黑色落影（dy 3.6 / std 4.6），再叠彩色发光。
       两层都烘焙在 SVG 里，vis 每帧只是 drawImage，没有逐帧滤镜。 */
    var depthOpacity = isDark ? "0.50" : "0.36";
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" ' +
      'viewBox="0 0 64 64">' +
      '<defs><filter id="g" x="-80%" y="-80%" width="260%" height="260%">' +
      '<feDropShadow dx="0" dy="3.6" stdDeviation="4.6" ' +
      'flood-color="#000000" flood-opacity="' + depthOpacity + '"/>' +
      '<feDropShadow dx="0" dy="0" stdDeviation="' + glow +
      '" flood-color="' + main + '" flood-opacity="' + opacity + '"/></filter></defs>' +
      '<g filter="url(#g)">' + shape + '</g>' + ring +
      '</svg>';

    var uri = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    iconCache[key] = uri;
    return uri;
  }

  function resetIcons() {
    iconCache = {};
    /* ping 光点精灵也从主题色生成，主题/深浅切换后必须重建 */
    invalidatePingFxSprite();
  }

  function nodeIconSize(group) { return group === "host" ? 19 : 26; }

  /* T8 缩放分桶：放大时前景主机比背景交换机长得更快，缩小则相反，
     形成轻微的透视差。只在桶变化时重算一次（见 network.on("zoom")）。 */
  var ZOOM_SIZE = {
    host: [0.88, 1, 1.12],
    switch: [0.95, 1, 1.05]
  };

  function zoomSizeFactor(group) {
    var arr = ZOOM_SIZE[group] || ZOOM_SIZE.switch;
    return arr[S.zoomBucket] || 1;
  }

  function zoomBucketFor(scale) {
    if (!(scale > 0)) return 1;
    if (scale < 0.75) return 0;
    if (scale > 1.4) return 2;
    return 1;
  }

  /* ------------------------------------------------------------------ *
   * 浮动卡片：拖动 / 位置记忆
   * 位置以 stage 左上角为原点存 localStorage；移动端（≤720px）交给
   * 现有的底部抽屉/全宽布局，不应用记忆位置。
   * ------------------------------------------------------------------ */
  var PANEL_KEY = "sdnviz.demo.panels";
  var PANEL_GAP = 8;
  var panelPos = {};
  try { panelPos = JSON.parse(localStorage.getItem(PANEL_KEY) || "{}") || {}; } catch (e) { panelPos = {}; }
  var mqMobile = window.matchMedia ? window.matchMedia("(max-width: 720px)") : { matches: false };
  /* 编辑器浮窗自己的断点（editor.css 用 860px），不要复用 inspector/edge 的 720px。 */
  var mqEditorMobile = window.matchMedia ? window.matchMedia("(max-width: 860px)") : { matches: false };

  function panelMobile(key) {
    return key === "editor" ? mqEditorMobile.matches : mqMobile.matches;
  }

  function panelById(key) {
    if (key === "inspector") return $("#nodeInspector");
    if (key === "edge") return $("#edgePopover");
    if (key === "editor") return $("#editorPanel");
    return null;
  }

  function savePanels() {
    try { localStorage.setItem(PANEL_KEY, JSON.stringify(panelPos)); } catch (e) {}
  }

  function clampPanel(el, left, top) {
    var stage = $("#stage");
    if (!stage || !el) return { left: left, top: top };
    var maxL = Math.max(PANEL_GAP, stage.clientWidth - (el.offsetWidth || 0) - PANEL_GAP);
    var maxT = Math.max(PANEL_GAP, stage.clientHeight - (el.offsetHeight || 0) - PANEL_GAP);
    return {
      left: Math.max(PANEL_GAP, Math.min(left, maxL)),
      top: Math.max(PANEL_GAP, Math.min(top, maxT))
    };
  }

  function placePanel(el, left, top) {
    var p = clampPanel(el, left, top);
    el.style.right = "auto";
    el.style.bottom = "auto";
    el.style.left = p.left + "px";
    el.style.top = p.top + "px";
    return p;
  }

  function clearPanelInline(el) {
    el.style.left = "";
    el.style.top = "";
    el.style.right = "";
    el.style.bottom = "";
    el.style.transform = "";
  }

  function resetPanel(key) {
    var el = panelById(key);
    if (!el) return;
    delete panelPos[key];
    savePanels();
    clearPanelInline(el);
    if (key === "edge" && el.classList.contains("is-open")) positionPopover(el, null);
  }

  function resetPanels() {
    ["inspector", "edge", "editor"].forEach(resetPanel);
  }

  function applyPanelPosition(key) {
    var el = panelById(key);
    if (!el) return;
    if (panelMobile(key)) {
      clearPanelInline(el);
      if (key === "edge" && el.classList.contains("is-open")) positionPopover(el, null);
      return;
    }
    // 编辑器浮窗首次打开前是 display:none，量出来的宽高都是 0，
    // 这时套用记忆坐标会算出错误边界，也白占内联样式；等打开后再定位。
    if (el.hasAttribute("hidden")) return;
    var pos = panelPos[key];
    if (pos && isFinite(pos.left) && isFinite(pos.top)) placePanel(el, pos.left, pos.top);
  }

  function applyStoredPanels() {
    ["inspector", "edge", "editor"].forEach(applyPanelPosition);
  }

  function ensurePanelInView(key) {
    var el = panelById(key);
    if (!el || panelMobile(key) || el.classList.contains("is-dragging")) return;
    if (el.style.left === "" || el.style.top === "") return;
    var p = clampPanel(el, parseFloat(el.style.left) || 0, parseFloat(el.style.top) || 0);
    el.style.left = p.left + "px";
    el.style.top = p.top + "px";
    if (panelPos[key]) {
      panelPos[key] = { left: p.left, top: p.top };
      savePanels();
    }
  }

  function initPanelDrag(el, key, handle) {
    if (!el || !handle) return;
    handle.style.cursor = "grab";
    handle.title = "拖动标题栏移动 · 双击复位";
    var drag = null;

    handle.addEventListener("pointerdown", function (e) {
      if (panelMobile(key) || e.button !== 0) return;
      if (e.target.closest && e.target.closest("button, select, input, textarea, a, option")) return;
      var stage = $("#stage");
      var r = el.getBoundingClientRect();
      var sr = stage.getBoundingClientRect();
      drag = {
        id: e.pointerId,
        x: e.clientX,
        y: e.clientY,
        left: r.left - sr.left,
        top: r.top - sr.top,
        w: el.offsetWidth,
        h: el.offsetHeight,
        sw: stage.clientWidth,
        sh: stage.clientHeight,
        moved: false,
        prev: {
          left: el.style.left,
          top: el.style.top,
          right: el.style.right,
          bottom: el.style.bottom
        }
      };
      el.style.right = "auto";
      el.style.bottom = "auto";
      el.style.left = drag.left + "px";
      el.style.top = drag.top + "px";
      el.style.transform = "";
      el.classList.add("is-dragging");
      handle.classList.add("is-grabbing");
      try { handle.setPointerCapture(e.pointerId); } catch (err) {}
      e.preventDefault();
    });

    handle.addEventListener("pointermove", function (e) {
      if (!drag || e.pointerId !== drag.id) return;
      // 只有真正移动了才改位置；单纯点击标题栏不应把默认锚点固化成内联坐标。
      if (!drag.moved) {
        if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) <= 3) return;
        drag.moved = true;
      }
      var left = drag.left + (e.clientX - drag.x);
      var top = drag.top + (e.clientY - drag.y);
      var maxL = Math.max(PANEL_GAP, drag.sw - drag.w - PANEL_GAP);
      var maxT = Math.max(PANEL_GAP, drag.sh - drag.h - PANEL_GAP);
      el.style.left = Math.max(PANEL_GAP, Math.min(left, maxL)) + "px";
      el.style.top = Math.max(PANEL_GAP, Math.min(top, maxT)) + "px";
    });

    function finish(e) {
      if (!drag || (e && e.pointerId !== drag.id)) return;
      var moved = drag.moved;
      var prev = drag.prev;
      drag = null;
      el.classList.remove("is-dragging");
      handle.classList.remove("is-grabbing");
      el.style.transform = "";
      // 拖动结束后浏览器可能再补一个 pointermove；短暂压掉倾斜，
      // 避免卡片停在拖拽末尾的倾角上。
      el.__tiltSuppress = Date.now() + 220;
      if (moved) {
        var left = parseFloat(el.style.left);
        var top = parseFloat(el.style.top);
        if (isFinite(left) && isFinite(top)) {
          panelPos[key] = { left: left, top: top };
          savePanels();
        }
      } else {
        el.style.left = prev.left;
        el.style.top = prev.top;
        el.style.right = prev.right;
        el.style.bottom = prev.bottom;
      }
      try { handle.releasePointerCapture(e.pointerId); } catch (err) {}
    }
    handle.addEventListener("pointerup", finish);
    handle.addEventListener("pointercancel", finish);

    handle.addEventListener("dblclick", function (e) {
      if (e.target.closest && e.target.closest("button, select, input, textarea, a, option")) return;
      resetPanel(key);
    });
  }

  var panelResizeTimer = null;
  window.addEventListener("resize", function () {
    clearTimeout(panelResizeTimer);
    panelResizeTimer = setTimeout(function () {
      applyStoredPanels();
      if (!mqMobile.matches) {
        ensurePanelInView("inspector");
        var pop = $("#edgePopover");
        if (pop && pop.classList.contains("is-open") && panelPos.edge) ensurePanelInView("edge");
      }
      var ep = $("#editorPanel");
      if (ep && !ep.hasAttribute("hidden")) ensurePanelInView("editor");
    }, 160);
  });

  /* ------------------------------------------------------------------ *
   * 图数据（真实拓扑由 /api/topology 填充）
   * ------------------------------------------------------------------ */
  var ALL_NODES = [];
  var LINKS = [];
  var HOSTS = [];
  var NODE_BY_ID = {};
  var LINK_BY_ID = {};
  var LINK_INDEX = {};
  var LINK_BY_PAIR = {};
  var LINK_METRICS = {};
  var ADJ = {};
  var TOPOLOGY = null;
  var topoSig = "";

  function pairKey(a, b) { return a < b ? a + "|" + b : b + "|" + a; }

  function rebuildIndexes() {
    NODE_BY_ID = {};
    LINK_BY_ID = {};
    LINK_INDEX = {};
    LINK_BY_PAIR = {};
    LINK_METRICS = {};
    ADJ = {};
    ALL_NODES.forEach(function (n) { NODE_BY_ID[n.id] = n; ADJ[n.id] = []; });
    LINKS.forEach(function (l, i) {
      LINK_BY_ID[l.id] = l;
      LINK_INDEX[l.id] = i;
      LINK_BY_PAIR[pairKey(l.a, l.b)] = l;
      ADJ[l.a].push(l.b);
      ADJ[l.b].push(l.a);
      if (l.raw) {
        LINK_METRICS[l.id] = {
          bw: l.raw.bw,
          delay: l.raw.delay_ms,
          loss: l.raw.loss,
          weight: l.raw.weight,
          mst: l.raw.mst,
          failed: l.raw.failed,
          utilization: l.raw.utilization,
          capacity_mbps: l.raw.capacity_mbps,
          tx_bps: l.raw.tx_bps,
          rx_bps: l.raw.rx_bps,
          status: l.raw.status
        };
      }
    });
  }

  function linkBetween(a, b) { return LINK_BY_PAIR[pairKey(a, b)] || null; }

  function portLabel(nodeId, linkId) {
    var link = LINK_BY_ID[linkId];
    var node = NODE_BY_ID[nodeId];
    if (!link) return nodeId;
    if (node && node.group === "host") return nodeId + "-eth0";
    var port = link.a === nodeId ? link.port_a : link.port_b;
    return nodeId + "-eth" + port;
  }

  function updateHostSelects() {
    var srcSel = $("#pingSrc");
    var dstSel = $("#pingDst");
    if (!srcSel || !dstSel) return;
    var prevSrc = srcSel.value;
    var prevDst = dstSel.value;
    [srcSel, dstSel].forEach(function (sel, index) {
      sel.innerHTML = "";
      HOSTS.forEach(function (name) {
        var opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        sel.appendChild(opt);
      });
      var want = index === 0 ? prevSrc : prevDst;
      if (HOSTS.indexOf(want) >= 0) sel.value = want;
    });
    if (HOSTS.length >= 2 && srcSel.value === dstSel.value) {
      var other = HOSTS.filter(function (h) { return h !== srcSel.value; })[0];
      dstSel.value = other;
    }
    S.ping.src = srcSel.value || "";
    S.ping.dst = dstSel.value || "";
    updateTermTitle();
  }

  // 编辑器草稿 → 与 /api/topology 同形的模型（只用于画布预览）
  function specToModel(spec) {
    var switches = [];
    var hosts = [];
    var links = [];
    var switchByName = {};
    var hostByName = {};
    var neighbors = {};
    var ports = {};
    var hostEdge = {};

    (spec.switches || []).forEach(function (item) {
      var model = {
        id: item.name, name: item.name, label: item.name, group: "switch",
        dpid: item.dpid, x: item.x, y: item.y,
        degree: 0, neighbors: [], hosts: [], discovered: true, ports: []
      };
      switches.push(model);
      switchByName[item.name] = model;
      neighbors[item.name] = [];
      ports[item.name] = [];
    });
    (spec.hosts || []).forEach(function (item) {
      var model = {
        id: item.name, name: item.name, label: item.name, group: "host",
        ip: item.ip, mac: item.mac, x: item.x, y: item.y,
        switch: null, switch_port: null, host_port: null,
        discovered: true, agent_seen: true
      };
      hosts.push(model);
      hostByName[item.name] = model;
    });

    (spec.links || []).forEach(function (item) {
      var a = item.a;
      var b = item.b;
      var id = "l:" + (a < b ? a + "-" + b : b + "-" + a);
      links.push({
        id: id, a: a, b: b, port_a: item.port_a, port_b: item.port_b,
        a_role: switchByName[a] ? "switch" : "host",
        b_role: switchByName[b] ? "switch" : "host",
        bw: item.bw, delay_ms: item.delay_ms, loss: item.loss,
        discovered: true, ports_source: "spec",
        weight: null, mst: null, failed: false
      });
      if (switchByName[a] && switchByName[b]) {
        neighbors[a].push(b);
        neighbors[b].push(a);
      }
      if (switchByName[a]) ports[a].push(item.port_a);
      if (switchByName[b]) ports[b].push(item.port_b);
      if (switchByName[a] && hostByName[b]) {
        hostEdge[b] = { switch: a, switch_port: item.port_a, host_port: item.port_b };
      } else if (hostByName[a] && switchByName[b]) {
        hostEdge[a] = { switch: b, switch_port: item.port_b, host_port: item.port_a };
      }
    });

    switches.forEach(function (sw) {
      sw.degree = neighbors[sw.name].length;
      sw.neighbors = neighbors[sw.name].slice().sort();
      sw.ports = ports[sw.name].slice().sort(function (x, y) { return x - y; });
    });
    hosts.forEach(function (host) {
      var edge = hostEdge[host.name];
      if (edge) {
        host.switch = edge.switch;
        host.switch_port = edge.switch_port;
        host.host_port = edge.host_port;
        if (switchByName[edge.switch]) switchByName[edge.switch].hosts.push(host.name);
      }
    });

    return {
      ok: true,
      version: 1,
      name: spec.name || "draft",
      source: "draft",
      ready: true,
      switches: switches,
      hosts: hosts,
      links: links,
      mst_edges: [],
      summary: {
        n_switches: switches.length,
        n_hosts: hosts.length,
        n_links: links.length,
        n_discovered_switches: switches.length,
        n_discovered_hosts: hosts.length,
        n_discovered_links: links.length
      },
      warnings: []
    };
  }

  function applyTopology(model) {
    TOPOLOGY = model;
    var signature = JSON.stringify({
      nodes: model.switches.concat(model.hosts).map(function (n) {
        return [n.id, n.x, n.y, n.group];
      }),
      links: model.links.map(function (l) {
        return [l.id, l.a, l.b, l.port_a, l.port_b];
      })
    });

    ALL_NODES = model.switches.concat(model.hosts).map(function (n) {
      var ov = EDITOR.active ? null : S.layout.overrides[n.id];
      return {
        id: n.id, label: n.name, group: n.group,
        x: Number(ov && isFinite(ov.x) ? ov.x : n.x),
        y: Number(ov && isFinite(ov.y) ? ov.y : n.y),
        raw: n
      };
    });
    LINKS = model.links.map(function (l) {
      return {
        id: l.id, a: l.a, b: l.b,
        port_a: l.port_a, port_b: l.port_b, raw: l
      };
    });
    HOSTS = model.hosts.map(function (h) { return h.name; });
    rebuildIndexes();

    var changed = signature !== topoSig;
    topoSig = signature;
    if (changed && nodes && edges) {
      stopDragTug(false);
      stopPingFx(true);
      resetRatesHold();
      OV_META = {};
      var built = buildElements();
      nodes.clear();
      edges.clear();
      nodes.add(built.nodes);
      edges.add(built.edges);
      sigNodes.clear();
      sigEdges.clear();
      updateHostSelects();
      if (!EDITOR.active) {
        requestAnimationFrame(function () {
          if (network) network.fit({ animation: false });
        });
      }
    } else if (changed) {
      updateHostSelects();
    }

    var summary = model.summary || {};
    setText("#swCount", String(summary.n_switches || model.switches.length));
    setText("#hostCount", String(summary.n_hosts || model.hosts.length));
    setText("#linkCount", String(summary.n_links || model.links.length));
    var chipSuffix = model.source === "draft" ? " · 草稿" : "";
    setText("#topoChip", (model.name || "拓扑") + " · " +
      (summary.n_switches || model.switches.length) + " 交换机 / " +
      (summary.n_hosts || model.hosts.length) + " 主机" + chipSuffix);
    updateDisplayRates();
    if (model.source === "draft") {
      setSrcStatus("warn", "编辑草稿 · 未应用");
    } else if (model.warnings && model.warnings.length) {
      setSrcStatus("warn", model.ready ? "拓扑有告警" : "拓扑未就绪");
    } else {
      setSrcStatus("on", "Ryu 实时");
    }
    recompute(true);
    updateStats();
    updateOpenPanels();
  }

  function setText(selector, text) {
    var el = $(selector);
    if (el && el.textContent !== text) el.textContent = text;
  }

  /* ------------------------------------------------------------------ *
   * 布局：手动位置覆盖 / 重置
   * 物理引擎常驻关闭；「一键散开布局」是编辑器里的纯计算，不经过这里。
   * ------------------------------------------------------------------ */
  function saveLivePositions() {
    try {
      localStorage.setItem(LIVE_POS_KEY, JSON.stringify(S.layout.overrides));
    } catch (e) { /* 隐私模式忽略 */ }
  }

  function resetLayout() {
    stopDragTug(false);
    S.layout.overrides = {};
    if (!EDITOR.active) {
      try { localStorage.removeItem(LIVE_POS_KEY); } catch (e) {}
    }
    if (!network || !nodes) return;
    var updates = [];
    ALL_NODES.forEach(function (n) {
      var raw = n.raw || {};
      var x = Number(raw.x);
      var y = Number(raw.y);
      if (!isFinite(x) || !isFinite(y)) return;
      n.x = x;
      n.y = y;
      updates.push({ id: n.id, x: x, y: y, fixed: true });
    });
    if (updates.length) nodes.update(updates);
    requestAnimationFrame(function () { network.fit({ animation: false }); });
    recompute(true);
    addTerm("LAYOUT", "", "已重置布局：清除手动位置，回到拓扑坐标");
  }

  /* 拖拽交互：被拖节点完全跟手，一跳邻居只按 20% 位移轻微跟随（封顶 36px），
     松手后 260ms 缓动回原位；其余节点不动。目的不是物理模拟，而是让人能
     把某个节点“抽出来”观察它和邻居的连接，又不会被弹簧把邻居吸成一团。 */
  var TUG_RATIO = 0.2;
  var TUG_MAX = 36;
  var TUG_BACK_MS = 260;

  function cancelTugAnim() {
    if (S.drag.raf) {
      cancelAnimationFrame(S.drag.raf);
      S.drag.raf = 0;
    }
  }

  function clearTugFocus() {
    S.drag.focused = null;
    S.drag.homes = null;
    S.drag.start = null;
    S.drag.dragIds = [];
  }

  /* 拖完把节点重新钉住（vis 只允许拖动 fixed=false 的节点） */
  function pinDragNodes(ids) {
    if (!ids || !ids.length || !nodes || !network) return;
    var pos = network.getPositions(ids);
    var updates = [];
    ids.forEach(function (id) {
      var p = pos[id];
      if (!p || !nodes.get(id)) return;
      updates.push({ id: id, x: p.x, y: p.y, fixed: true });
    });
    if (updates.length) nodes.update(updates);
  }

  function beginDragTug(ids) {
    // 上一次的回位动画若还没跑完，先立即归位，避免留下半截偏移
    stopDragTug(true);
    if (EDITOR.active || !network || !ids || !ids.length) return;
    // vis 只移动拖动前 fixed=false 的节点：必须在 dragStart 回调里先解钉
    nodes.update(ids.map(function (id) {
      return { id: id, fixed: false };
    }));
    S.drag.dragIds = ids.slice();
    if (ids.length > 1) {
      // 多选拖动只做聚焦压暗，不做跟随，避免互相拉扯
      S.drag.focused = ids[0];
      scheduleRecompute();
      return;
    }
    var id = ids[0];
    var set = {};
    (ADJ[id] || []).forEach(function (nb) { set[nb] = true; });
    delete set[id];
    var nbrs = Object.keys(set);
    var pos = nbrs.length ? network.getPositions(nbrs) : {};
    var homes = {};
    nbrs.forEach(function (nid) {
      var p = pos[nid];
      if (p) homes[nid] = { x: p.x, y: p.y };
    });
    var p0 = network.getPosition(id);
    S.drag.focused = id;
    S.drag.homes = homes;
    S.drag.start = p0 ? { x: p0.x, y: p0.y } : null;
    scheduleRecompute();
  }

  function dragTug(ids) {
    if (!S.drag.homes || !S.drag.start || !S.drag.focused) return;
    if (!ids || ids.indexOf(S.drag.focused) < 0) return;
    var cur = network.getPosition(S.drag.focused);
    if (!cur) return;
    var ox = (cur.x - S.drag.start.x) * TUG_RATIO;
    var oy = (cur.y - S.drag.start.y) * TUG_RATIO;
    var len = Math.sqrt(ox * ox + oy * oy);
    if (len > TUG_MAX) { ox *= TUG_MAX / len; oy *= TUG_MAX / len; }
    var updates = [];
    Object.keys(S.drag.homes).forEach(function (nid) {
      if (!nodes.get(nid)) return;
      var home = S.drag.homes[nid];
      updates.push({ id: nid, x: home.x + ox, y: home.y + oy });
    });
    if (updates.length) nodes.update(updates);
  }

  function endDragTug() {
    var homes = S.drag.homes;
    var dragIds = S.drag.dragIds.slice();
    // 松手立即取消压暗；被拖节点钉在落点，邻居位置缓动回原位
    S.drag.focused = null;
    S.drag.dragIds = [];
    pinDragNodes(dragIds);
    scheduleRecompute();
    if (!homes || !network || !nodes) {
      clearTugFocus();
      return;
    }
    var ids = Object.keys(homes).filter(function (nid) { return !!nodes.get(nid); });
    cancelTugAnim();
    if (!ids.length) {
      clearTugFocus();
      return;
    }
    var from = network.getPositions(ids);
    var t0 = performance.now();
    function step(now) {
      var t = Math.min(1, (now - t0) / TUG_BACK_MS);
      var e = 1 - Math.pow(1 - t, 3);
      var updates = [];
      ids.forEach(function (nid) {
        var home = homes[nid], start = from[nid];
        if (!home || !start || !nodes.get(nid)) return;
        updates.push({
          id: nid,
          x: start.x + (home.x - start.x) * e,
          y: start.y + (home.y - start.y) * e
        });
      });
      if (updates.length) nodes.update(updates);
      if (t < 1) {
        S.drag.raf = requestAnimationFrame(step);
      } else {
        S.drag.raf = 0;
        clearTugFocus();
      }
    }
    S.drag.raf = requestAnimationFrame(step);
  }

  /* 立即结束拖拽交互；restore=true 时把邻居放回原位（重置/进编辑器/刷新拓扑）。 */
  function stopDragTug(restore) {
    cancelTugAnim();
    var homes = S.drag.homes;
    if (restore && homes && network && nodes) {
      var updates = [];
      Object.keys(homes).forEach(function (nid) {
        if (!nodes.get(nid)) return;
        updates.push({ id: nid, x: homes[nid].x, y: homes[nid].y });
      });
      if (updates.length) nodes.update(updates);
    }
    pinDragNodes(S.drag.dragIds);
    clearTugFocus();
    scheduleRecompute();
  }

  /* ------------------------------------------------------------------ *
   * 状态
   * ------------------------------------------------------------------ */
  var S = {
    rates: [],
    ratesByLink: {},
    /* 流量增量 hold：观测到速率后在 HOLD_MS 内线性衰减，
       避免单发 ping 的两轮采样之间整条边闪回空闲。 */
    holdRates: {},
    nodeRates: {},
    nodeAlarm: {},
    /* 缩放分桶：0 = 远景(<0.75)、1 = 常规、2 = 近景(>1.4) */
    zoomBucket: 1,
    colorMode: "rate",     // rate | util（链路着色依据）
    lastFlow: null,
    hoverNode: null,
    hoverEdge: null,
    focusNode: null,
    selectedEdge: null,
    inspectNode: null,
    ping: {
      src: "h1",
      dst: "h4",
      active: false,
      path: [],
      pathNodes: {},
      pathLinks: {},
      shown: {},
      visible: {},
      pathInfo: null,
      pathToken: 0,
      fx: null
    },
    test: {
      size: 56,
      count: 4,
      interval: 0.2,
      duration: 10,
      pingWanted: false,
      pingRunToken: 0,
      pingJobId: null,
      pingTimer: null,
      pingAllJobId: null,
      pingAllTimer: null,
      udpJobId: null,
      udpTimer: null,
      pingLine: null,
      pingAllLine: null,
      udpLine: null
    },
    path: {
      mode: "bfs",
      bidirectional: true,
      last: null,
      appliedAt: 0,
      token: 0
    },
    layout: {
      overrides: {}
    },
    drag: {
      focused: null,
      homes: null,
      start: null,
      dragIds: [],
      raf: 0
    }
  };

  try {
    S.layout.overrides = JSON.parse(localStorage.getItem(LIVE_POS_KEY) || "{}") || {};
  } catch (e) {
    S.layout.overrides = {};
  }

  var RYU_ONLINE = null;
  var flowInFlight = false;
  var topoInFlight = false;
  var trafficTimer = null;
  var topoTimer = null;

  // 编辑器模式：暂停真实轮询，画布显示草稿；点击/拖动交给 editor.js
  var EDITOR = {
    active: false,
    clickHandler: null,
    dragHandler: null,
    dragStartHandler: null,
    firstRender: false
  };

  /* ------------------------------------------------------------------ *
   * 图初始化
   * ------------------------------------------------------------------ */
  var network = null;
  var nodes = null;
  var edges = null;
  var TOP3 = {};
  var sigNodes = new Map();
  var sigEdges = new Map();
  var OV_META = {};

  function buildElements() {
    var P = palette();

    var nodeData = ALL_NODES.map(function (n) {
      return {
        id: n.id,
        label: n.label,
        group: n.group,
        x: n.x,
        y: n.y,
        fixed: true,
        shape: "image",
        image: iconDataUri(n.group, "normal"),
        size: nodeIconSize(n.group) * zoomSizeFactor(n.group),
        opacity: 1,
        font: { color: P.nodeLabel, size: n.group === "host" ? 10 : 12, face: "Noto Sans CJK SC" }
      };
    });

    var edgeData = LINKS.map(function (l) {
      return {
        id: l.id,
        from: l.a,
        to: l.b,
        color: { color: P.edge, highlight: P.edgeHi, hover: P.edgeHi },
        width: 1.5,
        hoverWidth: 1.5,
        label: " ",
        smooth: { enabled: true, type: "continuous", roundness: 0.42 },
        arrows: { to: { enabled: false } },
        font: {
          face: "DejaVu Sans Mono",
          size: 9,
          color: P.labelEdge,
          strokeWidth: 2,
          strokeColor: P.labelHalo,
          align: "horizontal"
        }
      };
    });

    LINKS.forEach(function (l) {
      [["fwd", l.a, l.b, P.fwd], ["ret", l.b, l.a, P.ret]].forEach(function (cfg) {
        var id = overlayId(cfg[1], cfg[2]);
        OV_META[id] = { a: cfg[1], b: cfg[2], dir: cfg[0] };
        edgeData.push({
          id: id,
          from: cfg[1],
          to: cfg[2],
          hidden: true,
          color: { color: cfg[3], highlight: cfg[3], hover: cfg[3] },
          width: cfg[0] === "fwd" ? 3.4 : 3.2,
          hoverWidth: cfg[0] === "fwd" ? 3.4 : 3.2,
          label: " ",
          dashes: false,
          smooth: { enabled: true, type: "curvedCW", roundness: 0.22 },
          arrows: { to: { enabled: true, scaleFactor: 0.55, type: "arrow" } },
          selectionWidth: 1,
          font: {
            face: "DejaVu Sans Mono",
            size: 9,
            color: P.labelEdge,
            strokeWidth: 2,
            strokeColor: P.labelHalo
          }
        });
      });
    });

    return { nodes: nodeData, edges: edgeData };
  }

  function overlayId(a, b) { return "ov:" + a + ">" + b; }

  /* T8 idle 投影：画布静止时整张网悬浮（CSS drop-shadow），
     拖动/缩放/悬停一类的交互开始后立刻撤掉，避免每帧为整块画布做滤镜。 */
  var canvasIdleTimer = null;
  function markCanvasActive() {
    var stage = document.querySelector(".stage");
    if (!stage) return;
    stage.classList.add("is-interacting");
    clearTimeout(canvasIdleTimer);
    canvasIdleTimer = setTimeout(function () {
      canvasIdleTimer = null;
      stage.classList.remove("is-interacting");
    }, 700);
  }

  function initGraph() {
    var built = buildElements();
    nodes = new vis.DataSet(built.nodes);
    edges = new vis.DataSet(built.edges);
    var P = palette();

    network = new vis.Network($("#topology"), { nodes: nodes, edges: edges }, {
      autoResize: true,
      /* 物理常驻关闭（vis 默认是开的，必须显式关掉）：拖拽用有界跟随，
         编辑器的一次性散开布局是纯计算，不需要物理引擎。 */
      physics: { enabled: false },
      layout: { improvedLayout: false },
      interaction: {
        hover: true,
        dragNodes: true,
        dragView: true,
        zoomView: true,
        tooltipDelay: 250
      },
      nodes: {
        shape: "image",
        size: 24,
        font: { face: "Noto Sans CJK SC", size: 12, color: P.nodeLabel }
      },
      groups: {
        switch: {
          shape: "image",
          size: 26,
          font: { face: "Noto Sans CJK SC", size: 12, color: P.nodeLabel }
        },
        host: {
          shape: "image",
          size: 19,
          font: { face: "Noto Sans CJK SC", size: 10, color: P.nodeLabel }
        }
      },
      edges: {
        color: { color: P.edge, highlight: P.edgeHi, hover: P.edgeHi },
        width: 1.5,
        hoverWidth: 1.5,
        smooth: { enabled: true, type: "continuous", roundness: 0.42 },
        arrows: { to: { enabled: false } },
        font: {
          face: "DejaVu Sans Mono",
          size: 9,
          color: P.labelEdge,
          strokeWidth: 2,
          strokeColor: P.labelHalo,
          align: "horizontal"
        }
      }
    });

    network.on("click", onCanvasClick);
    network.on("doubleClick", function (p) {
      if (EDITOR.active || !p.nodes || !p.nodes.length) return;
      if (window.__editor && window.__editor.openAt) {
        window.__editor.openAt(p.nodes[0]);
      }
    });
    network.on("dragStart", function (p) {
      markCanvasActive();
      if (EDITOR.active) {
        if (p.nodes && p.nodes.length) {
          // vis 只移动拖动前 fixed=false 的节点；编辑器里同样要先解钉，
          // 否则「拓扑编辑」模式下节点拖不动（看起来像自由拖动失效）。
          nodes.update(p.nodes.map(function (id) {
            return { id: id, fixed: false };
          }));
          if (EDITOR.dragStartHandler) EDITOR.dragStartHandler(p.nodes.slice());
        }
        return;
      }
      // 实时模式：被拖节点跟手，一跳邻居轻微跟随，周围压暗以突出连接关系
      if (p.nodes && p.nodes.length) beginDragTug(p.nodes.slice());
    });
    network.on("dragging", function (p) {
      markCanvasActive();
      if (EDITOR.active || !p.nodes || !p.nodes.length) return;
      dragTug(p.nodes);
    });
    network.on("dragEnd", function (p) {
      markCanvasActive();
      if (!p.nodes || !p.nodes.length) {
        endDragTug();
        return;
      }
      var pos = network.getPositions(p.nodes);
      var list = p.nodes.map(function (id) {
        return { id: id, x: pos[id].x, y: pos[id].y };
      });
      if (EDITOR.active) {
        if (EDITOR.dragHandler) EDITOR.dragHandler(list);
        // 松手后按落点重新钉住，保持编辑器里「拖完即固定」的行为
        nodes.update(list.map(function (item) {
          return { id: item.id, x: item.x, y: item.y, fixed: true };
        }));
        return;
      }
      // 实时模式：把用户拖动的位置覆盖写进 localStorage，刷新后沿用。
      list.forEach(function (item) {
        S.layout.overrides[item.id] = {
          x: Math.round(item.x), y: Math.round(item.y)
        };
      });
      // 被拖节点钉在落点，邻居缓动回原位
      nodes.update(list.map(function (item) {
        return { id: item.id, x: item.x, y: item.y, fixed: true };
      }));
      saveLivePositions();
      endDragTug();
    });
    network.on("zoom", function () {
      markCanvasActive();
      var b = zoomBucketFor(network.getScale());
      if (b !== S.zoomBucket) {
        S.zoomBucket = b;
        recompute(true);
      }
    });

    network.on("hoverNode", function (p) {
      markCanvasActive();
      if (S.hoverNode === p.node) return;
      S.hoverNode = p.node;
      scheduleRecompute();
    });
    network.on("blurNode", function () {
      if (S.hoverNode === null) return;
      S.hoverNode = null;
      scheduleRecompute();
    });
    network.on("hoverEdge", function (p) {
      markCanvasActive();
      if (S.hoverEdge === p.edge) return;
      S.hoverEdge = p.edge;
      setCursor("pointer");
      updateEdgeTip();
      scheduleRecompute();
    });
    network.on("blurEdge", function () {
      if (S.hoverEdge === null) return;
      S.hoverEdge = null;
      hideEdgeTip();
      setCursor("");
      scheduleRecompute();
    });

    requestAnimationFrame(function () {
      network.fit({ animation: false });
    });

    var resizeTimer = null;
    var lastSize = { w: 0, h: 0 };
    var ro = new ResizeObserver(function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        if (!network) return;
        var el = $("#stage");
        var w = el.clientWidth;
        var h = el.clientHeight;
        network.setSize("100%", "100%");
        if (Math.abs(w - lastSize.w) > 8 || Math.abs(h - lastSize.h) > 8) {
          lastSize.w = w;
          lastSize.h = h;
          // 刚拖过侧栏宽度时不 fit，否则会重置用户当前的缩放/平移
          if (Date.now() - sideResizeAt > 1200) network.fit({ animation: false });
        }
        network.redraw();
      }, 160);
    });
    ro.observe($("#stage"));
  }

  function setCursor(v) {
    var stage = $("#stage");
    var topo = $("#topology");
    if (stage) stage.style.cursor = v;
    if (topo) topo.style.cursor = v;
  }

  /* ------------------------------------------------------------------ *
   * 渲染管线：状态 → 样式 → 批量提交
   * ------------------------------------------------------------------ */
  var rafQueued = false;

  function scheduleRecompute() {
    if (rafQueued) return;
    rafQueued = true;
    requestAnimationFrame(function () {
      rafQueued = false;
      recompute(false);
    });
  }

  function focusInfo() {
    var f = S.drag.focused || S.hoverNode || S.focusNode;
    if (!f) return null;
    var ns = {};
    ns[f] = true;
    (ADJ[f] || []).forEach(function (nb) { ns[nb] = true; });
    var es = {};
    LINKS.forEach(function (l) {
      if (l.a === f || l.b === f) es[l.id] = true;
    });
    return { node: f, nodes: ns, edges: es };
  }

  function computeTop3() {
    var out = {};
    S.rates.map(function (r, i) { return { r: r, i: i }; })
      .sort(function (a, b) { return b.r - a.r; })
      .slice(0, 3)
      .forEach(function (x) { out[LINKS[x.i].id] = true; });
    return out;
  }

  /* 链路负载 >80%：两端节点的图标进入告警态。
     速率是 B/s，链路带宽是 Mbps，所以 ×8 后除以 bw×1e6。 */
  function computeAlarmNodes() {
    var out = {};
    if (EDITOR.active) return out;
    /* ping 演示与静态路径期间拓扑上不显示流量状态，告警也一并隐藏 */
    if (S.ping.fx || S.ping.active) return out;
    if (S.colorMode === "util") {
      LINKS.forEach(function (l) {
        var u = (LINK_METRICS[l.id] || {}).utilization;
        /* 80–100% 只把链路画红，节点不出现感叹号；>100% 才用紫色 ! */
        if (u != null && isFinite(u) && u > 100) {
          out[l.a] = true;
          out[l.b] = true;
        }
      });
      return out;
    }
    LINKS.forEach(function (l) {
      var bw = Number(l.bw != null ? l.bw : (l.raw && l.raw.bw));
      if (!(bw > 0)) return;
      var pair = S.ratesByLink[l.id] || {};
      var rate = Math.max(pair.a_to_b || 0, pair.b_to_a || 0);
      if (rate * 8 / (bw * 1e6) <= ALARM_UTIL) return;
      out[l.a] = true;
      out[l.b] = true;
    });
    return out;
  }

  function styleForNode(n, focus) {
    var P = palette();
    var fxOn = !!S.ping.fx;
    var pathShown = !fxOn && !!S.ping.active;
    /* ping 动画期间用 startPingFx 填好的 pathNodes；静止路径用 shown */
    var onPath = fxOn ? !!S.ping.pathNodes[n.id]
      : (pathShown && !!S.ping.shown[n.id]);
    var isHover = S.hoverNode === n.id;
    var interacting = isHover || S.focusNode === n.id || S.drag.focused === n.id;
    /* 路径/ping 期间路径节点不参与「悬停别的节点就压暗」 */
    var dimFocus = !!(focus && !focus.nodes[n.id] && !onPath);
    /* ping 动画与静态路径都只轻微淡化路径外节点 */
    var dimFx = !!((fxOn || pathShown) && !onPath && !interacting);
    var alarm = !fxOn && !pathShown && !!S.nodeAlarm[n.id];
    var alarmState = S.colorMode === "util" ? "over" : "alarm";
    var state = alarm ? alarmState :
      (onPath ? "path" : (interacting ? "selected" : "normal"));

    return {
      image: iconDataUri(n.group, state),
      size: nodeIconSize(n.group) * zoomSizeFactor(n.group) *
        ((state === "alarm" || state === "over") ? 1.1 :
          (state === "selected" || state === "path") ? 1.15 : 1),
      /* 非聚焦节点只轻微虚化（0.55），避免选中一个节点就把整张图压黑 */
      opacity: dimFocus ? 0.55 : (dimFx ? 0.62 : 1),
      font: {
        color: (dimFocus || dimFx) ? P.dimLabel : P.nodeLabel,
        size: n.group === "host" ? 10 : 12
      }
    };
  }

  function styleForEdge(e, focus, top3) {
    var P = palette();
    var pathActive = !!S.ping.active;

    if (e.id.slice(0, 3) === "ov:") {
      /* 方向只看路径实际遍历的 from→to：去程恒蓝、回程恒绿，
         不再依赖 OV_META 里按物理链路 a/b 记的 dir。 */
      var dir = pathActive ? S.ping.visible[e.id] : null;
      var visible = dir === "fwd" || dir === "ret";
      var w = dir === "ret" ? 2.6 : 2.9;
      var oc = dir === "ret" ? P.ret : P.fwd;
      return {
        hidden: !visible,
        width: w,
        hoverWidth: w,
        color: { color: oc, highlight: oc, hover: oc },
        label: " ",
        arrows: { to: { enabled: visible, scaleFactor: 0.5, type: "arrow" } }
      };
    }

    /* ping 光点动画期间：拓扑上隐藏所有流量颜色/数字/告警，
       只保留「ping 路径指定色加粗 + 其余链路淡化」，不加箭头。 */
    if (S.ping.fx) {
      var fxPath = !!S.ping.pathLinks[e.id];
      var fxColors = pingFxColors();
      var fw = fxPath ? 3.4 : 1;
      var fc = fxPath ? fxColors.link : P.edgeDim;
      var fxHover = S.hoverEdge === e.id || S.selectedEdge === e.id;
      if (S.drag.focused && focus && focus.edges[e.id] && !fxPath) {
        fw = 2.6;
        fc = P.edgeHi;
      }
      if (fxHover) {
        fw = Math.max(fw, 2.2) + (fxPath ? 1.4 : 1.8);
        fc = fxPath ? fxColors.link : P.edgeHi;
      }
      return {
        hidden: false,
        width: fw,
        hoverWidth: fw,
        color: {
          color: fc,
          highlight: fxPath ? fxColors.link : P.edgeHi,
          hover: fxPath ? fxColors.link : P.edgeHi
        },
        label: " ",
        arrows: { to: { enabled: false } }
      };
    }

    /* 静态路径（计算/应用结果）：整条路径琥珀色叠加，路径外压暗；
       流量颜色/数字暂停显示，去/回程方向由 ov: 箭头表达。 */
    if (pathActive) {
      var phPath = !!S.ping.pathLinks[e.id];
      var phWidth = phPath ? 4.6 : 1;
      var phColor = phPath ? P.amber : P.edgeDim;
      var phHover = S.hoverEdge === e.id || S.selectedEdge === e.id;
      if (S.drag.focused && focus && focus.edges[e.id] && !phPath) {
        phWidth = 2.6;
        phColor = P.edgeHi;
      }
      if (phHover) {
        phWidth = Math.max(phWidth, 2.2) + (phPath ? 1.2 : 1.6);
        phColor = phPath ? P.amber : P.edgeHi;
      }
      return {
        hidden: false,
        width: phWidth,
        hoverWidth: phWidth,
        color: {
          color: phColor,
          highlight: phPath ? P.amber : P.edgeHi,
          hover: phPath ? P.amber : P.edgeHi
        },
        label: " ",
        arrows: { to: { enabled: false } }
      };
    }

    /* 利用率着色（T29 选项）：0 空闲灰；0–40/40–80/80–100/>100 四段，
       >100 紫色虚线 +「超卖」；utilization 数值只在悬停提示里显示。 */
    if (S.colorMode === "util" && !EDITOR.active) {
      var um = LINK_METRICS[e.id] || {};
      var u = um.utilization;
      var over = u != null && isFinite(u) && u > 100;
      var uw = utilWidth(u);
      var uc = utilColor(u);
      var ulabel = over ? "超卖" : " ";
      var uhover = S.hoverEdge === e.id || S.selectedEdge === e.id;
      if (focus && !focus.edges[e.id]) {
        uc = P.edgeDim;
        uw = 1;
        ulabel = " ";
      }
      if (S.drag.focused && focus && focus.edges[e.id] && u == null) {
        uw = 2.6;
        uc = P.edgeHi;
      }
      if (uhover) {
        uw = Math.max(uw, 2.2) + (over ? 1.2 : 1.6);
      }
      /* ≥80% 轻微呼吸（批量重绘，2Hz）；关闭 reduced-motion */
      if (u != null && isFinite(u) && u >= 80 && utilPulseOn &&
          !REDUCE_MOTION) {
        uw += 0.45;
      }
      return {
        hidden: false,
        width: uw,
        hoverWidth: uw,
        color: { color: uc, highlight: uc, hover: uc },
        label: ulabel,
        dashes: over ? [7, 4] : false,
        arrows: { to: { enabled: false } }
      };
    }

    var idx = LINK_INDEX[e.id];
    var r = S.rates[idx] || 0;
    var hidden = false;
    var width = 1.5;
    var color = P.edge;
    var label = " ";
    var hovered = S.hoverEdge === e.id;
    var selected = S.selectedEdge === e.id;

    if (r > 0) {
      width = 4;
      color = rateColor(r);
    }
    if (top3[e.id] && r > 0) label = fmtRate(r);
    if (focus && !focus.edges[e.id]) {
      color = P.edgeDim;
      width = 1;
      label = " ";
    }
    if (hovered || selected) {
      width = Math.max(width, 2.2) + 2;
      if (r <= 0 || (focus && !focus.edges[e.id])) color = P.edgeHi;
      if (r > 0) label = fmtRate(r);
    }
    // 拖动节点时把它的一跳边加粗提亮，方便顺着边看连接关系
    if (S.drag.focused && focus && focus.edges[e.id]) {
      width = Math.max(width, 2.6);
      if (r <= 0) color = P.edgeHi;
    }

    return {
      hidden: hidden,
      width: width,
      hoverWidth: width,
      color: { color: color, highlight: P.edgeHi, hover: P.edgeHi },
      label: label,
      arrows: { to: { enabled: false } }
    };
  }

  function recompute(force) {
    if (!nodes || !edges) return;
    /* fit()/moveTo() 这类程序化缩放不一定触发 zoom 事件，
       这里补一次桶同步（只改变量，样式马上会用新值算）。 */
    if (network) {
      var zb = zoomBucketFor(network.getScale());
      if (zb !== S.zoomBucket) S.zoomBucket = zb;
    }
    var focus = focusInfo();
    /* ping 动画 / 静态路径期间不计算速率标签，拓扑上不显示任何数字 */
    var top3 = (S.ping.fx || S.ping.active) ? {} : computeTop3();
    S.nodeAlarm = computeAlarmNodes();

    var nBatch = [];
    ALL_NODES.forEach(function (n) {
      var st = styleForNode(n, focus);
      var sig = JSON.stringify(st);
      if (force || sigNodes.get(n.id) !== sig) {
        sigNodes.set(n.id, sig);
        st.id = n.id;
        nBatch.push(st);
      }
    });

    var eBatch = [];
    edges.get().forEach(function (e) {
      var st = styleForEdge(e, focus, top3);
      var sig = JSON.stringify(st);
      if (force || sigEdges.get(e.id) !== sig) {
        sigEdges.set(e.id, sig);
        st.id = e.id;
        eBatch.push(st);
      }
    });

    if (nBatch.length) nodes.update(nBatch);
    if (eBatch.length) edges.update(eBatch);
    ensureUtilPulse();
    if (S.hoverEdge) updateEdgeTip();
  }

  /* 流量色带（单位 B/s，与后端 /api/flows 一致）
     0                 → 空闲灰
     0 < r < 100 Kbps  → 蓝 → 青（低速段，ping/UDP 改载荷也能看出差别）
     >= 100 Kbps       → 青 → 紫 → 玫（100 Kbps–10 Mbps，对数插值）
     10 Mbps 是 P3 small profile 的链路容量；P3 超卖仍按最大色展示。 */
  var RATE_FLOOR = 100;
  var RATE_MIN = 12500;
  var RATE_MAX = 1.25e6;   // 10 Mbps = 1.25e6 B/s
  var LOW_FROM = [0x1d, 0x4e, 0xd8];
  var LOW_TO = [0x22, 0xd3, 0xee];
  var MAIN_RAMP = [[0x22, 0xd3, 0xee], [0xa7, 0x8b, 0xfa], [0xfb, 0x71, 0x85]];

  function mixColor(a, b, t) {
    return [
      Math.round(a[0] + (b[0] - a[0]) * t),
      Math.round(a[1] + (b[1] - a[1]) * t),
      Math.round(a[2] + (b[2] - a[2]) * t)
    ];
  }

  function rateColor(r) {
    if (!(r > 0)) return "rgb(138,144,153)";
    if (r < RATE_MIN) {
      var t = Math.log(Math.max(RATE_FLOOR, r) / RATE_FLOOR) /
              Math.log(RATE_MIN / RATE_FLOOR);
      return rgbStr(mixColor(LOW_FROM, LOW_TO, Math.max(0, Math.min(1, t))));
    }
    var lr = Math.log(Math.min(RATE_MAX, r));
    for (var i = 1; i < MAIN_RAMP.length; i++) {
      var hi = MAIN_RAMP[i];
      var lo = MAIN_RAMP[i - 1];
      var hiRate = RATE_MIN * Math.pow(RATE_MAX / RATE_MIN, i / (MAIN_RAMP.length - 1));
      var loRate = RATE_MIN * Math.pow(RATE_MAX / RATE_MIN, (i - 1) / (MAIN_RAMP.length - 1));
      if (r <= hiRate) {
        var k = (lr - Math.log(loRate)) / (Math.log(hiRate) - Math.log(loRate));
        return rgbStr(mixColor(lo, hi, k));
      }
    }
    return rgbStr(MAIN_RAMP[MAIN_RAMP.length - 1]);
  }

  function rgbStr(c) { return "rgb(" + c[0] + "," + c[1] + "," + c[2] + ")"; }

  var COLOR_MODE_KEY = "sdnviz.links.colorMode";
  var utilPulseTimer = null;
  var utilPulseOn = false;

  function hasHighUtil() {
    if (S.colorMode !== "util") return false;
    return LINKS.some(function (l) {
      var u = (LINK_METRICS[l.id] || {}).utilization;
      return u != null && isFinite(u) && u >= 80;
    });
  }

  function stopUtilPulse() {
    if (utilPulseTimer) clearInterval(utilPulseTimer);
    utilPulseTimer = null;
    utilPulseOn = false;
  }

  function ensureUtilPulse() {
    var paused = document.body.classList.contains("is-showcase");
    if (!hasHighUtil() || EDITOR.active || REDUCE_MOTION || paused) {
      stopUtilPulse();
      return;
    }
    if (utilPulseTimer) return;
    utilPulseTimer = setInterval(function () {
      utilPulseOn = !utilPulseOn;
      recompute(false);
    }, 600);
  }

  function fmtStamp(ts) {
    if (ts == null) return "—";
    var ms = typeof ts === "number" ? (ts > 1e12 ? ts : ts * 1000) : Date.parse(ts);
    if (!isFinite(ms)) return "—";
    var d = new Date(ms);
    return ("0" + d.getHours()).slice(-2) + ":" +
      ("0" + d.getMinutes()).slice(-2) + ":" +
      ("0" + d.getSeconds()).slice(-2);
  }

  function pollUtilStamp() {
    if (S.colorMode !== "util") return;
    fetchJSON("/api/metrics/current", 3000).then(function (data) {
      var el = $("#utilStamp");
      if (el) el.textContent = "利用率数据：" +
        fmtStamp(data.ts != null ? data.ts : data.time) +
        (data.strategy ? " · 策略 " + data.strategy : "");
    }).catch(function () {
      var el = $("#utilStamp");
      if (el) el.textContent = "利用率数据：时间不可用";
    });
  }

  function colorModeLabel(mode) {
    return mode === "util" ? "按利用率" : "按流量";
  }

  function setColorMode(mode) {
    S.colorMode = mode === "util" ? "util" : "rate";
    try { localStorage.setItem(COLOR_MODE_KEY, S.colorMode); } catch (e) {}
    var rateBtn = $("#colorModeRate");
    var utilBtn = $("#colorModeUtil");
    if (rateBtn) rateBtn.classList.toggle("is-active", S.colorMode === "rate");
    if (utilBtn) utilBtn.classList.toggle("is-active", S.colorMode === "util");
    var rateRamp = $("#rateRamp");
    var utilRamp = $("#utilRamp");
    if (rateRamp) rateRamp.hidden = S.colorMode === "util";
    if (utilRamp) utilRamp.hidden = S.colorMode !== "util";
    var note = $("#modeNote");
    if (note) {
      note.textContent = S.colorMode === "util"
        ? "按 P3 utilization 着色：≈0%（<0.05%）灰 / 0–40% 绿 / 40–80% 黄 / 80–100% 红 / >100% 紫虚线超卖；悬停链路看数值。"
        : "以 2 秒为周期采样流表增量，颜色随真实速率变化；点击节点看流表，点击链路看链路参数。";
    }
    updateEdgeTip();
    ensureUtilPulse();
    pollUtilStamp();
    if (nodes && edges) recompute(true);
  }

  function initColorMode() {
    var saved = "rate";
    try { saved = localStorage.getItem(COLOR_MODE_KEY) || "rate"; } catch (e) {}
    S.colorMode = saved === "util" ? "util" : "rate";
    var rateBtn = $("#colorModeRate");
    var utilBtn = $("#colorModeUtil");
    if (rateBtn) rateBtn.addEventListener("click", function () { setColorMode("rate"); });
    if (utilBtn) utilBtn.addEventListener("click", function () { setColorMode("util"); });
    var stage = $("#stage");
    if (stage) {
      stage.addEventListener("mousemove", function (ev) {
        var rect = stage.getBoundingClientRect();
        S.mouseX = ev.clientX - rect.left;
        S.mouseY = ev.clientY - rect.top;
        if (S.hoverEdge) updateEdgeTip();
      });
      stage.addEventListener("mouseleave", function () { hideEdgeTip(); });
    }
    setColorMode(S.colorMode);
    setInterval(function () {
      if (S.colorMode === "util" &&
          !document.body.classList.contains("is-showcase")) {
        pollUtilStamp();
      }
    }, 5000);
  }

  function hideEdgeTip() {
    var tip = $("#edgeTip");
    if (tip) tip.hidden = true;
  }

  function updateEdgeTip() {
    var tip = $("#edgeTip");
    if (!tip) return;
    if (S.colorMode !== "util" || !S.hoverEdge) {
      tip.hidden = true;
      return;
    }
    var link = physicalLink(S.hoverEdge);
    if (!link) { tip.hidden = true; return; }
    var m = LINK_METRICS[link.id] || {};
    var u = m.utilization;
    var cap = m.capacity_mbps != null ? m.capacity_mbps : m.bw;
    var over = u != null && isFinite(u) && u > 100;
    var text = link.id + "（" + link.a + " ⇄ " + link.b + "）\n" +
      (u == null || !isFinite(u)
        ? "利用率：无数据"
        : "利用率：" + Number(u).toFixed(2) + "%" + (over ? " · 超卖" : "")) +
      "\n容量：" + (cap == null ? "—" : Number(cap).toFixed(1) + " Mbps");
    tip.textContent = text;
    tip.hidden = false;
    var stage = $("#stage");
    if (!stage) return;
    var maxX = stage.clientWidth - tip.offsetWidth - 8;
    var maxY = stage.clientHeight - tip.offsetHeight - 8;
    tip.style.left = Math.max(8, Math.min(maxX, (S.mouseX || 0) + 14)) + "px";
    tip.style.top = Math.max(8, Math.min(maxY, (S.mouseY || 0) + 14)) + "px";
  }

  /* P3 的空载链路会出现 0.002–0.006% 之类的采样噪声；
     小于该阈值按 0% 空闲处理，避免“0% 还显示绿色”。 */
  var UTIL_ZERO_PCT = 0.05;

  function utilColor(u) {
    var P = palette();
    if (u == null || !isFinite(u)) return P.edgeDim;
    /* 利用率约等于 0 时用空闲灰，与任何非 0 利用率区分开 */
    if (u <= UTIL_ZERO_PCT) return P.edge;
    if (u > 100) return P.utilOver || "#987EBC";
    if (u >= 80) return P.utilHigh || "#CC8898";
    if (u >= 40) return P.utilMid || "#E2C698";
    return P.utilLow || "#7EB89E";
  }

  function utilWidth(u) {
    if (u == null || !isFinite(u) || u <= UTIL_ZERO_PCT) return 1.5;
    if (u > 100 || u >= 80) return 4.6;
    if (u >= 40) return 3.2;
    return 2.2;
  }

  function fmtRate(bytesPerSec) {
    var bps = bytesPerSec * 8;
    if (bps >= 1e9) return (bps / 1e9).toFixed(2) + " Gbps";
    if (bps >= 1e6) return (bps / 1e6).toFixed(2) + " Mbps";
    if (bps >= 1e3) return (bps / 1e3).toFixed(1) + " Kbps";
    return Math.round(bps) + " bps";
  }

  /* ------------------------------------------------------------------ *
   * 真实流量：/api/topology + /api/flows（Ping 模式下彻底冻结）
   * ------------------------------------------------------------------ */
  var sparkValues = [];
  var POLL_MS = 2000;
  var POLL_FAST_MS = 300;
  var TOPO_MS = 5000;
  var trafficOn = false;

  /* T21：流量高亮 hold。只延长「已经观测到增量」的边，绝不凭空点亮；
     停止后随线性衰减在 HOLD_MS 内回到空闲。 */
  var HOLD_MS = 2500;
  var HOLD_TICK_MS = 250;
  var holdTimer = null;

  function resetRatesHold() {
    S.holdRates = {};
    if (holdTimer) clearTimeout(holdTimer);
    holdTimer = null;
  }

  function updateDisplayRates(now) {
    now = now || Date.now();
    var decaying = false;
    S.rates = LINKS.map(function (link) {
      var pair = S.ratesByLink[link.id] || {};
      var raw = Math.max(pair.a_to_b || 0, pair.b_to_a || 0);
      if (raw > 0) {
        S.holdRates[link.id] = { value: raw, at: now };
        return raw;
      }
      if (S.holdRates[link.id]) {
        var age = now - S.holdRates[link.id].at;
        if (age < HOLD_MS) {
          decaying = true;
          return Math.max(0, S.holdRates[link.id].value * (1 - age / HOLD_MS));
        }
        delete S.holdRates[link.id];
      }
      return 0;
    });
    if (decaying) scheduleHoldDecay();
  }

  function scheduleHoldDecay() {
    if (holdTimer) return;
    holdTimer = setTimeout(function () {
      holdTimer = null;
      if (!trafficOn) return;
      updateDisplayRates(Date.now());
      recompute();
      updateStats();
      updateOpenPanels();
    }, HOLD_TICK_MS);
  }

  function anyJobRunning() {
    var T = S.test;
    return !!(T.pingJobId || T.pingAllJobId || T.udpJobId);
  }

  function flowPeriod() {
    return anyJobRunning() ? POLL_FAST_MS : POLL_MS;
  }

  function pollTopology() {
    if (topoInFlight || EDITOR.active) return Promise.resolve(false);
    topoInFlight = true;
    return fetchJSON("/api/topology", 5000)
      .then(function (model) {
        if (EDITOR.active) return false;
        applyTopology(model);
        return true;
      })
      .catch(function (err) {
        RYU_ONLINE = false;
        setSrcStatus("off", "Ryu 离线");
        updateDockStatus();
        if (!pollTopology._logged) {
          pollTopology._logged = true;
          addTerm("ERR", "ret", "拓扑读取失败：" + err.message);
        }
        return false;
      })
      .finally(function () { topoInFlight = false; });
  }

  function pollFlows() {
    if (flowInFlight || EDITOR.active) {
      return Promise.resolve(false);
    }
    flowInFlight = true;
    var T = S.test;
    var q = "";
    /* 单流 ping/UDP 时把两端主机告诉后端，源入向边直接按 h1-s1 点亮，
       不再从 DFS 路径中间「猜」一个接主机的交换机。PingAll 不强制。 */
    if (!T.pingAllJobId && (T.udpJobId || T.pingJobId) &&
        S.ping.src && S.ping.dst) {
      q = "?src=" + encodeURIComponent(S.ping.src) +
          "&dst=" + encodeURIComponent(S.ping.dst);
    }
    return fetchJSON("/api/flows" + q, 9000)
      .then(function (data) {
        if (EDITOR.active) return false;
        S.lastFlow = data;
        S.ratesByLink = data.rates_by_link || {};
        S.nodeRates = data.node_rates || {};
        updateDisplayRates(Date.now());
        RYU_ONLINE = true;
        setSrcStatus("on", "Ryu 实时");
        pollTopology._logged = false;
        recompute();
        updateStats();
        updateOpenPanels();
        return true;
      })
      .catch(function (err) {
        RYU_ONLINE = false;
        setSrcStatus("off", "流表读取失败");
        updateDockStatus();
        if (!pollFlows._logged) {
          pollFlows._logged = true;
          addTerm("ERR", "ret", "流表读取失败：" + err.message);
        }
        return false;
      })
      .finally(function () { flowInFlight = false; });
  }

  function scheduleFlowPoll() {
    if (!trafficOn) return;
    trafficTimer = setTimeout(function () {
      trafficTimer = null;
      if (!trafficOn) return;
      pollFlows().then(scheduleFlowPoll, scheduleFlowPoll);
    }, flowPeriod());
  }

  function startTraffic() {
    stopTraffic();
    trafficOn = true;
    pollTopology();
    pollFlows();
    scheduleFlowPoll();
    topoTimer = setInterval(pollTopology, TOPO_MS);
  }

  function stopTraffic() {
    trafficOn = false;
    if (trafficTimer) clearTimeout(trafficTimer);
    if (topoTimer) clearInterval(topoTimer);
    trafficTimer = null;
    topoTimer = null;
  }

  // 任务启动后把下一轮轮询提前到快采样；任务结束时回到常规节奏。
  function kickFlowPoll() {
    if (!trafficOn) return;
    if (trafficTimer) {
      clearTimeout(trafficTimer);
      trafficTimer = null;
    }
    scheduleFlowPoll();
  }

  function updateStats() {
    var totalBps = S.lastFlow && S.lastFlow.summary
      ? S.lastFlow.summary.total_rate : 0;
    var totalMbps = totalBps * 8 / 1e6;
    var rx = 0, tx = 0;
    if (TOPOLOGY) {
      TOPOLOGY.hosts.forEach(function (host) {
        var rate = S.nodeRates[host.name] || { in: 0, out: 0 };
        rx += rate["in"] || 0;
        tx += rate.out || 0;
      });
    }
    var rxMbps = rx * 8 / 1e6;
    var txMbps = tx * 8 / 1e6;
    var active = S.rates.filter(function (r) { return r > 0; }).length;
    setNum($("#thrValue"), totalMbps >= 100 ? totalMbps.toFixed(0) : totalMbps.toFixed(2));
    setNum($("#rxValue"), rxMbps.toFixed(2) + " Mbps");
    setNum($("#txValue"), txMbps.toFixed(2) + " Mbps");
    setNum($("#activeValue"), active + " / " + LINKS.length);
    $("#sparkNow").textContent = totalMbps.toFixed(2);
    sparkValues.push(totalMbps);
    if (sparkValues.length > 24) sparkValues.shift();
    drawSpark();
  }

  function setNum(el, text) {
    if (!el || el.textContent === text) return;
    el.textContent = text;
    el.classList.remove("is-flash");
    void el.offsetWidth;
    el.classList.add("is-flash");
    setTimeout(function () { el.classList.remove("is-flash"); }, 760);
  }

  function drawSpark() {
    var line = $("#sparkLine");
    var area = $("#sparkArea");
    var dot = $("#sparkDot");
    if (!line || !area || !dot) return;
    var vals = sparkValues.slice();
    while (vals.length < 2) vals.push(0);
    var max = Math.max(10, Math.max.apply(null, vals));
    var w = 240, h = 52, padTop = 5;
    var pts = vals.map(function (v, i) {
      var x = (i / (vals.length - 1)) * w;
      var y = h - (v / max) * (h - padTop) - 1;
      return [x, Math.max(padTop, Math.min(h - 1, y))];
    });
    var d = pts.map(function (p, i) {
      return (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1);
    }).join(" ");
    line.setAttribute("d", d);
    area.setAttribute("d", d + " L" + w + " " + h + " L0 " + h + " Z");
    var last = pts[pts.length - 1];
    dot.setAttribute("cx", last[0].toFixed(1));
    dot.setAttribute("cy", last[1].toFixed(1));
  }

  /* ------------------------------------------------------------------ *
   * 路径：Flask 侧 BFS / DFS（不依赖 P2 的 h1..h4 硬编码）
   * ------------------------------------------------------------------ */
  function requestPath(src, dst, mode, budget) {
    var url = "/api/path?src=" + encodeURIComponent(src) +
      "&dst=" + encodeURIComponent(dst) + "&mode=" + encodeURIComponent(mode || "bfs");
    if (budget) url += "&budget_ms=" + encodeURIComponent(budget);
    return fetchJSON(url, 12000);
  }

  /* ---------------- 任务行（终端里原地刷新的一行） ---------------- */
  function setJobLine(key, tag, cls, text) {
    var body = $("#termBody");
    if (!body) return;
    var line = S.test[key];
    if (!line || !line.parentNode) {
      line = document.createElement("div");
      line.className = "term-line";
      line.innerHTML = '<span class="t-time">' + clockText() + '</span>' +
        '<span class="t-tag ' + (cls || "") + '">' + tag + '</span>' +
        '<span class="t-text"></span>';
      body.appendChild(line);
      S.test[key] = line;
    }
    line.lastChild.textContent = text;
    body.scrollTop = body.scrollHeight;
    markTermDot();
  }

  function stopJob(kind, silent) {
    var T = S.test;
    var idKey = kind === "ping" ? "pingJobId" :
      kind === "pingall" ? "pingAllJobId" : "udpJobId";
    var timerKey = kind === "ping" ? "pingTimer" :
      kind === "pingall" ? "pingAllTimer" : "udpTimer";
    var id = T[idKey];
    if (T[timerKey]) clearInterval(T[timerKey]);
    T[timerKey] = null;
    T[idKey] = null;
    if (id) {
      fetch("/api/" + kind + "/" + id, { method: "DELETE", cache: "no-store" })
        .catch(function () {});
      if (!silent) addTerm(kind.toUpperCase(), "ret", "任务 " + id + " 已停止");
    }
    if (kind === "ping") {
      T.pingWanted = false;
      T.pingRunToken += 1;
      stopPingFx(true);
    }
    updateButtons();
    updateDockStatus();
    kickFlowPoll();
  }

  function pollPingJob() {
    var T = S.test;
    var jobId = T.pingJobId;
    if (!jobId) return;
    fetchJSON("/api/ping/" + jobId, 4000).then(function (job) {
      if (T.pingJobId !== jobId) return;
      var rtt = job.rtt_avg_ms == null ? "—" : job.rtt_avg_ms.toFixed(2) + " ms";
      setJobLine("pingLine", "PING", "ok",
        "已发 " + job.sent + " / 收 " + job.received +
        " · 丢包 " + (job.loss == null ? "—" : job.loss + "%") +
        " · 平均 RTT " + rtt + (job.running ? "" : " · 已结束"));
      if (!job.running) {
        if (T.pingTimer) clearInterval(T.pingTimer);
        T.pingTimer = null;
        T.pingJobId = null;
        T.pingWanted = false;
        stopPingFx(true);
        updateButtons();
        updateDockStatus();
      }
    }).catch(function (err) {
      if (T.pingJobId !== jobId) return;
      setJobLine("pingLine", "PING", "ret", "状态读取失败：" + err.message);
    });
  }

  /* ---------------- ping 光点演示动画 ---------------- *
   * 不再给 ping 路径点亮 ov: 箭头，而是在独立覆盖层上画一个主题色光点：
   * 光点沿 vis 实际绘制的边曲线（含 continuous 的弯曲）从源走到目的，
   * 全路径只有一个主光点 + 短拖尾，循环播放；任务结束清空并隐藏。
   * 几何每帧从 network.body.edges[id].edgeType.getPoint() 重新采样，
   * 所以拖动、缩放、平移后依然贴着链路。光点用预渲染径向渐变精灵
   * drawImage，不用逐帧 shadowBlur。
   */
  var FX_FRAME_MS = 33;
  var FX_SPEED = 0.28;          // DOM px/ms，缩放后仍按屏幕像素匀速
  var FX_SAMPLES = 18;          // 每条链路采样段数
  var FX_END_PAUSE_MS = 220;    // 循环到终点后的停顿
  var FX_TRAILS = [[8, 18, 0.42], [16, 22, 0.26], [28, 26, 0.14]];
  var fxSprite = null;
  var fxSpriteKey = "";
  var fxSpriteBuilds = 0;

  function invalidatePingFxSprite() {
    fxSprite = null;
    fxSpriteKey = "";
  }

  /* ping 演示配色：沿用 A 的青灰 / B 的蓝灰，但比初版更深、更饱和。
     主题 A：链路 #3F8FA0 / 光点 #2F9FB5；主题 B：链路 #4F7FC4 / 光点 #3D8CE0。 */
  function pingFxColors() {
    return theme === "a"
      ? { link: "#3F8FA0", dot: "#2F9FB5" }
      : { link: "#4F7FC4", dot: "#3D8CE0" };
  }

  function rgbaStr(c, a) {
    return "rgba(" + c[0] + "," + c[1] + "," + c[2] + "," + a + ")";
  }

  /* 光点精灵：中心亮色 → 本体色 → 逐渐透明，形成柔和辉光；
     不再画纯色实心核心，避免「一个死板的圆点」。 */
  function pingFxSprite(color) {
    var dpr = Math.min(2, window.devicePixelRatio || 1);
    var size = 48;
    var key = color + "|" + dpr + "|" + size;
    if (fxSprite && fxSpriteKey === key) return fxSprite;
    var rgb = parseRgb(color);
    var c = document.createElement("canvas");
    c.width = c.height = Math.round(size * dpr);
    var g = c.getContext("2d");
    g.scale(dpr, dpr);
    var half = size / 2;
    var grad = g.createRadialGradient(half, half, 0, half, half, half);
    grad.addColorStop(0, rgbaStr(mixColor(rgb, [255, 255, 255], 0.55), 1));
    grad.addColorStop(0.18, rgbaStr(mixColor(rgb, [255, 255, 255], 0.22), 0.95));
    grad.addColorStop(0.42, rgbaStr(rgb, 0.62));
    grad.addColorStop(0.72, rgbaStr(rgb, 0.2));
    grad.addColorStop(1, rgbaStr(rgb, 0));
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    fxSprite = c;
    fxSpriteKey = key;
    fxSpriteBuilds++;
    return c;
  }

  function hidePathOverlay() {
    var P = S.ping;
    P.active = false;
    P.path = [];
    P.pathNodes = {};
    P.pathLinks = {};
    P.shown = {};
    P.visible = {};
    P.pathInfo = null;
    S.path.last = null;
  }

  function stopPingFx(clearOverlay) {
    var P = S.ping;
    if (P.fx) {
      if (P.fx.raf) cancelAnimationFrame(P.fx.raf);
      P.fx = null;
    }
    var canvas = $("#pingFx");
    if (canvas) {
      canvas.classList.remove("is-active");
      var ctx = canvas.getContext("2d");
      if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
    if (clearOverlay) {
      hidePathOverlay();
      /* ping 结束就回到初始状态：光点、路径叠加、流量 hold 一起清掉，
         不让上一轮的颜色和数字挂在链路上。下一轮轮询会重新建立真实增量。 */
      resetRatesHold();
      S.ratesByLink = {};
      S.nodeRates = {};
      S.rates = [];
      if (nodes && edges) recompute(true);
      updateStats();
      updateOpenPanels();
    }
  }

  function startPingFx(result) {
    /* 先清理上一轮：即使新 path 不合法，也不会留下旧光点 */
    stopPingFx(true);
    var path = (result && result.path) || [];
    if (path.length < 2) return false;
    var links = [];
    for (var i = 0; i < path.length - 1; i++) {
      var link = linkBetween(path[i], path[i + 1]);
      if (link) links.push({ id: link.id, from: path[i], to: path[i + 1] });
    }
    if (!links.length || !network) {
      recompute(true);
      return false;
    }
    var pathNodes = {};
    var pathLinks = {};
    path.forEach(function (id) { pathNodes[id] = true; });
    links.forEach(function (l) { pathLinks[l.id] = true; });

    S.ping.path = path.slice();
    S.ping.pathNodes = pathNodes;
    S.ping.pathLinks = pathLinks;
    S.ping.pathInfo = result;
    S.ping.fx = {
      nodes: path.slice(),
      links: links,
      started: (window.performance && performance.now
        ? performance.now() : Date.now()),
      lastNow: 0,
      lastPaint: 0,
      raf: 0,
      /* 探针字段 */
      principalCount: 0,
      trailCount: 0,
      paintedFrames: 0,
      dotDistance: 0,
      dotDom: null,
      linkSpanIndex: -1,
      themeColor: "",
      coreColor: "",
      totalLen: 0,
      spanCount: 0,
      fallbacks: 0
    };
    var canvas = $("#pingFx");
    if (canvas) canvas.classList.add("is-active");
    recompute(true);
    fxFrame();
    return true;
  }

  /* 把一条物理链路按 vis 实际绘制的曲线采样成 DOM 坐标点。
     返回 null 表示连端点都拿不到。 */
  function sampleEdgeCurve(link) {
    var meta = LINK_BY_ID[link.id];
    /* vis 的 from/to 固定按物理链路 a→b；ping 方向可能相反，采样时翻转 t */
    var reverse = !!(meta && link.from !== meta.a);
    var et = null;
    try {
      var inst = network.body && network.body.edges && network.body.edges[link.id];
      et = inst && inst.edgeType;
    } catch (err) { et = null; }

    var raw = [];
    var fallback = false;
    if (et && typeof et.getPoint === "function") {
      var via = null;
      try { if (typeof et.getViaNode === "function") via = et.getViaNode(); }
      catch (err) { via = null; }
      for (var i = 0; i <= FX_SAMPLES; i++) {
        var t = reverse ? 1 - i / FX_SAMPLES : i / FX_SAMPLES;
        var p = null;
        try { p = et.getPoint(t, via); } catch (err) { p = null; }
        if (p && isFinite(p.x) && isFinite(p.y)) raw.push(p);
      }
    }
    if (raw.length < 2) {
      /* 重建瞬间 / 内部结构缺失：退回端点直线，不能抛错 */
      fallback = true;
      var a = et && et.fromPoint;
      var b = et && et.toPoint;
      if (!(a && b && isFinite(a.x) && isFinite(b.x))) {
        try {
          var pos = network.getPositions([link.from, link.to]);
          a = pos[link.from];
          b = pos[link.to];
        } catch (err) { a = b = null; }
      }
      if (!a || !b) return null;
      raw = reverse ? [b, a] : [a, b];
    }

    var out = [];
    for (var j = 0; j < raw.length; j++) {
      try { out.push(network.canvasToDOM(raw[j])); }
      catch (err) { return null; }
    }
    return { fallback: fallback, pts: out };
  }

  /* 把各链路曲线按 ping 顺序拼成一条 DOM 折线，并记录每条链路在
     总弧长上的区间（探针和定位都用它）。链路之间穿过中间节点中心，
     避免光点在两个节点边缘之间瞬移。 */
  function buildPingGeometry(fx) {
    var pts = [];
    var spans = [];
    var total = 0;
    var fallbacks = 0;
    var nodeDom = {};
    try {
      var pos = network.getPositions(fx.nodes);
      fx.nodes.forEach(function (id) {
        if (pos[id]) nodeDom[id] = network.canvasToDOM(pos[id]);
      });
    } catch (err) { nodeDom = {}; }

    function push(p) {
      if (!p || !isFinite(p.x) || !isFinite(p.y)) return;
      var last = pts.length ? pts[pts.length - 1] : null;
      if (last) {
        var d = Math.sqrt((p.x - last.x) * (p.x - last.x) +
                          (p.y - last.y) * (p.y - last.y));
        if (d < 0.5) return;
        total += d;
      }
      pts.push({ x: p.x, y: p.y });
    }

    fx.links.forEach(function (link, i) {
      if (i > 0 && nodeDom[link.from]) push(nodeDom[link.from]);
      var start = total;
      var sampled = sampleEdgeCurve(link);
      if (!sampled) { fallbacks++; return; }
      if (sampled.fallback) fallbacks++;
      sampled.pts.forEach(push);
      spans.push({
        id: link.id, from: link.from, to: link.to,
        start: start, end: total
      });
    });

    var cum = [0];
    for (var i = 1; i < pts.length; i++) {
      cum.push(cum[i - 1] + Math.sqrt(
        (pts[i].x - pts[i - 1].x) * (pts[i].x - pts[i - 1].x) +
        (pts[i].y - pts[i - 1].y) * (pts[i].y - pts[i - 1].y)));
    }
    return { pts: pts, cum: cum, totalLen: total, spans: spans, fallbacks: fallbacks };
  }

  function pointAtDistance(geom, d) {
    if (!geom || geom.pts.length < 2) return null;
    d = Math.max(0, Math.min(geom.totalLen, d));
    var lo = 0;
    var hi = geom.cum.length - 1;
    while (lo + 1 < hi) {
      var mid = (lo + hi) >> 1;
      if (geom.cum[mid] <= d) lo = mid; else hi = mid;
    }
    var seg = geom.cum[hi] - geom.cum[lo];
    var t = seg > 1e-6 ? (d - geom.cum[lo]) / seg : 0;
    var a = geom.pts[lo];
    var b = geom.pts[hi];
    return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t };
  }

  function spanIndexAt(spans, d) {
    for (var i = spans.length - 1; i >= 0; i--) {
      if (d >= spans[i].start) return i;
    }
    return spans.length ? 0 : -1;
  }

  function fxFrame() {
    var fx = S.ping.fx;
    if (!fx) return;
    var canvas = $("#pingFx");
    var stage = $("#stage");
    if (!canvas || !stage || !network) {
      fx.raf = requestAnimationFrame(fxFrame);
      return;
    }
    var now = (window.performance && performance.now
      ? performance.now() : Date.now());
    fx.raf = requestAnimationFrame(fxFrame);
    var dt = fx.lastNow ? now - fx.lastNow : 0;
    fx.lastNow = now;
    /* 卡顿或切后台回来：把多出来的时间从相位里扣掉，光点不会瞬移 */
    if (dt > 250) fx.started += dt;
    if (now - fx.lastPaint < FX_FRAME_MS) return;
    fx.lastPaint = now;
    if (document.hidden) return;

    var w = stage.clientWidth;
    var h = stage.clientHeight;
    if (!w || !h) return;
    var dpr = Math.min(2, window.devicePixelRatio || 1);
    var pw = Math.round(w * dpr);
    var ph = Math.round(h * dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    var ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    var geom = buildPingGeometry(fx);
    fx.totalLen = geom.totalLen;
    fx.spanCount = geom.spans.length;
    fx.fallbacks = geom.fallbacks;
    if (!geom.pts || geom.pts.length < 2 || geom.totalLen < 2) {
      fx.principalCount = 0;
      fx.trailCount = 0;
      fx.dotDom = null;
      return;
    }

    var themeColor = pingFxColors().dot;
    var sprite = pingFxSprite(themeColor);
    fx.themeColor = themeColor;
    fx.coreColor = rgbStr(mixColor(parseRgb(themeColor), [255, 255, 255], 0.55));

    var total = geom.totalLen;
    var dist;
    var fade;
    if (REDUCE_MOTION) {
      /* 减少动态：不循环移动，只在目的端停一个点，路径强调仍然保留 */
      dist = total;
      fade = 1;
    } else {
      var travel = Math.max(900, total / FX_SPEED);
      var cycle = travel + FX_END_PAUSE_MS;
      var phase = (now - fx.started) % cycle;
      if (phase < 0) phase += cycle;
      if (phase >= travel) {
        fx.principalCount = 0;
        fx.trailCount = 0;
        fx.dotDom = null;
        fx.linkSpanIndex = -1;
        return;
      }
      dist = phase / travel * total;
      var fin = Math.max(1, Math.min(48, total * 0.25));
      var fout = Math.max(1, Math.min(64, total * 0.25));
      fade = Math.min(1, dist / fin, (total - dist) / fout);
      if (fade <= 0.02) {
        fx.principalCount = 0;
        fx.trailCount = 0;
        fx.dotDom = null;
        return;
      }
    }

    /* 拖尾：同一弧长路径上光点后方的几个点，先画拖尾再画主点，
       视觉上仍是一个光点在跑。 */
    var trailCount = 0;
    if (!REDUCE_MOTION) {
      FX_TRAILS.forEach(function (cfg) {
        var d = dist - cfg[0];
        if (d <= 0 || cfg[0] > total * 0.35) return;
        var p = pointAtDistance(geom, d);
        if (!p) return;
        var r = cfg[1] / 2;
        ctx.globalAlpha = fade * cfg[2];
        ctx.drawImage(sprite, p.x - r, p.y - r, cfg[1], cfg[1]);
        trailCount++;
      });
    }

    var g = pointAtDistance(geom, dist);
    if (!g) return;
    /* 主光点：只用带辉光的渐变精灵，不画纯色实心圆 */
    ctx.globalAlpha = fade;
    ctx.drawImage(sprite, g.x - 20, g.y - 20, 40, 40);
    ctx.globalAlpha = 1;

    fx.dotDistance = dist;
    fx.dotDom = { x: g.x, y: g.y };
    fx.linkSpanIndex = spanIndexAt(geom.spans, dist);
    fx.principalCount = 1;
    fx.trailCount = trailCount;
    fx.paintedFrames++;
  }

  /* ---------------- 路径叠加层 ---------------- */
  function setPathState(result, showAll) {
    /* ping 动画进行中不允许点亮 ov: 箭头（保持「ping 时无箭头」）；
       只记下结果，结束 ping 后用户可重新计算。 */
    if (S.ping.fx) {
      S.path.last = result;
      return;
    }
    var P = S.ping;
    var path = result.path || [];
    P.path = path;
    P.pathNodes = {};
    P.pathLinks = {};
    path.forEach(function (id) { P.pathNodes[id] = true; });
    for (var i = 0; i < path.length - 1; i++) {
      var l = linkBetween(path[i], path[i + 1]);
      if (l) P.pathLinks[l.id] = true;
    }
    P.active = path.length >= 2;
    P.pathInfo = result;
    if (showAll) {
      P.shown = {};
      /* T16R：静态路径只用琥珀色表达，不再点亮 `ov:` 去/回程箭头；
         双向复选框只影响 /api/path/apply|clear 的请求体。 */
      P.visible = {};
      P.phase = "done";
      path.forEach(function (id) { P.shown[id] = true; });
    }
    recompute(true);
  }

  function showStaticPath(result) {
    S.path.last = result;
    setPathState(result, true);
  }

  function ensurePingPath() {
    var P = S.ping;
    var applied = S.path.applied;
    /* 只有已经 apply 的路径才是真实数据面路径；ping 动画必须跟它一致，
       而不是固定用 BFS。未 apply 时数据面仍由控制器最短转发，用 BFS。 */
    var mode = "bfs";
    if (applied && applied.src === P.src && applied.dst === P.dst &&
        (applied.mode === "dfs" || applied.mode === "bfs")) {
      mode = applied.mode;
    }
    var token = ++P.pathToken;
    return requestPath(P.src, P.dst, mode).then(function (result) {
      if (token !== P.pathToken) return null;
      if (!result.path || result.path.length < 2) throw new Error("路径为空");
      result.pingMode = mode;
      return result;
    });
  }

  /* ---------------- 单次 ping ---------------- */
  function startPingOnce() {
    var T = S.test;
    var P = S.ping;
    stopJob("ping", true);
    var runToken = T.pingRunToken;
    var src = P.src;
    var dst = P.dst;
    var count = Math.max(1, Math.min(100, Math.floor(T.count) || 1));
    // 代理侧超时 60s，预计耗时超过 55s 时先收敛包数，避免必然的 504
    var maxCount = Math.max(1, Math.floor(55 / Math.max(0.2, T.interval)));
    if (count > maxCount) {
      addTerm("TEST", "ret", "间隔 " + T.interval + " s 下最多 " + maxCount +
        " 包（预计 ≤55s），本次按 " + maxCount + " 包发送");
      count = maxCount;
    }
    updateTermTitle();
    addTerm("PING", "", "单次 ping：" + src + " → " + dst +
      " · " + count + " 包 × " + T.size + " B · 间隔 " + T.interval + " s");
    ensurePathFresh().then(function () {
      return ensurePingPath();
    }).then(function (result) {
      if (!result || runToken !== T.pingRunToken) return null;
      startPingFx(result);
      setPathResult(pathMetricsText(result));
      kickFlowPoll();
      return postJSON("/api/ping", {
        src: src, dst: dst, count: count,
        size: T.size, interval: T.interval
      }, Math.max(65000, Math.round(count * T.interval * 1000) + 15000));
    }).then(function (reply) {
      if (!reply || runToken !== T.pingRunToken) return;
      stopPingFx(true);
      var rtt = reply.rtt_avg_ms == null ? "—" : Number(reply.rtt_avg_ms).toFixed(2) + " ms";
      addTerm("PING", "ok", "真实结果 · 已发 " + reply.sent + " / 收 " +
        reply.received + " · 丢包 " + (reply.loss == null ? "—" : reply.loss + "%") +
        " · 平均 RTT " + rtt);
      setJobLine("pingLine", "PING", "ok",
        "单次 · 已发 " + reply.sent + " / 收 " + reply.received +
        " · 丢包 " + (reply.loss == null ? "—" : reply.loss + "%") +
        " · RTT " + rtt);
      kickFlowPoll();
    }).catch(function (err) {
      if (runToken !== T.pingRunToken) return;
      stopPingFx(true);
      addTerm("ERR", "ret", "单次 ping 失败：" + err.message);
      setJobLine("pingLine", "PING", "ret", "失败：" + err.message);
    });
  }

  /* ---------------- 持续 ping ---------------- */
  function startContinuousPing() {
    var T = S.test;
    var P = S.ping;
    stopJob("ping", true);
    var runToken = T.pingRunToken;
    var src = P.src;
    var dst = P.dst;
    T.pingWanted = true;
    updateTermTitle();
    addTerm("PING", "", "持续 ping：" + src + " → " + dst +
      " · " + T.size + " B · 间隔 " + T.interval + " s");
    ensurePathFresh().then(function () {
      return ensurePingPath();
    }).then(function (result) {
      if (!result || runToken !== T.pingRunToken) return null;
      startPingFx(result);
      setPathResult(pathMetricsText(result));
      kickFlowPoll();
      return postJSON("/api/ping/start", {
        src: src, dst: dst, size: T.size, interval: T.interval
      }, 6000);
    }).then(function (job) {
      if (!job) return;
      if (!job.job_id) throw new Error("代理没有返回 job_id");
      if (runToken !== T.pingRunToken || !T.pingWanted) {
        fetch("/api/ping/" + job.job_id, { method: "DELETE" }).catch(function () {});
        if (runToken === T.pingRunToken) stopPingFx(true);
        return;
      }
      T.pingJobId = job.job_id;
      addTerm("PING", "ok", "持续 ping 已启动：" + (job.command || job.job_id));
      setJobLine("pingLine", "PING", "ok", "持续 ping 启动中…");
      pollPingJob();
      T.pingTimer = setInterval(pollPingJob, 1000);
      updateButtons();
      updateDockStatus();
    }).catch(function (err) {
      if (runToken !== T.pingRunToken) return;
      T.pingWanted = false;
      stopPingFx(true);
      addTerm("ERR", "ret", "启动持续 ping 失败：" + err.message);
      setJobLine("pingLine", "PING", "ret", "失败：" + err.message);
      updateButtons();
    });
  }

  /* ---------------- PingAll ---------------- */
  function pollPingAllJob() {
    var T = S.test;
    var jobId = T.pingAllJobId;
    if (!jobId) return;
    fetchJSON("/api/pingall/" + jobId, 4000).then(function (job) {
      if (T.pingAllJobId !== jobId) return;
      var total = job.total || 0;
      var done = job.completed == null ? 0 : job.completed;
      setJobLine("pingAllLine", "ALL", "ok",
        done + "/" + total + " 对 · 第 " + (job.rounds || 0) + " 轮" +
        " · 收/发 " + (job.received || 0) + "/" + (job.sent || 0) +
        " · 丢包 " + (job.loss == null ? "—" : job.loss + "%") +
        (job.running ? "" : " · 已结束"));
      if (!job.running) {
        if (T.pingAllTimer) clearInterval(T.pingAllTimer);
        T.pingAllTimer = null;
        T.pingAllJobId = null;
        updateButtons();
        updateDockStatus();
      }
    }).catch(function (err) {
      if (T.pingAllJobId !== jobId) return;
      setJobLine("pingAllLine", "ALL", "ret", "状态读取失败：" + err.message);
    });
  }

  function startPingAll() {
    var T = S.test;
    stopJob("pingall", true);
    stopJob("ping", true);
    addTerm("ALL", "", "PingAll：" + S.test.count + " 包 · 时长 " +
      T.duration + " s · 4 对并发");
    postJSON("/api/pingall", {
      count: Math.max(1, Math.min(20, Math.floor(T.count) || 1)),
      size: T.size,
      interval: T.interval,
      duration: T.duration,
      parallel: 4
    }, 8000).then(function (job) {
      if (!job || !job.job_id) throw new Error("代理没有返回 job_id");
      T.pingAllJobId = job.job_id;
      addTerm("ALL", "ok", "PingAll 已启动：" + job.job_id);
      setJobLine("pingAllLine", "ALL", "ok", "启动中…");
      pollPingAllJob();
      T.pingAllTimer = setInterval(pollPingAllJob, 1000);
      kickFlowPoll();
      updateButtons();
      updateDockStatus();
    }).catch(function (err) {
      addTerm("ERR", "ret", "启动 PingAll 失败：" + err.message);
      setJobLine("pingAllLine", "ALL", "ret", "失败：" + err.message);
    });
  }

  /* ---------------- UDP 单向 ---------------- */
  function pollUdpJob() {
    var T = S.test;
    var jobId = T.udpJobId;
    if (!jobId) return;
    fetchJSON("/api/udp/" + jobId, 4000).then(function (job) {
      if (T.udpJobId !== jobId) return;
      setJobLine("udpLine", "UDP", "ok",
        "已发 " + (job.sent || 0) + "/" + (job.count || 0) +
        " · " + (job.size || T.size) + " B · 已用 " + (job.elapsed_s || 0) +
        " s" + (job.error ? " · 错误 " + job.error : "") +
        (job.running ? "" : " · 已结束"));
      if (!job.running) {
        if (T.udpTimer) clearInterval(T.udpTimer);
        T.udpTimer = null;
        T.udpJobId = null;
        updateButtons();
        updateDockStatus();
      }
    }).catch(function (err) {
      if (T.udpJobId !== jobId) return;
      setJobLine("udpLine", "UDP", "ret", "状态读取失败：" + err.message);
    });
  }

  function startUdp() {
    var T = S.test;
    stopJob("udp", true);
    stopJob("ping", true);
    var count = Math.max(1, Math.round(T.duration / Math.max(0.2, T.interval)));
    addTerm("UDP", "", "UDP 单向：" + S.ping.src + " → " + S.ping.dst +
      " · " + count + " 包 × " + T.size + " B · 间隔 " + T.interval + " s");
    ensurePathFresh().then(function () {
      return postJSON("/api/udp/start", {
        src: S.ping.src, dst: S.ping.dst,
        count: count, size: T.size, interval: T.interval
      }, 8000);
    }).then(function (job) {
      if (!job || !job.job_id) throw new Error("代理没有返回 job_id");
      T.udpJobId = job.job_id;
      addTerm("UDP", "ok", "UDP 任务已启动：" + job.job_id);
      setJobLine("udpLine", "UDP", "ok", "启动中…");
      pollUdpJob();
      T.udpTimer = setInterval(pollUdpJob, 1000);
      kickFlowPoll();
      updateButtons();
      updateDockStatus();
    }).catch(function (err) {
      addTerm("ERR", "ret", "启动 UDP 失败：" + err.message);
      setJobLine("udpLine", "UDP", "ret", "失败：" + err.message);
    });
  }

  /* ---------------- 路径计算 / 应用 / 清除 ---------------- */
  function pathEl() { return $("#pathResult"); }

  function setPathResult(text, isError) {
    var el = pathEl();
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("is-error", !!isError);
  }

  function pathMetricsText(result) {
    var bits = [];
    if (result.path) bits.push(result.path.join(" → "));
    bits.push("跳数 " + (result.hops == null ? "—" : result.hops));
    bits.push("访问节点 " + (result.visited_nodes_count == null ? "—" : result.visited_nodes_count));
    if (result.paths_enumerated != null) {
      bits.push("枚举路径 " + result.paths_enumerated);
    }
    bits.push("耗时 " + fmtMs(result.elapsed_ms));
    if (result.completed === false) {
      bits.push("已提前停止（" + (result.stop_reason || "预算") + "）");
    }
    return bits.join(" · ");
  }

  function fmtMs(ms) {
    if (ms == null || !isFinite(ms)) return "—";
    if (ms < 0.01) return "<0.01 ms";
    if (ms < 10) return ms.toFixed(2) + " ms";
    return Math.round(ms) + " ms";
  }

  function computePath() {
    var src = S.ping.src;
    var dst = S.ping.dst;
    var mode = S.path.mode;
    if (!src || !dst || src === dst) {
      setPathResult("请选择两个不同的主机。", true);
      return;
    }
    setPathResult("计算中…");
    requestPath(src, dst, mode)
      .then(function (result) {
        showStaticPath(result);
        setPathResult(pathMetricsText(result));
        addTerm("PATH", "ok", (mode === "dfs" ? "DFS 最长" : "BFS 最短") +
          " 路径：" + result.path.join(" → "));
        addTerm("PATH", "", "访问节点 " + result.visited_nodes_count +
          (result.paths_enumerated == null ? "" : " · 枚举路径 " + result.paths_enumerated) +
          " · 耗时 " + fmtMs(result.elapsed_ms) +
          (result.completed === false ? " · 已提前停止（" + (result.stop_reason || "预算") + "）" : ""));
      })
      .catch(function (err) {
        setPathResult("计算失败：" + err.message, true);
        addTerm("ERR", "ret", "路径计算失败：" + err.message);
      });
  }

  function applyPath() {
    var src = S.ping.src;
    var dst = S.ping.dst;
    var body = {
      src: src, dst: dst, mode: S.path.mode,
      bidirectional: S.path.bidirectional
    };
    setPathResult("正在下发流表…");
    addTerm("APPLY", "", "应用路径：" + src + " → " + dst +
      " · " + S.path.mode + (S.path.bidirectional ? " · 含反向" : ""));
    postJSON("/api/path/apply", body, 20000).then(function (result) {
      var text = "已下发 " + result.flows_installed + " 条流";
      if (result.partial) text += "（部分失败）";
      if (result.errors && result.errors.length) {
        text += " · 错误 " + result.errors.length;
      }
      setPathResult(text + " · " + pathMetricsText({
        path: result.path, hops: result.hops,
        visited_nodes_count: result.search && result.search.visited_nodes_count,
        paths_enumerated: result.search && result.search.paths_enumerated,
        elapsed_ms: result.search && result.search.elapsed_ms,
        completed: result.search && result.search.completed,
        stop_reason: result.search && result.search.stop_reason
      }), !result.ok);
      addTerm("APPLY", result.ok ? "ok" : "ret", text +
        (result.errors && result.errors.length ? "：" +
          result.errors.map(function (e) { return e.dpid + " " + e.message; }).join("；") : ""));
      showStaticPath({
        path: result.path, src: result.src.name, dst: result.dst.name,
        hops: result.hops, sw_path: result.sw_path
      });
      S.path.applied = {
        src: result.src.name, dst: result.dst.name,
        mode: result.mode, bidirectional: result.bidirectional,
        at: Date.now()
      };
      S.path.appliedAt = Date.now();
      pollFlows();
    }).catch(function (err) {
      setPathResult("应用失败：" + err.message, true);
      addTerm("ERR", "ret", "应用路径失败：" + err.message);
    });
  }

  function clearPath() {
    var src = S.ping.src;
    var dst = S.ping.dst;
    if (!src || !dst || src === dst) {
      setPathResult("请选择两个不同的主机。", true);
      return;
    }
    addTerm("CLEAR", "", "清除路径：" + src + " ⇄ " + dst);
    postJSON("/api/path/clear", {
      src: src, dst: dst, bidirectional: S.path.bidirectional
    }, 15000).then(function (result) {
      var text = "已删除 " + result.delete_requests + " 条路径流";
      setPathResult(text);
      addTerm("CLEAR", "ok", text + "（cookie 0xD20D + eth_dst）");
      S.path.applied = null;
      S.path.appliedAt = 0;
      /* 静态琥珀层属于「已计算/已应用的路径」，清除后必须一起消失 */
      if (!S.ping.fx) {
        hidePathOverlay();
        if (nodes && edges) recompute(true);
      }
      pollFlows();
    }).catch(function (err) {
      setPathResult("清除失败：" + err.message, true);
      addTerm("ERR", "ret", "清除路径失败：" + err.message);
    });
  }

  function ensurePathFresh() {
    var applied = S.path.applied;
    if (!applied) return Promise.resolve();
    if (Date.now() - applied.at < 20000) return Promise.resolve();
    addTerm("PATH", "", "路径流闲置超过 20s，开始在测试前自动重新下发（含反向）");
    return postJSON("/api/path/apply", {
      src: applied.src, dst: applied.dst, mode: applied.mode,
      bidirectional: applied.bidirectional
    }, 15000).then(function () {
      applied.at = Date.now();
    }).catch(function (err) {
      addTerm("ERR", "ret", "自动重新下发路径失败：" + err.message);
    });
  }

  /* ------------------------------------------------------------------ *
   * 控制坞：状态条 / 按钮可用性 / 事件绑定
   * ------------------------------------------------------------------ */
  var AGENT_ONLINE = null;
  var SPEC_NAME = "";

  function setDs(id, state, text) {
    var el = $("#" + id);
    if (!el) return;
    el.className = "ds" + (state ? " is-" + state : "");
    var dot = el.querySelector("i");
    if (!dot) {
      dot = document.createElement("i");
      el.insertBefore(dot, el.firstChild);
    }
    var label = null;
    for (var i = 0; i < el.childNodes.length; i++) {
      if (el.childNodes[i].nodeType === 3) { label = el.childNodes[i]; break; }
    }
    if (!label) {
      label = document.createTextNode("");
      el.appendChild(label);
    }
    if (label.nodeValue !== text) label.nodeValue = text;
  }

  function updateDockStatus() {
    var T = S.test;
    setDs("dsRyu", RYU_ONLINE === true ? "on" : (RYU_ONLINE === false ? "off" : ""),
      "Ryu" + (RYU_ONLINE === true ? " 在线" : RYU_ONLINE === false ? " 离线" : " …"));
    setDs("dsAgent", AGENT_ONLINE === true ? "on" : (AGENT_ONLINE === false ? "off" : ""),
      "Agent" + (AGENT_ONLINE === true ? " 在线" : AGENT_ONLINE === false ? " 离线" : " …"));
    var specEl = $("#dsSpec");
    if (specEl) {
      var specText = "spec " + (SPEC_NAME || "—");
      if (specEl.className !== "ds" || specEl.textContent !== specText) {
        specEl.className = "ds";
        specEl.textContent = specText;
      }
    }
    var jobs = [];
    if (T.pingJobId) jobs.push("持续 Ping");
    if (T.pingAllJobId) jobs.push("PingAll");
    if (T.udpJobId) jobs.push("UDP");
    if (!jobs.length && S.path.applied) jobs.push("路径已下发");
    setDs("dsJobs", jobs.length ? "busy" : "", jobs.length ? jobs.join(" + ") : "空闲");
  }

  function updateButtons() {
    var T = S.test;
    function dis(id, off) {
      var el = $("#" + id);
      if (el) el.disabled = !!off;
    }
    dis("pingStop", !T.pingJobId);
    dis("pingAllStop", !T.pingAllJobId);
    dis("udpStop", !T.udpJobId);
    dis("pingOnce", !!T.pingAllJobId || !!T.udpJobId);
    dis("pingStart", !!T.pingAllJobId || !!T.udpJobId);
  }

  var SIZE_UNIT_KEY = "sdnviz.test.sizeUnit";
  var SIZE_LIMITS = {
    b: { min: 8, max: 65000, step: 1 },
    kb: { min: 0.008, max: 63.477, step: 0.001 }
  };

  function sizeUnit() {
    var el = $("#testSizeUnit");
    return el && el.value === "kb" ? "kb" : "b";
  }

  function sizeUnitFactor(unit) { return unit === "kb" ? 1024 : 1; }

  function applySizeUnitBounds(unit) {
    var el = $("#testSize");
    var lim = SIZE_LIMITS[unit] || SIZE_LIMITS.b;
    if (!el) return;
    el.min = lim.min;
    el.max = lim.max;
    el.step = lim.step;
    el.title = unit === "kb"
      ? "0.008–63.477 KB（1 KB = 1024 B）"
      : "8–65000 B";
  }

  function formatSizeForUnit(bytes, unit) {
    if (unit !== "kb") return String(Math.round(bytes));
    return String(Math.round((bytes / 1024) * 1000) / 1000);
  }

  function readTestInputs() {
    var T = S.test;
    var sizeEl = $("#testSize");
    var countEl = $("#testCount");
    var intEl = $("#testInterval");
    var durEl = $("#testDuration");
    var unit = sizeUnit();
    var size = Number(sizeEl && sizeEl.value) * sizeUnitFactor(unit);
    var count = Number(countEl && countEl.value);
    var interval = Number(intEl && intEl.value);
    var duration = Number(durEl && durEl.value);
    T.size = isFinite(size) ? Math.max(8, Math.min(65000, Math.round(size))) : T.size;
    T.count = isFinite(count) ? Math.max(1, Math.min(100, Math.round(count))) : T.count;
    T.interval = isFinite(interval) ? Math.max(0.2, Math.min(10, interval)) : T.interval;
    T.duration = isFinite(duration) ? Math.max(1, Math.min(60, Math.round(duration))) : T.duration;
    if (sizeEl) {
      var shown = formatSizeForUnit(T.size, unit);
      if (shown !== sizeEl.value) sizeEl.value = shown;
    }
    if (countEl && String(T.count) !== countEl.value) countEl.value = T.count;
    if (intEl && String(T.interval) !== intEl.value) intEl.value = T.interval;
    if (durEl && String(T.duration) !== durEl.value) durEl.value = T.duration;
    return T;
  }

  function bindDock() {
    var T = S.test;

    if (HOSTS.length) updateHostSelects();

    /* 载荷单位：B / KB；切换时只换算显示，不改变实际字节数 */
    var unitSel = $("#testSizeUnit");
    var sizeEl = $("#testSize");
    var savedUnit = localStorage.getItem(SIZE_UNIT_KEY) === "kb" ? "kb" : "b";
    var lastUnit = savedUnit;
    if (unitSel) unitSel.value = savedUnit;
    applySizeUnitBounds(savedUnit);
    if (sizeEl && savedUnit === "kb") {
      sizeEl.value = formatSizeForUnit(T.size, savedUnit);
    }
    if (unitSel) {
      unitSel.addEventListener("change", function () {
        var newUnit = sizeUnit();
        var raw = Number(sizeEl && sizeEl.value);
        var bytes = isFinite(raw) ? raw * sizeUnitFactor(lastUnit) : T.size;
        bytes = Math.max(8, Math.min(65000, Math.round(bytes)));
        applySizeUnitBounds(newUnit);
        if (sizeEl) sizeEl.value = formatSizeForUnit(bytes, newUnit);
        lastUnit = newUnit;
        localStorage.setItem(SIZE_UNIT_KEY, newUnit);
        readTestInputs();
        addTerm("TEST", "", "载荷单位已切换为 " + newUnit.toUpperCase() +
          "（实际 " + T.size + " B）");
      });
    }
    readTestInputs();

    ["testSize", "testCount", "testInterval", "testDuration"].forEach(function (id) {
      var el = $("#" + id);
      if (!el) return;
      el.addEventListener("change", function () {
        var before = {
          size: T.size, interval: T.interval, duration: T.duration
        };
        readTestInputs();
        var sizeChanged = before.size !== T.size;
        var intervalChanged = before.interval !== T.interval;
        var durationChanged = before.duration !== T.duration;
        if (!sizeChanged && !intervalChanged && !durationChanged) return;
        addTerm("TEST", "", "参数已更新：载荷 " + T.size + " B · 包数 " + T.count +
          " · 间隔 " + T.interval + " s · 时长 " + T.duration + " s");
        if (T.pingJobId && (sizeChanged || intervalChanged)) {
          addTerm("TEST", "", "持续 Ping 按新参数重启");
          startContinuousPing();
        } else if (T.udpJobId && (sizeChanged || intervalChanged || durationChanged)) {
          addTerm("TEST", "", "UDP 任务按新参数重启");
          startUdp();
        }
      });
    });

    var once = $("#pingOnce");
    if (once) once.addEventListener("click", startPingOnce);
    var cont = $("#pingStart");
    if (cont) cont.addEventListener("click", startContinuousPing);
    var pstop = $("#pingStop");
    if (pstop) pstop.addEventListener("click", function () { stopJob("ping"); });
    var all = $("#pingAll");
    if (all) all.addEventListener("click", startPingAll);
    var allStop = $("#pingAllStop");
    if (allStop) allStop.addEventListener("click", function () { stopJob("pingall"); });
    var udp = $("#udpStart");
    if (udp) udp.addEventListener("click", startUdp);
    var udpStop = $("#udpStop");
    if (udpStop) udpStop.addEventListener("click", function () { stopJob("udp"); });

    var pMode = $("#pathMode");
    if (pMode) pMode.addEventListener("change", function () {
      S.path.mode = pMode.value === "dfs" ? "dfs" : "bfs";
    });
    var pBidi = $("#pathBidi");
    if (pBidi) pBidi.addEventListener("change", function () {
      S.path.bidirectional = !!pBidi.checked;
      /* 只影响下一次 apply/clear 的请求体；静态琥珀层不随它变化 */
    });
    var pCompute = $("#pathCompute");
    if (pCompute) pCompute.addEventListener("click", computePath);
    var pApply = $("#pathApply");
    if (pApply) pApply.addEventListener("click", applyPath);
    var pClear = $("#pathClear");
    if (pClear) pClear.addEventListener("click", clearPath);

    var lReset = $("#layoutReset");
    if (lReset) lReset.addEventListener("click", function () { resetLayout(); });
  }

  /* ------------------------------------------------------------------ *
   * 终端
   * ------------------------------------------------------------------ */
  function clockText() {
    var d = new Date();
    function p(n, w) { return String(n).padStart(w || 2, "0"); }
    return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds()) + "." + p(d.getMilliseconds(), 3);
  }

  function clockShort() {
    var d = new Date();
    function p(n) { return String(n).padStart(2, "0"); }
    return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
  }

  function addTerm(tag, cls, text) {
    var body = $("#termBody");
    var line = document.createElement("div");
    line.className = "term-line";
    line.innerHTML =
      '<span class="t-time">' + clockText() + '</span>' +
      '<span class="t-tag ' + (cls || "") + '">' + tag + '</span>' +
      '<span class="t-text"></span>';
    line.lastChild.textContent = text;
    body.appendChild(line);
    body.scrollTop = body.scrollHeight;
    markTermDot();
    // 终端最多保留 TERM_MAX_LINES 行，长时间运行也不会无限增长
    while (body.childElementCount > TERM_MAX_LINES) {
      body.removeChild(body.firstElementChild);
    }
  }

  function clearTerminal() {
    $("#termBody").innerHTML = "";
  }

  function updateTermTitle() {
    $("#termTitle").textContent = "转发终端 · " + S.ping.src + " → " + S.ping.dst;
  }

  /* 顶部状态文案（编辑模式退出时复位） */
  function resetChromeText() {
    setText("#modeChipText", "实时流量 · 每 2s 轮询");
    setText("#modeNote", "流表 byte_count 增量计算链路速率；测试任务运行期间自动切到 300ms 快轮询。");
  }

  /* 测试端点 */
  function onEndpointChange(ev) {
    var src = $("#pingSrc").value;
    var dst = $("#pingDst").value;
    if (src === dst) {
      var other = HOSTS.filter(function (h) { return h !== src; })[0];
      if (ev && ev.target && ev.target.id === "pingSrc") {
        dst = other;
        $("#pingDst").value = other;
      } else {
        src = other;
        $("#pingSrc").value = other;
      }
    }
    S.ping.src = src;
    S.ping.dst = dst;
    updateTermTitle();
    // 只更新端点：不自动 ping，也不打断正在运行的任务
  }

  $("#pingSrc").addEventListener("change", onEndpointChange);
  $("#pingDst").addEventListener("change", onEndpointChange);
  /* ------------------------------------------------------------------ *
   * 节点检查器 + 流表
   * ------------------------------------------------------------------ */
  function parseDpid(id) {
    var node = NODE_BY_ID[id];
    return node && node.raw ? node.raw.dpid : null;
  }

  function isDiscoveryMatch(match) {
    if (!match) return false;
    var ethType = match.eth_type !== undefined ? match.eth_type : match.dl_type;
    if (Number(ethType) === 0x88cc) return true;
    var dst = String(match.dl_dst || match.eth_dst || "").toLowerCase();
    return dst === "01:80:c2:00:00:0e";
  }

  function requestJSON(url, options, ms) {
    var ctrl = new AbortController();
    var timer = setTimeout(function () { ctrl.abort(); }, ms || 6000);
    var opts = Object.assign({ cache: "no-store", signal: ctrl.signal }, options || {});
    return fetch(url, opts)
      .then(function (response) {
        return response.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
          if (!response.ok) {
            var message = data && (data.message || data.error);
            throw new Error(message || ("HTTP " + response.status));
          }
          return data;
        });
      })
      .finally(function () { clearTimeout(timer); });
  }

  function fetchJSON(url, ms) {
    return requestJSON(url, null, ms);
  }

  function postJSON(url, body, ms) {
    return requestJSON(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }, ms);
  }

  function formatMatch(m) {
    if (!m) return "*";
    if (typeof m === "string") return m;
    var parts = [];
    Object.keys(m).forEach(function (k) {
      var v = m[k];
      if (v === undefined || v === null || v === "") return;
      if (Array.isArray(v)) v = v.join("/");
      parts.push(k + "=" + v);
    });
    return parts.length ? parts.join(", ") : "*";
  }

  function formatActions(a) {
    if (!a) return "—";
    if (Array.isArray(a)) return a.join(" ");
    return String(a);
  }

  function normalizeFlows(data, dpid) {
    var val = null;
    if (data) {
      if (data[String(dpid)] !== undefined) val = data[String(dpid)];
      else if (data[dpid] !== undefined) val = data[dpid];
      else {
        var k = Object.keys(data)[0];
        if (k !== undefined) val = data[k];
      }
    }
    var list = Array.isArray(val) ? val : (val && Array.isArray(val.flow) ? val.flow : null);
    if (!list) throw new Error("no flow array");
    return list.filter(function (f) {
      return !isDiscoveryMatch(f.match);
    }).map(function (f) {
      return {
        priority: Number(f.priority) || 0,
        match: formatMatch(f.match),
        actions: formatActions(f.actions),
        packets: Number(f.packet_count) || 0,
        bytes: Number(f.byte_count) || 0
      };
    }).sort(function (a, b) { return b.priority - a.priority; }).slice(0, 80);
  }

  function setFlowBusy(busy) {
    var btn = $("#flowRefresh");
    if (!btn) return;
    btn.classList.toggle("is-spinning", !!busy);
    btn.disabled = !!busy;
  }

  function renderFlowRows(rows) {
    var tbody = $("#flowRows");
    tbody.innerHTML = "";
    rows.forEach(function (r) {
      var tr = document.createElement("tr");
      var td;

      td = document.createElement("td");
      td.textContent = String(r.priority);
      tr.appendChild(td);

      td = document.createElement("td");
      td.className = "match";
      td.textContent = r.match;
      td.title = r.match;
      tr.appendChild(td);

      td = document.createElement("td");
      td.className = "actions";
      td.textContent = r.actions;
      td.title = r.actions;
      tr.appendChild(td);

      td = document.createElement("td");
      td.textContent = String(r.packets);
      tr.appendChild(td);

      td = document.createElement("td");
      td.textContent = fmtBytes(r.bytes);
      td.title = String(r.bytes) + " B";
      tr.appendChild(td);

      tbody.appendChild(tr);
    });

    var empty = $("#flowEmpty");
    empty.hidden = rows.length > 0;
    empty.textContent = rows.length ? "" : "该交换机当前没有流表项";
  }

  function refreshFlows(dpid) {
    if (dpid === null || dpid === undefined) return;
    setFlowBusy(true);
    var req = S.inspectNode;
    fetchJSON("/api/flows/" + dpid, 3000)
      .then(function (data) {
        setFlowBusy(false);
        if (S.inspectNode !== req) return;
        var rows = normalizeFlows(data, dpid);
        renderFlowRows(rows);
        ensurePanelInView("inspector");
        $("#flowMeta").textContent =
          rows.length + " 条业务流 · " + clockShort() + " · Ryu 实时";
        RYU_ONLINE = true;
        setSrcStatus("on", "Ryu 实时");
      })
      .catch(function (err) {
        setFlowBusy(false);
        if (S.inspectNode !== req) return;
        renderFlowRows([]);
        $("#flowEmpty").hidden = false;
        $("#flowEmpty").textContent = "流表读取失败：" + err.message;
        $("#flowMeta").textContent = "读取失败 · " + clockShort();
        RYU_ONLINE = false;
        setSrcStatus("off", "流表读取失败");
      });
  }

  function setSrcStatus(kind, text) {
    var label = $("#srcStatus");
    var dot = $("#srcDot");
    if (label) label.textContent = text;
    if (dot) dot.classList.toggle("is-off", kind !== "on");
  }

  function rateForNode(id) {
    var rate = S.nodeRates[id];
    if (!rate) return 0;
    return (rate["in"] || 0) + (rate.out || 0);
  }

  function ratePairText(link) {
    var pair = S.ratesByLink[link.id] || {};
    var ab = pair.a_to_b || 0;
    var ba = pair.b_to_a || 0;
    if (!ab && !ba) return "空闲（本轮无增量）";
    return link.a + "→" + link.b + " " + fmtRate(ab) +
      " · " + link.b + "→" + link.a + " " + fmtRate(ba);
  }

  /* T31：节点详情里的链路指标。交换机有多条链路时取利用率最高的一条，
     主机只有接入链路，直接展示它的 bw/delay/loss/权重。 */
  function nodeLinkMetrics(id) {
    var links = LINKS.filter(function (l) {
      return l.a === id || l.b === id;
    });
    var best = null;
    var bestUtil = -Infinity;
    links.forEach(function (l) {
      var m = LINK_METRICS[l.id];
      if (!m || m.utilization == null || !isFinite(m.utilization)) return;
      if (m.utilization > bestUtil) {
        bestUtil = m.utilization;
        best = l;
      }
    });
    return {
      links: links,
      best: best || links[0] || null,
      bestUtil: bestUtil === -Infinity ? null : bestUtil
    };
  }

  function paintNodeDetails(id) {
    var rate = S.nodeRates[id] || {};
    var inB = rate["in"] || 0;
    var outB = rate.out || 0;
    $("#inspRate").textContent = fmtRate(inB + outB);
    $("#inspRxTx").textContent = (inB || outB)
      ? "RX 入 " + fmtRate(inB) + " · TX 出 " + fmtRate(outB)
      : "空闲（本轮无增量）";

    var ns = nodeLinkMetrics(id);
    var lm = ns.best ? (LINK_METRICS[ns.best.id] || {}) : null;
    if (ns.bestUtil == null) {
      $("#inspUtil").textContent = "无利用率数据";
    } else {
      var cap = lm && lm.capacity_mbps != null
        ? lm.capacity_mbps : (lm ? lm.bw : null);
      $("#inspUtil").textContent =
        (ns.links.length > 1 ? "最高 " : "") +
        Number(ns.bestUtil).toFixed(2) + "%" +
        (ns.bestUtil > 100 ? " · 超卖" : "") +
        (cap != null ? " · 容量 " + Number(cap).toFixed(1) + " Mbps" : "");
    }

    if (!ns.best) {
      $("#inspLinkInfo").textContent = "—";
      return;
    }
    var parts = [];
    if (ns.links.length > 1) {
      parts.push(ns.links.length + " 条链路 · 最高利用率链路");
    } else {
      parts.push(ns.best.a + " ⇄ " + ns.best.b);
    }
    if (lm.bw != null) parts.push(lm.bw + " Mbps");
    if (lm.delay != null) parts.push(Number(lm.delay).toFixed(1) + " ms");
    if (lm.loss != null) parts.push((lm.loss * 100).toFixed(3) + "%");
    if (lm.weight != null) parts.push("权重 " + Number(lm.weight).toFixed(2));
    $("#inspLinkInfo").textContent = parts.join(" · ");
  }

  function paintEdgeDetails(link) {
    var m = LINK_METRICS[link.id] || {};
    $("#epBw").textContent = m.bw != null ? m.bw + " Mbps" : "—";
    $("#epDelay").textContent = m.delay != null
      ? Number(m.delay).toFixed(1) + " ms" : "—";
    $("#epLoss").textContent = m.loss != null
      ? (m.loss * 100).toFixed(3) + " %" : "—";
    $("#epCost").textContent = m.weight != null
      ? Number(m.weight).toFixed(2) : "—";

    if (m.utilization != null && isFinite(m.utilization)) {
      var cap = m.capacity_mbps != null ? m.capacity_mbps : m.bw;
      $("#epUtil").textContent = Number(m.utilization).toFixed(2) + "%" +
        (cap != null ? " · " + Number(cap).toFixed(1) + " Mbps" : "") +
        (m.utilization > 100 ? " · 超卖" : "");
    } else {
      $("#epUtil").textContent = "无利用率数据";
    }

    if (m.tx_bps != null || m.rx_bps != null) {
      $("#epRxTx").textContent =
        "RX " + fmtRate((m.rx_bps || 0) / 8) +
        " · TX " + fmtRate((m.tx_bps || 0) / 8);
    } else {
      $("#epRxTx").textContent = "无 P3 数据";
    }

    $("#epRate").textContent = ratePairText(link);

    var mst = $("#epMst");
    if (m.utilization != null && isFinite(m.utilization)) {
      mst.textContent = "P3 实时数据";
      mst.className = "badge on";
    } else {
      mst.textContent = "P3 无数据";
      mst.className = "badge";
    }
    var state = $("#epState");
    var up = m.status ? m.status === "up"
      : !!(link.raw && link.raw.discovered);
    state.textContent = m.status === "down" ? "链路 down"
      : (up ? "正常" : "Ryu 未发现");
    state.className = "badge " + (up ? "ok" : "bad");
  }

  function showNode(id) {
    var n = NODE_BY_ID[id];
    if (!n) return;
    var isHost = n.group === "host";
    S.focusNode = id;
    S.hoverNode = null;
    S.selectedEdge = null;
    hideEdge();
    S.inspectNode = id;

    $("#inspKind").textContent = isHost ? "主机节点" : "交换机节点";
    $("#inspName").textContent = id;

    if (isHost) {
      var host = n.raw || {};
      $("#inspDpid").textContent = "—";
      $("#inspPorts").textContent = host.switch
        ? host.switch + ":" + host.switch_port : "—";
      paintNodeDetails(id);
      $("#flowWrap").hidden = true;
      $("#flowRefresh").style.display = "none";
      $("#flowMeta").textContent = (host.ip || "—") + " · " +
        (host.mac || "—") + " · " +
        (host.discovered ? "Ryu 已发现" : "尚未发现");
    } else {
      var sw = n.raw || {};
      $("#inspDpid").textContent = String(sw.dpid);
      $("#inspPorts").textContent = "度 " + (ADJ[id] || []).length +
        (sw.ports && sw.ports.length ? " · 端口 " + sw.ports.join(",") : "");
      paintNodeDetails(id);
      $("#flowWrap").hidden = false;
      $("#flowRefresh").style.display = "";
      refreshFlows(sw.dpid);
    }

    var insp = $("#nodeInspector");
    insp.style.transform = "";
    insp.classList.add("is-open");
    ensurePanelInView("inspector");
    hideEdge();
    recompute();
  }

  function hideInspector() {
    var insp = $("#nodeInspector");
    if (!insp) return;
    insp.classList.remove("is-open");
    insp.style.transform = "";
    S.inspectNode = null;
    setFlowBusy(false);
  }

  function updateOpenPanels() {
    if (S.inspectNode) paintNodeDetails(S.inspectNode);
    if (S.selectedEdge) {
      var l = LINK_BY_ID[S.selectedEdge];
      if (l) paintEdgeDetails(l);
    }
  }

  /* ------------------------------------------------------------------ *
   * 边信息弹窗
   * ------------------------------------------------------------------ */
  function physicalLink(edgeId) {
    if (LINK_BY_ID[edgeId]) return LINK_BY_ID[edgeId];
    var meta = OV_META[edgeId];
    if (meta) return linkBetween(meta.a, meta.b);
    return null;
  }

  function showEdge(edgeId, point) {
    var link = physicalLink(edgeId);
    if (!link) return;

    S.selectedEdge = link.id;
    S.focusNode = null;
    S.hoverNode = null;
    hideInspector();

    $("#epTitle").textContent = link.a + " ⇄ " + link.b;
    $("#epPorts").textContent = portLabel(link.a, link.id) + "  ⇄  " + portLabel(link.b, link.id);
    paintEdgeDetails(link);

    var pop = $("#edgePopover");
    pop.classList.add("is-open");
    pop.style.transform = "";
    if (panelPos.edge && !mqMobile.matches) {
      placePanel(pop, panelPos.edge.left, panelPos.edge.top);
    } else {
      positionPopover(pop, point);
    }

    recompute();
  }

  function positionPopover(pop, point) {
    var stage = $("#stage");
    var x = point && typeof point.x === "number" ? point.x : stage.clientWidth / 2;
    var y = point && typeof point.y === "number" ? point.y : stage.clientHeight / 2;
    var w = pop.offsetWidth;
    var h = pop.offsetHeight;
    var left = x + 18;
    var top = y + 18;
    if (left + w > stage.clientWidth - 12) left = x - w - 18;
    if (top + h > stage.clientHeight - 12) top = y - h - 18;
    left = Math.max(10, Math.min(left, stage.clientWidth - w - 10));
    top = Math.max(10, Math.min(top, stage.clientHeight - h - 10));
    pop.style.left = left + "px";
    pop.style.top = top + "px";
  }

  function hideEdge() {
    var pop = $("#edgePopover");
    if (!pop) return;
    pop.classList.remove("is-open");
    pop.style.transform = "";
    if (S.selectedEdge !== null) S.selectedEdge = null;
  }

  function onCanvasClick(p) {
    if (EDITOR.active && EDITOR.clickHandler) {
      EDITOR.clickHandler(p);
      return;
    }
    if (p.nodes && p.nodes.length) {
      showNode(p.nodes[0]);
      return;
    }
    if (p.edges && p.edges.length) {
      showEdge(p.edges[0], p.pointer && p.pointer.DOM);
      return;
    }
    var id = null;
    try {
      id = p.pointer ? network.getEdgeAt(p.pointer.DOM) : null;
    } catch (err) { id = null; }
    if (id) {
      showEdge(id, p.pointer.DOM);
      return;
    }
    clearAll();
  }

  function clearAll() {
    S.focusNode = null;
    S.hoverNode = null;
    S.hoverEdge = null;
    S.selectedEdge = null;
    setCursor("");
    hideInspector();
    hideEdge();
    recompute();
  }

  $("#inspClose").addEventListener("click", function () {
    S.focusNode = null;
    hideInspector();
    recompute();
  });
  $("#epClose").addEventListener("click", hideEdge);
  $("#flowRefresh").addEventListener("click", function () {
    if (S.inspectNode && NODE_BY_ID[S.inspectNode].group === "switch") {
      refreshFlows(parseDpid(S.inspectNode));
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") clearAll();
  });

  /* ------------------------------------------------------------------ *
   * 鼠标光晕 / 背景视差 / 3D 倾斜
   * ------------------------------------------------------------------ */
  function initPointerGlow() {
    if (REDUCE_MOTION || COARSE) {
      $("#pointerGlow").classList.add("is-hidden");
      return;
    }
    var glow = $("#pointerGlow");
    var mesh = $("#mesh");
    var mx = window.innerWidth / 2;
    var my = window.innerHeight / 3;
    var raf = null;

    window.addEventListener("pointermove", function (e) {
      mx = e.clientX;
      my = e.clientY;
      if (raf) return;
      raf = requestAnimationFrame(function () {
        raf = null;
        glow.style.transform = "translate3d(" + (mx - 360) + "px," + (my - 360) + "px,0)";
        mesh.style.setProperty("--px", ((mx / window.innerWidth) - 0.5).toFixed(3));
        mesh.style.setProperty("--py", ((my / window.innerHeight) - 0.5).toFixed(3));
      });
    }, { passive: true });

    glow.style.transform = "translate3d(" + (mx - 360) + "px," + (my - 360) + "px,0)";
  }

  function bindTilt(el, maxDeg, canTilt) {
    if (REDUCE_MOTION || COARSE || !el) return;
    var raf = null;
    var enabled = canTilt || function () { return el.classList.contains("is-open"); };
    el.addEventListener("pointermove", function (e) {
      if (!enabled() || el.classList.contains("is-dragging")) return;
      if (el.__tiltSuppress && Date.now() < el.__tiltSuppress) return;
      var r = el.getBoundingClientRect();
      var lx = (e.clientX - r.left) / r.width - 0.5;
      var ly = (e.clientY - r.top) / r.height - 0.5;
      if (raf) return;
      raf = requestAnimationFrame(function () {
        raf = null;
        if (el.classList.contains("is-dragging")) return;
        if (el.__tiltSuppress && Date.now() < el.__tiltSuppress) return;
        el.style.transform =
          "perspective(900px) rotateX(" + (-ly * maxDeg).toFixed(2) + "deg)" +
          " rotateY(" + (lx * maxDeg).toFixed(2) + "deg)";
      });
    });
    el.addEventListener("pointerleave", function () {
      el.style.transform = "";
    });
  }

  /* ------------------------------------------------------------------ *
   * Ryu 探测
   * ------------------------------------------------------------------ */
  var APP_VIEW_KEY = "sdnviz.appView";
  var appView = "live";

  function setAppView(view, silent) {
    view = view === "showcase" ? "showcase" : "live";
    if (view === "showcase" && EDITOR.active) {
      if (!window.confirm("进入展示页会退出编辑器，草稿仍保留，是否继续？")) {
        return false;
      }
      if (window.__editorBridge && window.__editorBridge.exit) {
        window.__editorBridge.exit();
      }
    }
    var wasShowcase = document.body.classList.contains("is-showcase");
    appView = view;
    document.body.classList.toggle("is-showcase", view === "showcase");
    document.body.dataset.appView = view;
    var live = $("#liveWorkspace");
    var show = $("#appShowcase");
    if (live) live.hidden = view === "showcase";
    if (show) show.hidden = view !== "showcase";
    $$(".app-nav-btn").forEach(function (btn) {
      var on = btn.getAttribute("data-app-view") === view;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
      btn.tabIndex = on ? 0 : -1;
    });
    if (view === "showcase") {
      stopTraffic();
      stopUtilPulse();
      /* 防止返回时 ResizeObserver 自动 fit 重置视角 */
      sideResizeAt = Date.now();
    } else {
      sideResizeAt = Date.now();
      canvasResizeNow();
      if (!EDITOR.active) {
        startTraffic();
        probeHealth();
      }
    }
    if (!silent) {
      try { localStorage.setItem(APP_VIEW_KEY, view); } catch (e) {}
    }
    document.dispatchEvent(new CustomEvent("appviewchange", {
      detail: { view: view, wasShowcase: wasShowcase }
    }));
    return true;
  }

  function probeHealth() {
    if (document.body.classList.contains("is-showcase")) return;
    fetchJSON("/api/health", 3000).then(function (health) {
      RYU_ONLINE = !!(health.ryu && health.ryu.online);
      AGENT_ONLINE = !!(health.agent && health.agent.online);
      if (health.agent && health.agent.spec) {
        SPEC_NAME = String(health.agent.spec);
      }
      if (!RYU_ONLINE) setSrcStatus("off", "Ryu 离线");
      else if (!AGENT_ONLINE) setSrcStatus("warn", "Ryu 在线 · 代理离线");
      else setSrcStatus("on", "Ryu + 代理在线");
      updateDockStatus();
    }).catch(function () {
      RYU_ONLINE = false;
      AGENT_ONLINE = false;
      setSrcStatus("off", "后端不可达");
      updateDockStatus();
    });
  }

  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return String(n);
    if (n < 1048576) return (n / 1024).toFixed(1) + " K";
    return (n / 1048576).toFixed(2) + " M";
  }

  /* ------------------------------------------------------------------ *
   * 启动
   * ------------------------------------------------------------------ */
  function boot() {
    if (typeof vis === "undefined" || !vis.Network) {
      document.body.innerHTML =
        '<div style="padding:40px;font-family:sans-serif;color:#a33">' +
        'vis-network 未加载：确认 static/vendor/vis-network.min.js 存在，' +
        '并通过 Flask（/static/*）打开页面。</div>';
      return;
    }

    applyTheme();

    sparkValues = [];
    for (var i = 0; i < 23; i++) sparkValues.push(0);

    initGraph();
    initPointerGlow();
    bindTilt($("#nodeInspector"), 3.5);
    bindTilt($("#edgePopover"), 3.5);
    initPanelDrag($("#nodeInspector"), "inspector", $(".insp-head", $("#nodeInspector")));
    initPanelDrag($("#edgePopover"), "edge", $(".ep-head", $("#edgePopover")));
    /* 编辑器单窗口：拖标题栏移动，双击复位；位置与 inspector/edge 共用一套记忆。 */
    initPanelDrag($("#editorPanel"), "editor", $("#editorPanelHead"));
    requestAnimationFrame(applyStoredPanels);

    S.ping.src = $("#pingSrc").value || "h1";
    S.ping.dst = $("#pingDst").value || "h4";
    S.test.size = Number($("#testSize") && $("#testSize").value) || 56;
    S.test.count = Number($("#testCount") && $("#testCount").value) || 4;
    S.test.interval = Number($("#testInterval") && $("#testInterval").value) || 0.2;
    S.test.duration = Number($("#testDuration") && $("#testDuration").value) || 10;
    updateTermTitle();
    bindDock();
    initColorMode();
    updateButtons();
    updateDockStatus();

    recompute(true);
    updateStats();
    var savedView = "live";
    try { savedView = localStorage.getItem(APP_VIEW_KEY) || "live"; } catch (e) {}
    if (savedView === "showcase") {
      setAppView("showcase", true);
    } else {
      document.body.dataset.appView = "live";
      appView = "live";
      startTraffic();
      probeHealth();
    }
    setInterval(probeHealth, 5000);
  }

  // 移动端侧栏
  var panelToggle = $("#panelToggle");
  panelToggle.addEventListener("click", function () {
    var open = $("#sidebar").classList.toggle("is-open");
    panelToggle.setAttribute("aria-expanded", String(open));
  });

  /* ------------------------------------------------------------------ *
   * 编辑器桥接：暂停真实轮询，画布显示草稿
   * ------------------------------------------------------------------ */
  function enterEditor(spec) {
    if (EDITOR.active) {
      renderDraft(spec);
      return;
    }
    EDITOR.active = true;
    stopDragTug(true);
    stopTraffic();
    stopPingFx(true);
    resetRatesHold();
    hideInspector();
    hideEdge();
    document.body.classList.add("is-editing");
    S.ratesByLink = {};
    S.nodeRates = {};
    S.nodeAlarm = {};
    S.lastFlow = null;
    S.rates = [];
    renderDraft(spec);
    requestAnimationFrame(function () {
      if (network) network.fit({ animation: false });
    });
    setText("#modeChipText", "编辑草稿 · 轮询已暂停");
    setText("#modeNote", "拖动节点调整位置；选中节点/链路后可改属性。草稿不会影响正在运行的 Mininet，直到点击「应用至 Mininet」。");
  }

  function exitEditor() {
    if (!EDITOR.active) return;
    EDITOR.active = false;
    document.body.classList.remove("is-editing");
    hideInspector();
    hideEdge();
    resetChromeText();
    startTraffic();
  }

  function renderDraft(spec) {
    if (!EDITOR.active) return;
    applyTopology(specToModel(spec));
    setText("#modeChipText", "编辑草稿 · 轮询已暂停");
  }

  function moveEditorNodes(list) {
    if (!nodes || !EDITOR.active) return;
    nodes.update(list.map(function (item) {
      return { id: item.id, x: item.x, y: item.y, fixed: true };
    }));
  }

  window.__editorBridge = {
    enter: enterEditor,
    exit: exitEditor,
    render: renderDraft,
    moveNodes: moveEditorNodes,
    resetLayout: resetLayout,
    setClickHandler: function (fn) { EDITOR.clickHandler = fn; },
    setDragHandler: function (fn) { EDITOR.dragHandler = fn; },
    setDragStartHandler: function (fn) { EDITOR.dragStartHandler = fn; },
    isActive: function () { return EDITOR.active; },
    getModel: function () { return TOPOLOGY; },
    getNetwork: function () { return network; },
    /* 编辑器浮窗：打开后再套用记忆位置，切换页签/展开后重新夹回画布内 */
    applyPanelPosition: applyPanelPosition,
    ensurePanelInView: ensurePanelInView
  };

  /* ------------------------------------------------------------------ *
   * 侧栏功能区（概览 / 测试 / 路径 / 终端）与宽度拖拽
   * ------------------------------------------------------------------ */
  var SIDE_TAB_KEY = "sdnviz.sideTab";
  var SIDE_W_KEY = "sdnviz.sidebarW";
  var SIDE_W_DEFAULT = 344;
  var SIDE_W_MIN = 260;
  var SIDE_W_MAX = 620;
  var sideResizeAt = 0;      // 侧栏拖拽时间戳：供 ResizeObserver 跳过自动 fit
  var sideResizeFrame = 0;
  var sideTabCur = "overview";
  var termDot = $("#termDot");
  var sideTabs = $$(".side-tab");
  var sidePanes = $$(".side-pane");
  var sideResizer = $("#sidebarResizer");
  var workspace = $(".workspace");

  function setSideTab(name, silent) {
    var known = sideTabs.some(function (btn) {
      return btn.getAttribute("data-side-tab") === name;
    });
    if (!known) name = "overview";
    sideTabCur = name;
    sideTabs.forEach(function (btn) {
      var on = btn.getAttribute("data-side-tab") === name;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
      btn.tabIndex = on ? 0 : -1;
    });
    sidePanes.forEach(function (pane) {
      var on = pane.getAttribute("data-side-pane") === name;
      pane.classList.toggle("is-active", on);
      pane.hidden = !on;
    });
    if (name === "term" && termDot) termDot.hidden = true;
    if (!silent) {
      try { localStorage.setItem(SIDE_TAB_KEY, name); } catch (e) {}
    }
  }

  // 终端有新输出时，在「终端」标签上点一个小圆点提示
  function markTermDot() {
    if (!termDot || sideTabCur === "term") return;
    termDot.hidden = false;
  }

  sideTabs.forEach(function (btn, i) {
    btn.addEventListener("click", function () {
      setSideTab(btn.getAttribute("data-side-tab"));
    });
    btn.addEventListener("keydown", function (ev) {
      var step = ev.key === "ArrowRight" ? 1 : ev.key === "ArrowLeft" ? -1 : 0;
      if (!step) return;
      ev.preventDefault();
      var next = sideTabs[(i + step + sideTabs.length) % sideTabs.length];
      next.focus();
      setSideTab(next.getAttribute("data-side-tab"));
    });
  });

  try {
    setSideTab(localStorage.getItem(SIDE_TAB_KEY) || "overview", true);
  } catch (e) {
    setSideTab("overview", true);
  }

  function canvasResizeNow() {
    if (sideResizeFrame) return;
    sideResizeFrame = requestAnimationFrame(function () {
      sideResizeFrame = 0;
      if (!network) return;
      try {
        network.setSize("100%", "100%");
        network.redraw();
      } catch (e) {}
    });
  }

  function applySideWidth(px, persist) {
    // 上限还受窗口限制：画布至少留 ~560px，窄屏拖不出「侧栏吃掉整个窗口」
    var max = Math.min(SIDE_W_MAX, Math.max(SIDE_W_MIN, window.innerWidth - 560));
    var width = Math.round(Math.max(SIDE_W_MIN, Math.min(max, px)));
    html.style.setProperty("--side-w", width + "px");
    sideResizeAt = Date.now();
    canvasResizeNow();
    if (persist) {
      try { localStorage.setItem(SIDE_W_KEY, String(width)); } catch (e) {}
    }
    return width;
  }

  function currentSideWidth() {
    var cur = parseFloat(html.style.getPropertyValue("--side-w"));
    return isNaN(cur) ? SIDE_W_DEFAULT : cur;
  }

  if (sideResizer && workspace) {
    var sideDragging = false;

    sideResizer.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      sideDragging = true;
      sideResizer.classList.add("is-dragging");
      document.body.classList.add("is-resizing");
      try { sideResizer.setPointerCapture(ev.pointerId); } catch (e) {}
      ev.preventDefault();
    });

    sideResizer.addEventListener("pointermove", function (ev) {
      if (!sideDragging) return;
      var rect = workspace.getBoundingClientRect();
      var pad = parseFloat(getComputedStyle(workspace).paddingLeft) || 0;
      applySideWidth(ev.clientX - rect.left - pad);
    });

    function endSideDrag(ev) {
      if (!sideDragging) return;
      sideDragging = false;
      sideResizer.classList.remove("is-dragging");
      document.body.classList.remove("is-resizing");
      try { sideResizer.releasePointerCapture(ev.pointerId); } catch (e) {}
      applySideWidth(currentSideWidth(), true);
    }
    sideResizer.addEventListener("pointerup", endSideDrag);
    sideResizer.addEventListener("pointercancel", endSideDrag);

    sideResizer.addEventListener("dblclick", function () {
      applySideWidth(SIDE_W_DEFAULT, true);
    });

    sideResizer.addEventListener("keydown", function (ev) {
      var cur = currentSideWidth();
      if (ev.key === "ArrowLeft") applySideWidth(cur - 16, true);
      else if (ev.key === "ArrowRight") applySideWidth(cur + 16, true);
      else if (ev.key === "Home") applySideWidth(SIDE_W_DEFAULT, true);
      else return;
      ev.preventDefault();
    });

    var savedW = parseInt(localStorage.getItem(SIDE_W_KEY), 10);
    if (savedW) applySideWidth(savedW, false);
  }

  // 调试出口（自动化验证用）
  window.__demo = {
    get network() { return network; },
    get nodes() { return nodes; },
    get edges() { return edges; },
    get state() { return S; },
    startPingOnce: startPingOnce,
    startContinuousPing: startContinuousPing,
    startPingAll: startPingAll,
    startUdp: startUdp,
    computePath: computePath,
    applyPath: applyPath,
    clearPath: clearPath,
    startPingFx: startPingFx,
    stopPingFx: stopPingFx,
    get pingFx() { return S.ping.fx; },
    pingFxProbe: function () {
      var fx = S.ping.fx;
      if (!fx) return null;
      return {
        active: true,
        dotCount: 1,
        principalCount: fx.principalCount,
        trailCount: fx.trailCount,
        paintedFrames: fx.paintedFrames,
        dotDom: fx.dotDom,
        dotDistance: fx.dotDistance,
        totalLen: fx.totalLen,
        linkSpanIndex: fx.linkSpanIndex,
        spanCount: fx.spanCount,
        fallbacks: fx.fallbacks,
        themeColor: fx.themeColor,
        coreColor: fx.coreColor,
        links: fx.links,
        pathLinks: Object.keys(S.ping.pathLinks || {}),
        pathNodes: Object.keys(S.ping.pathNodes || {}),
        spriteBuilds: fxSpriteBuilds
      };
    },
    resetLayout: resetLayout,
    showNode: showNode,
    showEdge: showEdge,
    clearAll: clearAll,
    recompute: recompute,
    iconDataUri: iconDataUri,
    refreshFlows: refreshFlows,
    addTerm: addTerm,
    refreshLive: function () {
      if (EDITOR.active) return;
      pollTopology();
      refreshFlows();
    },
    pollTopology: pollTopology,
    pollFlows: pollFlows,
    get topology() { return TOPOLOGY; },
    resetPanels: resetPanels,
    setSideTab: setSideTab,
    get panelPos() { return panelPos; },
    get visible() { return S.ping.visible; },
    get dashHookOk() { return false; },
    palette: palette,
    setColorMode: setColorMode,
    setAppView: setAppView,
    get appView() { return appView; },
    resizeNow: canvasResizeNow,
    get colorMode() { return S.colorMode; },
    utilColor: utilColor,
    updateEdgeTip: updateEdgeTip,
    get linkMetrics() { return LINK_METRICS; },
    get links() { return LINKS; }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
