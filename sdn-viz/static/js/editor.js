/* ================================================================== *
 * 拓扑编辑器（M2）
 *
 * 负责草稿、校验、模板、撤销/重做、导入导出与属性面板；
 * 画布渲染与交互委托给 app.js 的 window.__editorBridge：
 *   - 编辑期间暂停 /api/topology、/api/flows 轮询
 *   - 节点点击 / 拖动转发回这里
 *   - 草稿按与 /api/topology 相同的模型渲染
 *
 * 应用至 Mininet 走 POST /api/topology/apply（M3 由 agent 实现）。
 * ================================================================== */
(function () {
  "use strict";

  var B = window.__editorBridge;
  if (!B) return;

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var DRAFT_KEY = "sdnviz.editor.draft";
  /* 浮窗状态：当前页签 + 是否折叠。位置另存 sdnviz.demo.panels.editor（由 app.js 管）。 */
  var CHROME_KEY = "sdnviz.editor.chrome";
  var EDITOR_TABS = ["manual", "model", "ai"];
  var chrome = loadChrome();
  var MAX_NODES = 64;
  var MAX_LINKS = 256;
  var NAME_RE = /^[A-Za-z][A-Za-z0-9_]{0,31}$/;
  var MAC_RE = /^[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}$/;
  var IP_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\/(\d{1,2})$/;
  var TOOL_HINT = {
    select: "点击节点/链路选择；拖动节点调整位置",
    switch: "点击画布空白添加交换机",
    host: "点击画布空白添加主机",
    link: "依次点击两个节点建立链路（主机↔交换机、交换机↔交换机）",
    "delete": "点击节点或链路删除"
  };

  var E = {
    active: false,
    draft: null,
    baseline: "",
    sourceFile: null,
    sourcePath: "",
    tool: "select",
    selection: null,
    linkFrom: null,
    undo: [],
    redo: [],
    dialogOpen: false,
    applying: false,
    propBefore: null,
    dragBefore: null,
    saveTimer: null,
    initialized: false
  };

  /* ------------------------------------------------------------ 工具函数 */
  function clone(obj) { return JSON.parse(JSON.stringify(obj)); }

  function api(path, options) {
    var opts = options || {};
    return fetch(path, {
      method: opts.method || "GET",
      headers: opts.body ? { "Content-Type": "application/json" } : undefined,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      cache: "no-store"
    }).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
        if (!res.ok) {
          var message = (data && (data.message || data.error)) || ("HTTP " + res.status);
          throw new Error(message);
        }
        if (data && data.ok === false) {
          throw new Error(data.message || data.error || "请求失败");
        }
        return data;
      });
    });
  }

  function show(el, yes) {
    if (!el) return;
    if (yes) el.removeAttribute("hidden");
    else el.setAttribute("hidden", "");
  }

  /* ------------------------------------------------------------ 浮窗页签 / 折叠 */
  function loadChrome() {
    var state = { tab: "manual", collapsed: false };
    try {
      var raw = localStorage.getItem(CHROME_KEY);
      if (!raw) return state;
      var data = JSON.parse(raw);
      if (data && EDITOR_TABS.indexOf(data.tab) >= 0) state.tab = data.tab;
      if (data && typeof data.collapsed === "boolean") state.collapsed = data.collapsed;
    } catch (err) { /* 隐私模式 / 坏 JSON：用默认值 */ }
    return state;
  }

  function saveChrome() {
    try { localStorage.setItem(CHROME_KEY, JSON.stringify(chrome)); } catch (err) {}
  }

  function setEditorTab(tab, persist) {
    if (EDITOR_TABS.indexOf(tab) < 0) tab = "manual";
    chrome.tab = tab;
    $$("#editorPanel .editor-tab").forEach(function (btn) {
      var on = btn.dataset.editorTab === tab;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
      btn.tabIndex = on ? 0 : -1;
    });
    $$("#editorPanel .editor-tab-pane").forEach(function (pane) {
      var on = pane.dataset.editorPane === tab;
      if (on) pane.removeAttribute("hidden");
      else pane.setAttribute("hidden", "");
    });
    // 切到 AI 页签时重新检查配置：用户在外部重启 Flask 后无需退出编辑器。
    if (tab === "ai" && E.active) loadAiStatus();
    if (persist) {
      saveChrome();
      // 页签高度不同：贴底的窗口要重新夹回画布内，避免被 #stage 裁掉。
      requestAnimationFrame(function () { B.ensurePanelInView("editor"); });
    }
  }

  function setEditorCollapsed(collapsed, persist) {
    var panel = $("#editorPanel");
    var btn = $("#editorCollapse");
    if (!panel || !btn) return;
    chrome.collapsed = Boolean(collapsed);
    panel.classList.toggle("is-collapsed", chrome.collapsed);
    btn.setAttribute("aria-expanded", String(!chrome.collapsed));
    var label = chrome.collapsed ? "展开编辑器" : "收起为标题栏";
    btn.setAttribute("aria-label", label);
    btn.title = label;
    btn.textContent = chrome.collapsed ? "▸" : "▾";
    if (chrome.collapsed) {
      // 不要把焦点留在 display:none 的区域里。
      var active = document.activeElement;
      var head = $("#editorPanelHead");
      if (active && panel.contains(active) && head && !head.contains(active)) btn.focus();
    } else if (persist) {
      requestAnimationFrame(function () { B.ensurePanelInView("editor"); });
    }
    if (persist) saveChrome();
  }

  function applyEditorChrome() {
    setEditorTab(chrome.tab, false);
    setEditorCollapsed(chrome.collapsed, false);
  }

  function emptySpec() {
    return { version: 1, name: "draft", switches: [], hosts: [], links: [] };
  }

  function sanitizeSpec(raw) {
    var spec = {
      version: 1,
      name: (raw && typeof raw.name === "string" && raw.name.trim()) || "draft",
      switches: Array.isArray(raw && raw.switches) ? clone(raw.switches) : [],
      hosts: Array.isArray(raw && raw.hosts) ? clone(raw.hosts) : [],
      links: Array.isArray(raw && raw.links) ? clone(raw.links) : []
    };
    spec.switches.forEach(function (s) {
      s.name = String(s.name || "");
      s.dpid = s.dpid == null ? null : Number(s.dpid);
      s.x = s.x == null ? null : Number(s.x);
      s.y = s.y == null ? null : Number(s.y);
    });
    spec.hosts.forEach(function (h) {
      h.name = String(h.name || "");
      h.ip = String(h.ip || "");
      h.mac = String(h.mac || "");
      h.x = h.x == null ? null : Number(h.x);
      h.y = h.y == null ? null : Number(h.y);
    });
    spec.links.forEach(function (l) {
      l.a = String(l.a || "");
      l.b = String(l.b || "");
      l.port_a = l.port_a == null || l.port_a === "" ? null : Number(l.port_a);
      l.port_b = l.port_b == null || l.port_b === "" ? null : Number(l.port_b);
      l.bw = l.bw == null || l.bw === "" ? 100 : Number(l.bw);
      l.delay_ms = l.delay_ms == null || l.delay_ms === "" ? 2 : Number(l.delay_ms);
      l.loss = l.loss == null || l.loss === "" ? 0 : Number(l.loss);
      if (l.delay_ms == null || isNaN(l.delay_ms)) l.delay_ms = 2;
      if (l.bw == null || isNaN(l.bw)) l.bw = 100;
      if (l.loss == null || isNaN(l.loss)) l.loss = 0;
    });
    return spec;
  }

  function nodeRole(spec, name) {
    if (spec.switches.some(function (s) { return s.name === name; })) return "switch";
    if (spec.hosts.some(function (h) { return h.name === name; })) return "host";
    return null;
  }

  function linkIdOf(link) {
    return "l:" + (link.a < link.b ? link.a + "-" + link.b : link.b + "-" + link.a);
  }

  function findLink(spec, a, b) {
    return spec.links.filter(function (l) {
      return (l.a === a && l.b === b) || (l.a === b && l.b === a);
    })[0] || null;
  }

  /* ------------------------------------------------------------ 校验 */
  function validate(spec) {
    var errors = [];
    var names = {};
    var dpids = {};
    var ips = {};
    var macs = {};

    if (!spec.name || !String(spec.name).trim()) errors.push("拓扑名称不能为空");
    if (!spec.switches.length) errors.push("至少需要 1 台交换机");
    if (!spec.hosts.length) errors.push("至少需要 1 台主机");
    if (spec.switches.length + spec.hosts.length > MAX_NODES) {
      errors.push("节点数超过上限 " + MAX_NODES);
    }
    if (spec.links.length > MAX_LINKS) errors.push("链路数超过上限 " + MAX_LINKS);

    spec.switches.forEach(function (sw, i) {
      if (!NAME_RE.test(sw.name || "")) {
        errors.push("交换机名 " + (sw.name || "(空)") + " 不合法（字母开头，仅字母/数字/下划线，≤32 字符）");
      }
      if (names[sw.name]) errors.push("节点名重复：" + sw.name);
      names[sw.name] = true;
      if (!Number.isInteger(sw.dpid) || sw.dpid < 1) {
        errors.push("交换机 " + sw.name + " 的 dpid 必须是正整数");
      } else if (dpids[sw.dpid]) {
        errors.push("交换机 dpid 重复：" + sw.dpid);
      } else {
        dpids[sw.dpid] = true;
      }
      if (!isFinite(sw.x) || !isFinite(sw.y)) {
        errors.push("交换机 " + sw.name + " 缺少有效坐标");
      }
    });

    spec.hosts.forEach(function (host) {
      if (!NAME_RE.test(host.name || "")) {
        errors.push("主机名 " + (host.name || "(空)") + " 不合法");
      }
      if (names[host.name]) errors.push("节点名重复：" + host.name);
      names[host.name] = true;

      var m = IP_RE.exec(host.ip || "");
      var ipOk = false;
      if (m) {
        ipOk = true;
        for (var k = 1; k <= 4; k++) {
          if (Number(m[k]) > 255) ipOk = false;
        }
        if (Number(m[5]) > 32) ipOk = false;
      }
      if (!ipOk) errors.push("主机 " + host.name + " 的 IP 不合法（应形如 10.0.0.1/24）");
      else if (ips[host.ip]) errors.push("主机 IP 重复：" + host.ip);
      else ips[host.ip] = true;

      if (!MAC_RE.test(host.mac || "")) {
        errors.push("主机 " + host.name + " 的 MAC 不合法（应形如 00:00:00:00:00:01）");
      } else if (macs[host.mac.toLowerCase()]) {
        errors.push("主机 MAC 重复：" + host.mac);
      } else {
        macs[host.mac.toLowerCase()] = true;
      }
      if (!isFinite(host.x) || !isFinite(host.y)) {
        errors.push("主机 " + host.name + " 缺少有效坐标");
      }
    });

    var pairs = {};
    var degree = {};
    var usedPorts = {};
    spec.links.forEach(function (link, i) {
      var ra = nodeRole(spec, link.a);
      var rb = nodeRole(spec, link.b);
      if (!ra) errors.push("链路 " + (i + 1) + " 的端点不存在：" + link.a);
      if (!rb) errors.push("链路 " + (i + 1) + " 的端点不存在：" + link.b);
      if (ra && rb) {
        if (link.a === link.b) errors.push("链路不能连接节点自身：" + link.a);
        if (ra === "host" && rb === "host") {
          errors.push("主机之间不能直连：" + link.a + " - " + link.b);
        }
        var key = link.a < link.b ? link.a + "|" + link.b : link.b + "|" + link.a;
        if (pairs[key]) errors.push("重复链路：" + link.a + " - " + link.b);
        pairs[key] = true;
        ["a", "b"].forEach(function (end) {
          if (nodeRole(spec, link[end]) === "host") {
            degree[link[end]] = (degree[link[end]] || 0) + 1;
          }
        });
      }
      if (!(Number(link.bw) >= 1 && Number(link.bw) <= 1000)) {
        errors.push(link.a + " - " + link.b + " 的带宽必须在 1–1000 Mbps");
      }
      if (!(Number(link.delay_ms) >= 0 && Number(link.delay_ms) <= 1000)) {
        errors.push(link.a + " - " + link.b + " 的延迟必须在 0–1000 ms");
      }
      if (!(Number(link.loss) >= 0 && Number(link.loss) <= 1)) {
        errors.push(link.a + " - " + link.b + " 的丢包率必须在 0–1");
      }
      ["a", "b"].forEach(function (end) {
        var port = link["port_" + end];
        var node = link[end];
        if (port == null || port === "") return;
        if (!Number.isInteger(Number(port)) || Number(port) < 1 || Number(port) > 65535) {
          errors.push(node + " 的端口必须是 1–65535 的整数");
        } else {
          usedPorts[node] = usedPorts[node] || {};
          if (usedPorts[node][port]) errors.push(node + " 的端口 " + port + " 被重复使用");
          usedPorts[node][port] = true;
        }
      });
    });

    spec.hosts.forEach(function (host) {
      var d = degree[host.name] || 0;
      if (d !== 1) errors.push("主机 " + host.name + " 必须且只能有一条链路（当前 " + d + " 条）");
    });

    // 连通性：从第一台交换机出发
    if (spec.switches.length && spec.links.length) {
      var adj = {};
      spec.switches.concat(spec.hosts).forEach(function (n) { adj[n.name] = []; });
      spec.links.forEach(function (l) {
        if (adj[l.a] && adj[l.b]) {
          adj[l.a].push(l.b);
          adj[l.b].push(l.a);
        }
      });
      var start = spec.switches[0].name;
      var seen = {};
      seen[start] = true;
      var queue = [start];
      while (queue.length) {
        var cur = queue.shift();
        (adj[cur] || []).forEach(function (next) {
          if (!seen[next]) { seen[next] = true; queue.push(next); }
        });
      }
      var all = spec.switches.concat(spec.hosts).map(function (n) { return n.name; });
      var missing = all.filter(function (name) { return !seen[name]; });
      if (missing.length) errors.push("拓扑不连通，以下节点无法到达：" + missing.join(", "));
    } else if (spec.switches.length && spec.hosts.length) {
      errors.push("主机都还没有接入交换机");
    }

    return errors;
  }

  /* ------------------------------------------------------------ 端口分配 */
  function assignPorts(spec) {
    var used = {};
    spec.switches.concat(spec.hosts).forEach(function (n) { used[n.name] = {}; });
    spec.links.forEach(function (link) { link.port_a = null; link.port_b = null; });
    spec.links.forEach(function (link) {
      allocateLinkPorts(spec, link, used);
    });
  }

  // 只给一条新链路分端口，保留其它链路（含用户手改）的现有端口
  function allocateLinkPorts(spec, link, used) {
    if (!used) {
      used = {};
      spec.switches.concat(spec.hosts).forEach(function (n) { used[n.name] = {}; });
      spec.links.forEach(function (other) {
        if (other === link) return;
        ["a", "b"].forEach(function (end) {
          var port = other["port_" + end];
          if (port != null) {
            used[other[end]] = used[other[end]] || {};
            used[other[end]][port] = true;
          }
        });
      });
    }
    ["a", "b"].forEach(function (end) {
      var node = link[end];
      var port = 1;
      while (used[node] && used[node][port]) port += 1;
      link["port_" + end] = port;
      used[node] = used[node] || {};
      used[node][port] = true;
    });
  }

  /* ------------------------------------------------------------ 命名与默认值 */
  function nextIndex(items, prefix) {
    var max = 0;
    items.forEach(function (item) {
      var m = new RegExp("^" + prefix + "(\\d+)$").exec(item.name || "");
      if (m) max = Math.max(max, Number(m[1]));
    });
    return max + 1;
  }

  function nextDpid(spec) {
    var used = {};
    spec.switches.forEach(function (s) { used[s.dpid] = true; });
    var n = 1;
    while (used[n]) n += 1;
    return n;
  }

  function nextIp(spec) {
    var used = {};
    spec.hosts.forEach(function (h) { used[h.ip] = true; });
    for (var n = 1; n < 255; n++) {
      var ip = "10.0.0." + n + "/24";
      if (!used[ip]) return ip;
    }
    return "10.0.0.254/24";
  }

  function nextMac(spec) {
    var used = {};
    spec.hosts.forEach(function (h) { used[(h.mac || "").toLowerCase()] = true; });
    for (var n = 1; n < 256; n++) {
      var mac = "00:00:00:00:00:" + ("0" + n.toString(16)).slice(-2);
      if (!used[mac]) return mac;
    }
    return "00:00:00:00:01:00";
  }

  function addNode(kind, pos) {
    var spec = E.draft;
    if (spec.switches.length + spec.hosts.length >= MAX_NODES) {
      setErrors(["节点数已达上限 " + MAX_NODES]);
      return;
    }
    var before = clone(spec);
    if (kind === "switch") {
      var sn = "s" + nextIndex(spec.switches, "s");
      spec.switches.push({ name: sn, dpid: nextDpid(spec), x: pos.x, y: pos.y });
      E.selection = { type: "node", id: sn };
    } else {
      var hn = "h" + nextIndex(spec.hosts, "h");
      spec.hosts.push({
        name: hn, ip: nextIp(spec), mac: nextMac(spec), x: pos.x, y: pos.y
      });
      E.selection = { type: "node", id: hn };
    }
    commit(before);
  }

  function deleteNode(id) {
    var spec = E.draft;
    var links = spec.links.filter(function (l) { return l.a === id || l.b === id; });
    var role = nodeRole(spec, id);
    if (!role) return;
    if (role === "switch" && links.length) {
      var ok = window.confirm("删除交换机 " + id + " 会同时删除 " + links.length + " 条链路，继续？");
      if (!ok) return;
    }
    var before = clone(spec);
    spec.switches = spec.switches.filter(function (s) { return s.name !== id; });
    spec.hosts = spec.hosts.filter(function (h) { return h.name !== id; });
    spec.links = spec.links.filter(function (l) { return l.a !== id && l.b !== id; });
    if (E.selection && E.selection.id === id) E.selection = null;
    if (E.linkFrom === id) E.linkFrom = null;
    commit(before);
  }

  function deleteLink(id) {
    var spec = E.draft;
    var index = spec.links.findIndex(function (l) { return linkIdOf(l) === id; });
    if (index < 0) return;
    var before = clone(spec);
    spec.links.splice(index, 1);
    if (E.selection && E.selection.id === id) E.selection = null;
    commit(before);
  }

  function connectNodes(a, b) {
    var spec = E.draft;
    var ra = nodeRole(spec, a);
    var rb = nodeRole(spec, b);
    if (!ra || !rb) return;
    if (a === b) { setHint("不能连接节点自身"); return; }
    if (ra === "host" && rb === "host") { setHint("主机之间不能直连"); return; }
    if (ra === "host" && spec.links.some(function (l) { return l.a === a || l.b === a; })) {
      setHint("主机 " + a + " 已经接入交换机，每台主机只能有一条链路");
      return;
    }
    if (rb === "host" && spec.links.some(function (l) { return l.a === b || l.b === b; })) {
      setHint("主机 " + b + " 已经接入交换机，每台主机只能有一条链路");
      return;
    }
    if (findLink(spec, a, b)) { setHint("这两个节点之间已有链路"); return; }
    var before = clone(spec);
    var link = {
      a: a, b: b, port_a: null, port_b: null,
      bw: 100, delay_ms: 2, loss: 0
    };
    allocateLinkPorts(spec, link);
    spec.links.push(link);
    E.selection = { type: "link", id: linkIdOf(link) };
    E.linkFrom = null;
    commit(before);
    setHint(TOOL_HINT.link);
  }

  /* ------------------------------------------------------------ 变更提交 */
  function pushUndo(snapshot) {
    E.undo.push(snapshot);
    if (E.undo.length > 50) E.undo.shift();
    E.redo = [];
  }

  function commit(before) {
    if (JSON.stringify(before) === JSON.stringify(E.draft)) {
      renderAll();
      return;
    }
    pushUndo(before);
    E.dirty = JSON.stringify(E.draft) !== E.baseline;
    saveDraft();
    renderAll();
  }

  function saveDraft() {
    clearTimeout(E.saveTimer);
    E.saveTimer = setTimeout(function () {
      try {
        localStorage.setItem(DRAFT_KEY, JSON.stringify({
          ts: Date.now(), spec: E.draft,
          sourceFile: E.sourceFile || null,
          sourcePath: E.sourcePath || ""
        }));
      } catch (err) { /* 隐私模式等场景忽略 */ }
    }, 250);
  }

  function loadSaved() {
    try {
      var raw = localStorage.getItem(DRAFT_KEY);
      if (!raw) return null;
      var data = JSON.parse(raw);
      if (!data || !data.spec || !Array.isArray(data.spec.switches)) return null;
      return data;
    } catch (err) {
      return null;
    }
  }

  /* ------------------------------------------------------------ 渲染面板 */
  function setHint(text) {
    var el = $("#editorHint");
    if (el) el.textContent = text;
  }

  function setErrors(errors, ok) {
    var el = $("#edErrors");
    if (!el) return;
    if (!errors || !errors.length) {
      if (ok) {
        el.textContent = "校验通过，可以应用。";
        el.classList.add("ok");
        show(el, true);
      } else {
        show(el, false);
        el.classList.remove("ok");
      }
      return;
    }
    el.textContent = errors.slice(0, 8).join("\n") +
      (errors.length > 8 ? "\n… 还有 " + (errors.length - 8) + " 条" : "");
    el.classList.remove("ok");
    show(el, true);
  }

  function renderStats() {
    var spec = E.draft;
    var el = $("#edStats");
    if (!el) return;
    el.innerHTML =
      statHtml(spec.switches.length, "交换机") +
      statHtml(spec.hosts.length, "主机") +
      statHtml(spec.links.length, "链路");
  }

  function statHtml(value, label) {
    return '<span class="editor-stat"><b>' + value + "</b><span>" + label + "</span></span>";
  }

  function renderName() {
    var el = $("#edName");
    if (el && el.value !== E.draft.name) el.value = E.draft.name;
    var title = $("#edTitle");
    if (title) title.textContent = E.draft.name || "未命名";
  }

  function renderDirty() {
    var el = $("#edDirty");
    if (el) show(el, Boolean(E.dirty));
    var undo = $("#editorUndo");
    var redo = $("#editorRedo");
    if (undo) undo.disabled = E.undo.length === 0;
    if (redo) redo.disabled = E.redo.length === 0;
  }

  function renderSourceNote() {
    var el = $("#edSourceNote");
    if (!el) return;
    if (E.sourceFile) {
      el.textContent = "来源：" + (E.sourcePath || E.sourceFile);
      el.title = E.sourcePath || E.sourceFile;
    } else {
      el.textContent = "来源：未保存草稿（应用时自动另存）";
      el.removeAttribute("title");
    }
  }

  function setSourceFile(file, absPath) {
    E.sourceFile = file || null;
    E.sourcePath = absPath || "";
    saveDraft();
    renderSourceNote();
  }

  function renderProps() {
    var wrap = $("#edProps");
    if (!wrap) return;
    var sel = E.selection;
    if (!sel) {
      wrap.innerHTML = '<p class="editor-empty">在画布上选中节点或链路以编辑属性。</p>';
      return;
    }
    var spec = E.draft;
    if (sel.type === "node") {
      var sw = spec.switches.filter(function (s) { return s.name === sel.id; })[0];
      var host = spec.hosts.filter(function (h) { return h.name === sel.id; })[0];
      if (!sw && !host) { E.selection = null; renderProps(); return; }
      if (sw) {
        wrap.innerHTML =
          '<div class="editor-props-title">交换机 ' + esc(sw.name) + '<span>节点</span></div>' +
          '<div class="editor-props">' +
            fieldHtml("名称", "name", sw.name, "text") +
            fieldHtml("DPID", "dpid", sw.dpid, "number", "1") +
            '<div class="editor-row">' +
              fieldHtml("X", "x", Math.round(sw.x), "number") +
              fieldHtml("Y", "y", Math.round(sw.y), "number") +
            "</div>" +
            '<div class="editor-note">接入主机：' +
              (spec.hosts.filter(function (h) {
                return spec.links.some(function (l) {
                  return (l.a === h.name && l.b === sw.name) || (l.b === h.name && l.a === sw.name);
                });
              }).map(function (h) { return esc(h.name); }).join(", ") || "无") +
            "</div>" +
          "</div>";
      } else {
        var link = spec.links.filter(function (l) { return l.a === host.name || l.b === host.name; })[0];
        var attach = "未接入";
        if (link) {
          var peer = link.a === host.name ? link.b : link.a;
          var port = link.a === host.name ? link.port_a : link.port_b;
          attach = peer + " 的端口 " + port;
        }
        wrap.innerHTML =
          '<div class="editor-props-title">主机 ' + esc(host.name) + '<span>节点</span></div>' +
          '<div class="editor-props">' +
            fieldHtml("名称", "name", host.name, "text") +
            fieldHtml("IP（CIDR）", "ip", host.ip, "text") +
            fieldHtml("MAC", "mac", host.mac, "text") +
            '<div class="editor-row">' +
              fieldHtml("X", "x", Math.round(host.x), "number") +
              fieldHtml("Y", "y", Math.round(host.y), "number") +
            "</div>" +
            '<div class="editor-note">接入：' + esc(attach) + "</div>" +
          "</div>";
      }
      return;
    }

    var target = spec.links.filter(function (l) { return linkIdOf(l) === sel.id; })[0];
    if (!target) { E.selection = null; renderProps(); return; }
    var from = target.a;
    var to = target.b;
    wrap.innerHTML =
      '<div class="editor-props-title">' + esc(from) + " ⇄ " + esc(to) + '<span>链路</span></div>' +
      '<div class="editor-props">' +
        '<div class="editor-row">' +
          fieldHtml(from + " 端口", "port_a", target.port_a, "number", "1") +
          fieldHtml(to + " 端口", "port_b", target.port_b, "number", "1") +
        "</div>" +
        fieldHtml("带宽（Mbps）", "bw", target.bw, "number", "1") +
        fieldHtml("延迟（ms）", "delay_ms", target.delay_ms, "number", "0.1") +
        fieldHtml("丢包率（0–1）", "loss", target.loss, "number", "0.001") +
      "</div>";
  }

  function esc(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fieldHtml(label, field, value, type, step) {
    return '<label>' + esc(label) +
      '<input data-field="' + field + '" type="' + type + '"' +
      (step ? ' step="' + step + '"' : "") +
      ' value="' + esc(value == null ? "" : value) + '">' +
      "</label>";
  }

  function renderSelectionVisual() {
    var net = B.getNetwork ? B.getNetwork() : (window.__demo && window.__demo.network);
    if (!net || !E.selection) {
      if (net) { net.unselectAll(); }
      return;
    }
    if (E.selection.type === "node") net.selectNodes([E.selection.id]);
    else net.selectEdges([E.selection.id]);
  }

  function renderAll() {
    E.dirty = JSON.stringify(E.draft) !== E.baseline;
    renderName();
    renderStats();
    renderDirty();
    renderSourceNote();
    renderProps();
    setErrors(validate(E.draft));
    B.render(E.draft);
    renderSelectionVisual();
    var apply = $("#editorApply");
    if (apply) apply.disabled = E.applying;
  }

  /* ------------------------------------------------------------ 属性编辑 */
  function applyField(field, value) {
    var spec = E.draft;
    var sel = E.selection;
    if (!sel) return;
    if (sel.type === "node") {
      var sw = spec.switches.filter(function (s) { return s.name === sel.id; })[0];
      var host = spec.hosts.filter(function (h) { return h.name === sel.id; })[0];
      var node = sw || host;
      if (!node) return;
      if (field === "name") {
        var next = String(value || "").trim();
        if (!next) return;
        if (next !== node.name) {
          var old = node.name;
          spec.links.forEach(function (l) {
            if (l.a === old) l.a = next;
            if (l.b === old) l.b = next;
          });
          if (E.linkFrom === old) E.linkFrom = next;
          node.name = next;
          sel.id = next;
        }
      } else if (field === "x" || field === "y") {
        node[field] = Number(value);
      } else if (field === "dpid") {
        node.dpid = value === "" ? null : Number(value);
      } else if (field === "ip" || field === "mac") {
        node[field] = String(value || "");
      }
    } else {
      var link = spec.links.filter(function (l) { return linkIdOf(l) === sel.id; })[0];
      if (!link) return;
      if (field === "port_a" || field === "port_b" || field === "bw" ||
          field === "delay_ms" || field === "loss") {
        link[field] = value === "" ? (field === "port_a" || field === "port_b" ? null : 0) : Number(value);
      }
    }
  }

  function onPropInput(e) {
    var input = e.target.closest("input[data-field]");
    if (!input) return;
    applyField(input.dataset.field, input.value);
    if (input.dataset.field === "x" || input.dataset.field === "y") {
      var sel = E.selection;
      if (sel && sel.type === "node") {
        var node = E.draft.switches.filter(function (s) { return s.name === sel.id; })[0] ||
                   E.draft.hosts.filter(function (h) { return h.name === sel.id; })[0];
        if (node) B.moveNodes([{ id: node.name, x: node.x, y: node.y }]);
      }
    }
    setErrors(validate(E.draft));
    renderStats();
  }

  function onPropChange(e) {
    var input = e.target.closest("input[data-field]");
    if (!input) return;
    var before = E.propBefore;
    E.propBefore = null;
    if (before && JSON.stringify(before) !== JSON.stringify(E.draft)) {
      pushUndo(before);
      E.dirty = true;
      saveDraft();
    }
    renderAll();
  }

  function onPropFocus() {
    if (!E.active) return;
    E.propBefore = clone(E.draft);
  }

  /* ------------------------------------------------------------ 画布交互 */
  function canvasPoint(p) {
    var net = window.__demo && window.__demo.network;
    var dom = p && p.pointer && p.pointer.DOM;
    if (net && dom) {
      try { return net.DOMtoCanvas({ x: dom.x, y: dom.y }); } catch (err) { /* ignore */ }
    }
    return { x: 400, y: 300 };
  }

  function onCanvasClick(p) {
    if (!E.active) return;
    var net = window.__demo && window.__demo.network;
    var nodeId = p.nodes && p.nodes[0];
    var edgeId = p.edges && p.edges[0];
    if (!edgeId && p.pointer && net) {
      try { edgeId = net.getEdgeAt(p.pointer.DOM); } catch (err) { edgeId = null; }
    }
    if (edgeId && String(edgeId).indexOf("ov:") === 0) edgeId = null;

    if (E.tool === "select") {
      if (nodeId) select({ type: "node", id: nodeId });
      else if (edgeId) select({ type: "link", id: edgeId });
      else select(null);
      return;
    }
    if (E.tool === "switch" || E.tool === "host") {
      if (nodeId || edgeId) return;
      addNode(E.tool, canvasPoint(p));
      return;
    }
    if (E.tool === "link") {
      if (!nodeId) return;
      if (!E.linkFrom) {
        E.linkFrom = nodeId;
        setHint("已选 " + nodeId + "，再点击另一个节点");
        if (net) net.selectNodes([nodeId]);
        return;
      }
      connectNodes(E.linkFrom, nodeId);
      resetLinkSelection();
      return;
    }
    if (E.tool === "delete") {
      if (nodeId) deleteNode(nodeId);
      else if (edgeId) deleteLink(edgeId);
    }
  }

  function select(sel) {
    E.selection = sel;
    renderProps();
    renderSelectionVisual();
  }

  function resetLinkSelection() {
    E.linkFrom = null;
    setHint(TOOL_HINT.link);
    var net = window.__demo && window.__demo.network;
    if (net && !E.selection) net.unselectAll();
  }

  function onDragStart() {
    if (E.active) E.dragBefore = clone(E.draft);
  }

  function onDragEnd(list) {
    if (!E.active || !list || !list.length) return;
    var changed = false;
    list.forEach(function (item) {
      var node = E.draft.switches.filter(function (s) { return s.name === item.id; })[0] ||
                 E.draft.hosts.filter(function (h) { return h.name === item.id; })[0];
      if (node) {
        node.x = Math.round(item.x);
        node.y = Math.round(item.y);
        changed = true;
      }
    });
    if (!changed) return;
    if (E.dragBefore && JSON.stringify(E.dragBefore) !== JSON.stringify(E.draft)) {
      pushUndo(E.dragBefore);
      E.dirty = true;
      saveDraft();
      renderProps();
      renderDirty();
    }
    E.dragBefore = null;
  }

  /* ------------------------------------------------------------ 布局 */
  function autoLayoutDraft() {
    var spec = E.draft;
    if (!spec.switches.length) return;
    var before = clone(spec);
    var cols = Math.ceil(Math.sqrt(spec.switches.length));
    var gapX = 180, gapY = 160, baseX = 240, baseY = 180;
    var pos = {};
    spec.switches.forEach(function (s, i) {
      s.x = baseX + (i % cols) * gapX;
      s.y = baseY + Math.floor(i / cols) * gapY;
      pos[s.name] = s;
    });
    var perSwitch = {};
    spec.hosts.forEach(function (h, i) {
      var link = spec.links.filter(function (l) {
        return l.a === h.name || l.b === h.name;
      })[0];
      var swName = link ? (link.a === h.name ? link.b : link.a) : null;
      var sw = pos[swName];
      if (!sw) {
        h.x = baseX + (i % cols) * gapX;
        h.y = baseY - 100;
        return;
      }
      var k = perSwitch[swName] = (perSwitch[swName] || 0);
      perSwitch[swName] += 1;
      h.x = sw.x - 70 + (k % 3) * 70;
      h.y = sw.y + 78 + Math.floor(k / 3) * 44;
    });
    commit(before);
  }

  function roundDraftCoords() {
    var before = clone(E.draft);
    E.draft.switches.forEach(function (s) {
      s.x = Math.round(Number(s.x) || 0);
      s.y = Math.round(Number(s.y) || 0);
    });
    E.draft.hosts.forEach(function (h) {
      h.x = Math.round(Number(h.x) || 0);
      h.y = Math.round(Number(h.y) || 0);
    });
    commit(before);
  }

  /* 一键散开布局：纯前端一次性力导向计算（Fruchterman–Reingold）。
     不启用 vis 物理引擎、不挂 requestAnimationFrame 循环——算完写坐标即结束。
     O(n²) 斥力，节点上限 64，迭代 140–320 次，实测毫秒级。 */
  function spreadLayoutDraft() {
    if (!E.active) return;
    var items = E.draft.switches.concat(E.draft.hosts);
    var n = items.length;
    if (n < 2) { setHint("至少需要 2 个节点才能散开布局"); return; }
    var before = clone(E.draft);
    var idx = {};
    items.forEach(function (node, i) { idx[node.name] = i; });

    // 初始位置：沿用草稿坐标；缺失或全部重合时按圆周铺开，避免退化
    var pos = items.map(function (node, i) {
      var x = Number(node.x), y = Number(node.y);
      if (!isFinite(x) || !isFinite(y)) return null;
      return { x: x, y: y };
    });
    var same = pos.every(function (p) {
      return p && Math.abs(p.x - pos[0].x) < 0.5 && Math.abs(p.y - pos[0].y) < 0.5;
    });
    if (same || pos.some(function (p) { return !p; })) {
      pos = items.map(function (node, i) {
        var a = (i / n) * Math.PI * 2;
        return { x: 500 + Math.cos(a) * 300, y: 400 + Math.sin(a) * 300 };
      });
    }

    var edges = [];
    E.draft.links.forEach(function (l) {
      var a = idx[l.a], b = idx[l.b];
      if (a === undefined || b === undefined || a === b) return;
      edges.push([a, b]);
    });

    var CENTER_X = 500, CENTER_Y = 400;
    var GRAVITY = 0.012;                          // 向心引力系数（每轮）
    var k = Math.sqrt((1000 * 800) / n);          // 理想边长
    var temp = k * 0.55;                          // 初始步长
    var iterations = n <= 24 ? 400 : (n <= 48 ? 280 : 180);
    var disp = items.map(function () { return { x: 0, y: 0 }; });

    for (var it = 0; it < iterations; it++) {
      for (var i = 0; i < n; i++) { disp[i].x = 0; disp[i].y = 0; }

      // 斥力：所有节点两两互推
      for (var i2 = 0; i2 < n; i2++) {
        for (var j = i2 + 1; j < n; j++) {
          var dx = pos[i2].x - pos[j].x;
          var dy = pos[i2].y - pos[j].y;
          var d2 = dx * dx + dy * dy;
          if (d2 < 0.01) {
            // 完全重合：用下标生成确定性的微扰，结果可复现
            dx = (i2 - j) + 0.5;
            dy = (j - i2) + 0.5;
            d2 = dx * dx + dy * dy;
          }
          var d = Math.sqrt(d2);
          var f = (k * k) / d;
          var ux = dx / d, uy = dy / d;
          disp[i2].x += ux * f; disp[i2].y += uy * f;
          disp[j].x -= ux * f; disp[j].y -= uy * f;
        }
      }

      // 引力：每条链路把两端拉近
      for (var e = 0; e < edges.length; e++) {
        var a = edges[e][0], b = edges[e][1];
        var ex = pos[a].x - pos[b].x;
        var ey = pos[a].y - pos[b].y;
        var ed = Math.sqrt(ex * ex + ey * ey) || 0.01;
        var ef = (ed * ed) / k;
        var eux = ex / ed, euy = ey / ed;
        disp[a].x -= eux * ef; disp[a].y -= euy * ef;
        disp[b].x += eux * ef; disp[b].y += euy * ef;
      }

      // 向心引力：没有它，稀疏图会被边拉成一条细长蛇形并甩出画布
      for (var g = 0; g < n; g++) {
        disp[g].x += (CENTER_X - pos[g].x) * GRAVITY;
        disp[g].y += (CENTER_Y - pos[g].y) * GRAVITY;
      }

      // 位移限幅 + 线性降温
      for (var q = 0; q < n; q++) {
        var dl = Math.sqrt(disp[q].x * disp[q].x + disp[q].y * disp[q].y);
        if (dl > 0.001) {
          var lim = Math.min(dl, temp);
          pos[q].x += disp[q].x / dl * lim;
          pos[q].y += disp[q].y / dl * lim;
        }
      }
      temp = Math.max(0.5, temp * 0.985);
    }

    // 等比缩放 + 居中，保证结果落在固定画幅内（不同规模的拓扑看起来一致）
    var cx = 0, cy = 0;
    pos.forEach(function (p) { cx += p.x; cy += p.y; });
    cx /= n; cy /= n;
    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    pos.forEach(function (p) {
      minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x);
      minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y);
    });
    var spanX = Math.max(1, maxX - minX), spanY = Math.max(1, maxY - minY);
    var scale = Math.min(900 / spanX, 720 / spanY, 3);
    items.forEach(function (node, i) {
      node.x = Math.round((pos[i].x - cx) * scale + CENTER_X);
      node.y = Math.round((pos[i].y - cy) * scale + CENTER_Y);
    });
    commit(before);
    var net = B.getNetwork && B.getNetwork();
    if (net) requestAnimationFrame(function () { net.fit({ animation: false }); });
    setHint("已按一次性力导向计算重新排布（" + n + " 个节点，未启用物理引擎）");
  }

  /* ------------------------------------------------------------ 模板 */
  /* 按「模板形状 + 交换机数 + 主机数」生成草稿。
     模板只决定交换机怎么连，数量由两个输入框决定；主机按顺序轮转挂到各交换机，
     并围绕接入交换机呈扇形排开，避免全部叠在同一个点上。 */
  function buildTemplate(kind, nSwitches, nHosts) {
    var spec = {
      version: 1,
      name: "template-" + kind + "-" + nSwitches + "s" + nHosts + "h",
      switches: [], hosts: [], links: []
    };
    var i, c, r;
    var link = function (a, b) {
      spec.links.push({ a: a, b: b, bw: 100, delay_ms: 2, loss: 0 });
    };
    var sw = function (x, y) {
      var n = spec.switches.length + 1;
      var node = { name: "s" + n, dpid: n, x: Math.round(x), y: Math.round(y) };
      spec.switches.push(node);
      return node;
    };

    if (kind === "grid") {
      var cols = Math.ceil(Math.sqrt(nSwitches));
      cols = Math.min(cols, nSwitches);
      var rows = Math.ceil(nSwitches / cols);
      var gapX = nSwitches > 9 ? Math.max(110, 1100 / Math.max(1, cols - 1)) : 180;
      var gapY = nSwitches > 9 ? Math.max(100, 760 / Math.max(1, rows - 1)) : 150;
      var names = [];
      for (r = 0; r < rows; r++) {
        for (c = 0; c < cols; c++) {
          if (names.length >= nSwitches) break;
          var node = sw(180 + c * gapX, 160 + r * gapY);
          names.push(node.name);
        }
      }
      for (r = 0; r < rows; r++) {
        for (c = 0; c < cols - 1; c++) {
          var k = r * cols + c;
          if (k + 1 < names.length && names[k] && names[k + 1]) link(names[k], names[k + 1]);
        }
      }
      for (r = 0; r < rows - 1; r++) {
        for (c = 0; c < cols; c++) {
          var q = r * cols + c;
          if (q + cols < names.length && names[q] && names[q + cols]) {
            link(names[q], names[q + cols]);
          }
        }
      }
    } else if (kind === "ring") {
      var cx = 560, cy = 360;
      var rad = 150 + Math.min(nSwitches, 16) * 13;
      var ringNodes = [];
      for (i = 0; i < nSwitches; i++) {
        var angle = -Math.PI / 2 + i * 2 * Math.PI / nSwitches;
        ringNodes.push(sw(cx + rad * Math.cos(angle), cy + rad * Math.sin(angle)).name);
      }
      if (ringNodes.length > 1) {
        for (i = 0; i < ringNodes.length; i++) {
          link(ringNodes[i], ringNodes[(i + 1) % ringNodes.length]);
        }
      }
    } else if (kind === "star") {
      var center = sw(560, 340).name;
      var leaves = nSwitches - 1;
      var leafRad = Math.min(300, 70 + leaves * 26);
      for (i = 0; i < leaves; i++) {
        var a = -Math.PI / 2 + i * 2 * Math.PI / Math.max(1, leaves);
        var leaf = sw(560 + leafRad * Math.cos(a), 340 + leafRad * 0.78 * Math.sin(a)).name;
        link(center, leaf);
      }
    } else {
      var gap = nSwitches > 1 ? Math.min(200, 1080 / (nSwitches - 1)) : 0;
      var lineNodes = [];
      for (i = 0; i < nSwitches; i++) {
        lineNodes.push(sw(160 + i * gap, 360).name);
      }
      for (i = 0; i < lineNodes.length - 1; i++) link(lineNodes[i], lineNodes[i + 1]);
    }

    // 主机：按序号轮转分配到交换机，围绕接入交换机做扇形排布
    var swCount = spec.switches.length;
    var perSwitch = [];
    var assigned = [];
    for (i = 0; i < swCount; i++) {
      perSwitch.push(Math.max(0, Math.floor((nHosts - i - 1) / swCount) + 1));
      assigned.push(0);
    }
    for (i = 0; i < nHosts; i++) {
      var sIdx = i % swCount;
      var swNode = spec.switches[sIdx];
      var nth = assigned[sIdx]++;
      var m = perSwitch[sIdx];
      // 以「正下方」为中心左右扇形展开，扇角 0.55rad
      var a2 = Math.PI / 2 + (nth - (m - 1) / 2) * 0.55;
      var host = {
        name: "h" + (i + 1),
        ip: "10.0.0." + (i + 1) + "/24",
        mac: "00:00:00:00:00:" + ("0" + (i + 1).toString(16)).slice(-2),
        x: Math.round(swNode.x + Math.cos(a2) * 86),
        y: Math.round(swNode.y + Math.sin(a2) * 66)
      };
      spec.hosts.push(host);
      spec.links.push({ a: host.name, b: swNode.name, bw: 100, delay_ms: 2, loss: 0 });
    }

    assignPorts(spec);
    return spec;
  }

  function templateCounts() {
    var swEl = $("#edTplSwitches");
    var hostEl = $("#edTplHosts");
    var nSw = parseInt(swEl && swEl.value, 10);
    var nHost = parseInt(hostEl && hostEl.value, 10);
    if (!isFinite(nSw)) nSw = 9;
    if (!isFinite(nHost)) nHost = 9;
    nSw = Math.max(1, Math.min(63, nSw));
    nHost = Math.max(1, Math.min(63, nHost));
    if (nSw + nHost > 64) nHost = Math.max(1, 64 - nSw);
    if (swEl) swEl.value = String(nSw);
    if (hostEl) hostEl.value = String(nHost);
    return { switches: nSw, hosts: nHost };
  }

  function applyTemplate() {
    var kind = $("#edTemplate").value;
    var counts = templateCounts();
    var spec = buildTemplate(kind, counts.switches, counts.hosts);
    var before = clone(E.draft);
    E.draft = spec;
    E.sourceFile = null;
    E.sourcePath = "";
    E.selection = null;
    E.linkFrom = null;
    pushUndo(before);
    E.dirty = true;
    saveDraft();
    renderAll();
    setHint("已生成 " + kind + " 模板：" + counts.switches + " 台交换机 / "
            + counts.hosts + " 台主机（共 " + spec.links.length + " 条链路）");
  }

  /* ------------------------------------------------------------ AI 生成 */
  var AI = {
    configured: null,   // null = 尚未查询
    checking: false,
    checkedAt: 0,
    busy: false,
    model: ""
  };

  function setAiStatus(text, kind) {
    var el = $("#aiStatus");
    if (!el) return;
    el.textContent = text;
    el.classList.remove("is-busy", "is-ok", "is-error");
    if (kind) el.classList.add("is-" + kind);
  }

  function setAiHint(show) {
    var hint = $("#aiConfigHint");
    if (hint) hint.hidden = !show;
  }

  function setAiBusy(busy) {
    AI.busy = busy;
    var btn = $("#aiGenerate");
    if (btn) {
      btn.disabled = busy || AI.checking || AI.configured === false;
      btn.textContent = busy ? "生成中…" : "生成草稿";
    }
    var prompt = $("#aiPrompt");
    if (prompt) prompt.disabled = busy;
  }

  function loadAiStatus(force) {
    if (AI.checking) return;
    // 重复触发（打开编辑器 + 切到 AI 页签）只发一次；3 秒后允许重新检查。
    if (!force && AI.checkedAt && Date.now() - AI.checkedAt < 3000) return;
    AI.checking = true;
    AI.checkedAt = Date.now();
    setAiStatus("检查 DeepSeek 配置…", "busy");
    setAiBusy(AI.busy);
    api("/api/ai/status").then(function (data) {
      AI.checking = false;
      AI.configured = Boolean(data && data.configured);
      AI.model = (data && data.model) || "";
      if (AI.configured) {
        setAiStatus("已连接 " + (AI.model || "DeepSeek"), "ok");
      } else {
        setAiStatus("未配置 DEEPSEEK_API_KEY，生成已禁用", "error");
      }
      setAiHint(!AI.configured);
      setAiBusy(AI.busy);
    }).catch(function (err) {
      AI.checking = false;
      AI.configured = false;
      setAiStatus("无法读取 AI 状态：" + err.message, "error");
      setAiHint(false);
      setAiBusy(AI.busy);
    });
  }

  function fitCanvasSoon() {
    var net = B.getNetwork ? B.getNetwork()
      : (window.__demo && window.__demo.network);
    if (!net || !net.fit) return;
    setTimeout(function () {
      try { net.fit({ animation: false }); } catch (err) { /* 忽略 */ }
    }, 60);
  }

  function generateAiDraft() {
    if (AI.busy) return;
    var promptEl = $("#aiPrompt");
    var prompt = promptEl ? promptEl.value.trim() : "";
    if (!prompt) {
      setAiStatus("请先输入拓扑描述。", "error");
      if (promptEl) promptEl.focus();
      return;
    }
    if (AI.configured === null || AI.checking) {
      setAiStatus("正在检查 DeepSeek 配置，请稍候…", "busy");
      loadAiStatus(true);
      return;
    }
    if (AI.configured === false) {
      setAiStatus("未配置 DEEPSEEK_API_KEY，无法生成。", "error");
      loadAiStatus(true);
      return;
    }
    setAiBusy(true);
    setAiStatus("正在请求 DeepSeek…（通常 5–30 秒）", "busy");
    api("/api/ai/topology", { method: "POST", body: { prompt: prompt } }).then(function (data) {
      var spec = sanitizeSpec((data && data.spec) || {});
      var before = clone(E.draft);
      E.draft = spec;
      E.sourceFile = null;
      E.sourcePath = "";
      E.selection = null;
      E.linkFrom = null;
      pushUndo(before);
      E.dirty = true;
      saveDraft();
      renderAll();
      fitCanvasSoon();
      setHint("AI 已生成草稿（未应用）；确认拓扑后点「应用至 Mininet」");
      var notes = ["已生成草稿（未应用）"];
      if (data && data.repaired) notes.push("模型首次输出不合法，已自动修复");
      if (data && data.usage && data.usage.total_tokens) {
        notes.push(data.usage.total_tokens + " tokens");
      }
      setAiStatus(notes.join(" · "), "ok");
    }).catch(function (err) {
      setAiStatus("生成失败：" + err.message, "error");
    }).then(function () {
      setAiBusy(false);
    });
  }

  /* ------------------------------------------------------------ 撤销 / 重做 */
  function undo() {
    if (!E.undo.length) return;
    E.redo.push(clone(E.draft));
    E.draft = E.undo.pop();
    E.selection = null;
    E.linkFrom = null;
    E.dirty = JSON.stringify(E.draft) !== E.baseline;
    saveDraft();
    renderAll();
  }

  function redo() {
    if (!E.redo.length) return;
    E.undo.push(clone(E.draft));
    E.draft = E.redo.pop();
    E.selection = null;
    E.linkFrom = null;
    E.dirty = JSON.stringify(E.draft) !== E.baseline;
    saveDraft();
    renderAll();
  }

  /* ------------------------------------------------------------ 导入 / 导出 */
  function exportSpec() {
    var blob = new Blob([JSON.stringify(E.draft, null, 2) + "\n"], { type: "application/json" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = (E.draft.name || "topology") + ".json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function saveToLibrary() {
    var errors = validate(E.draft);
    setErrors(errors);
    if (errors.length) {
      setHint("请先修正草稿中的错误，再保存到文件库");
      return;
    }
    var nameEl = $("#edLibName");
    var name = (nameEl && nameEl.value.trim()) || E.draft.name;
    var btn = $("#edSaveLib");
    if (btn) btn.disabled = true;
    remoteValidate().then(function (spec) {
      var before = clone(E.draft);
      E.draft = sanitizeSpec(spec);
      if (JSON.stringify(before) !== JSON.stringify(E.draft)) {
        pushUndo(before);
        E.dirty = true;
        saveDraft();
      }
      renderAll();
      var lib = window.__specLibrary;
      if (lib && lib.saveSpec) return lib.saveSpec(E.draft, name);
      return api("/api/specs/save", { method: "POST", body: { spec: E.draft, name: name } });
    }).then(function (saved) {
      if (!saved || !saved.file) throw new Error("服务端没有返回文件名");
      E.sourceFile = saved.file;
      E.sourcePath = saved.abs_path || "";
      saveDraft();
      renderSourceNote();
      setHint("已保存到文件库（未应用）：" + (saved.abs_path || saved.file));
      try {
        window.dispatchEvent(new CustomEvent("sdnviz:specs-changed"));
      } catch (err) { /* ignore */ }
      var lib = window.__specLibrary;
      if (lib && lib.refresh) lib.refresh();
    }).catch(function (err) {
      setErrors(["保存到文件库失败：" + err.message]);
    }).then(function () {
      if (btn) btn.disabled = false;
    });
  }

  function importFile(file) {
    var reader = new FileReader();
    reader.onload = function () {
      var raw = null;
      try { raw = JSON.parse(String(reader.result || "")); }
      catch (err) { setErrors(["JSON 解析失败：" + err.message]); return; }
      var before = clone(E.draft);
      E.draft = sanitizeSpec(raw);
      E.sourceFile = null;
      E.sourcePath = "";
      E.selection = null;
      E.linkFrom = null;
      pushUndo(before);
      E.dirty = true;
      saveDraft();
      renderAll();
      setHint("已导入 " + file.name + "，尚未应用到文件库");
    };
    reader.onerror = function () { setErrors(["读取文件失败"]); };
    reader.readAsText(file);
  }

  function fromLive() {
    api("/api/spec").then(function (data) {
      if (!data || !data.spec) throw new Error("接口没有返回 spec");
      var before = clone(E.draft);
      E.draft = sanitizeSpec(data.spec);
      E.sourceFile = data.file || null;
      E.sourcePath = data.abs_path || "";
      E.selection = null;
      E.linkFrom = null;
      pushUndo(before);
      E.dirty = true;
      saveDraft();
      renderAll();
      setHint("已从当前 Mininet 导入，尚未应用");
    }).catch(function (err) {
      setErrors(["从当前 Mininet 导入失败：" + err.message]);
    });
  }

  /* ------------------------------------------------------------ 校验 / 应用 */
  function remoteValidate() {
    return api("/api/spec/validate", { method: "POST", body: { spec: E.draft } })
      .then(function (data) { return data.spec; });
  }

  function validateNow() {
    var errors = validate(E.draft);
    setErrors(errors);
    if (errors.length) return;
    remoteValidate().then(function (spec) {
      var before = clone(E.draft);
      E.draft = sanitizeSpec(spec);
      if (JSON.stringify(before) !== JSON.stringify(E.draft)) {
        pushUndo(before);
        E.dirty = true;
        saveDraft();
      }
      renderAll();
      setErrors([], true);
      setHint("服务端校验通过");
    }).catch(function (err) {
      setErrors(["服务端校验失败：" + err.message]);
    });
  }

  function openApplyDialog() {
    var errors = validate(E.draft);
    setErrors(errors);
    if (errors.length) {
      setHint("请先修正草稿中的错误");
      return;
    }
    remoteValidate().then(function (spec) {
      var before = clone(E.draft);
      E.draft = sanitizeSpec(spec);
      if (JSON.stringify(before) !== JSON.stringify(E.draft)) {
        pushUndo(before);
        E.dirty = true;
        saveDraft();
      }
      renderAll();
      var dialog = $("#applyDialog");
      var summary = $("#applySummary");
      if (summary) {
        summary.textContent = "将应用「" + E.draft.name + "」：" +
          E.draft.switches.length + " 台交换机 / " +
          E.draft.hosts.length + " 台主机 / " +
          E.draft.links.length + " 条链路。";
      }
      var check = $("#applyConfirm");
      var go = $("#applyGo");
      if (check) check.checked = false;
      if (go) go.disabled = true;
      var progress = $("#applyProgress");
      if (progress) { progress.textContent = ""; show(progress, false); }
      E.dialogOpen = true;
      dialog.showModal();
    }).catch(function (err) {
      setErrors(["服务端校验失败：" + err.message]);
    });
  }

  function appendProgress(text) {
    var el = $("#applyProgress");
    if (!el) return;
    show(el, true);
    el.textContent = text;
  }

  function setApplying(on) {
    E.applying = on;
    var go = $("#applyGo");
    var check = $("#applyConfirm");
    var apply = $("#editorApply");
    if (go) go.disabled = on || !(check && check.checked);
    if (apply) apply.disabled = on;
    if (check) check.disabled = on;
  }

  function jobText(job) {
    if (!job) return "等待任务…";
    var lines = [];
    if (job.stage) lines.push("阶段：" + job.stage);
    if (job.status || job.state) lines.push("状态：" + (job.status || job.state));
    if (job.message) lines.push(job.message);
    if (job.error) lines.push("错误：" + (typeof job.error === "string" ? job.error : JSON.stringify(job.error)));
    if (Array.isArray(job.logs)) lines = lines.concat(job.logs);
    else if (Array.isArray(job.log)) lines = lines.concat(job.log);
    if (job.elapsed_ms != null) lines.push("用时：" + job.elapsed_ms + " ms");
    return lines.join("\n");
  }

  function isJobDone(job) {
    if (!job) return false;
    if (job.ok === false) return false;
    var state = String(job.status || job.state || "").toLowerCase();
    return job.ok === true && !job.job_id && !state
      ? true
      : /^(done|success|succeeded|completed|applied|finished)$/.test(state) ||
        job.done === true || job.success === true;
  }

  function isJobFailed(job) {
    if (!job) return false;
    var state = String(job.status || job.state || "").toLowerCase();
    return job.ok === false || /^(failed|error|rolled_back|rollback_failed|cancelled)$/.test(state);
  }

  function finishApply(job) {
    setApplying(false);
    E.dirty = false;
    E.baseline = JSON.stringify(E.draft);
    if (job && job.active_spec && job.active_spec.file) {
      E.sourceFile = job.active_spec.file;
      E.sourcePath = job.active_spec.abs_path || "";
    } else if (job && job.saved_file) {
      E.sourceFile = job.saved_file;
      E.sourcePath = job.saved_to || "";
    }
    saveDraft();
    if (job && job.saved_to) {
      appendProgress("已另存：" + job.saved_to);
    } else if (job && job.active_spec) {
      appendProgress("原文件未改动，当前生效：" +
        (job.active_spec.abs_path || job.active_spec.file || "—"));
    }
    var dialog = $("#applyDialog");
    if (dialog && E.dialogOpen) {
      E.dialogOpen = false;
      dialog.close();
    }
    exitEditorUI(true);
    setSrcStatusSafe("on", "拓扑已应用");
    try {
      window.dispatchEvent(new CustomEvent("sdnviz:specs-changed"));
    } catch (err) { /* 旧浏览器忽略 */ }
  }

  function pollApplyJob(jobId, attempt) {
    var n = attempt || 0;
    if (n > 240) { // 2 分钟
      setApplying(false);
      appendProgress("等待超时：任务 " + jobId + " 仍在运行，请稍后检查。");
      return;
    }
    api("/api/topology/apply/" + encodeURIComponent(jobId)).then(function (job) {
      appendProgress(jobText(job));
      if (isJobFailed(job)) {
        setApplying(false);
        appendProgress(jobText(job) + "\n应用失败：草稿已保留，可修正后重试。");
        return;
      }
      if (isJobDone(job)) {
        appendProgress(jobText(job) + "\n应用成功，正在恢复实时拓扑…");
        finishApply(job);
        return;
      }
      setTimeout(function () { pollApplyJob(jobId, n + 1); }, 500);
    }).catch(function (err) {
      setApplying(false);
      appendProgress("读取任务状态失败：" + err.message);
    });
  }

  function startApply() {
    if (E.applying) return;
    setApplying(true);
    appendProgress("正在提交重建任务…");
    api("/api/topology/apply", {
      method: "POST",
      body: { spec: E.draft, source_file: E.sourceFile || undefined }
    }).then(function (data) {
      if (data && data.job_id) {
        appendProgress("任务 " + data.job_id + " 已排队");
        pollApplyJob(data.job_id, 0);
        return;
      }
      if (data && (data.ok === false)) throw new Error(data.message || "应用失败");
      appendProgress("应用成功，正在恢复实时拓扑…");
      finishApply(data);
    }).catch(function (err) {
      setApplying(false);
      appendProgress("应用失败：" + err.message +
        "\n（若控制代理未运行或版本过旧，/api/topology/apply 会返回 404；以 CLI 模式运行时返回 409。）");
    });
  }

  function setSrcStatusSafe(kind, text) {
    var el = $("#srcStatus");
    var dot = $("#srcDot");
    if (el) el.textContent = text;
    if (dot) dot.classList.toggle("is-off", kind !== "on");
  }

  /* ------------------------------------------------------------ 进入 / 退出 */
  function setTool(tool) {
    E.tool = tool;
    E.linkFrom = null;
    $$("#editorPanel .editor-tools button").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.dataset.tool === tool);
    });
    setHint(TOOL_HINT[tool] || "");
    var net = window.__demo && window.__demo.network;
    if (net) net.unselectAll();
  }

  function openEditor(opts) {
    if (E.active) return Promise.resolve(true);
    var forced = opts && typeof opts === "object" && opts.spec ? opts : null;
    var saved = forced ? null : loadSaved();
    var apply = $("#editorApply");
    if (apply) apply.disabled = true;
    setHint("正在读取拓扑…");

    var fallbackLive = function () {
      return api("/api/spec").then(function (data) {
        return {
          spec: data.spec,
          file: data.file || null,
          absPath: data.abs_path || ""
        };
      });
    };

    var ready = forced
      ? Promise.resolve({
          spec: forced.spec,
          file: forced.sourceFile || forced.file || null,
          absPath: forced.sourcePath || forced.absPath || ""
        })
      : saved
        ? Promise.resolve({
            spec: saved.spec,
            file: saved.sourceFile || null,
            absPath: saved.sourcePath || ""
          })
        : fallbackLive().catch(function () {
            return { spec: emptySpec(), file: null, absPath: "" };
          });

    return ready.then(function (seed) {
      E.active = true;
      E.draft = sanitizeSpec(seed.spec);
      E.sourceFile = seed.file || null;
      E.sourcePath = seed.absPath || "";
      E.baseline = JSON.stringify(E.draft);
      E.dirty = false;
      E.undo = [];
      E.redo = [];
      E.selection = null;
      E.linkFrom = null;
      E.propBefore = null;
      E.dragBefore = null;
      E.applying = false;

      show($("#editorPanel"), true);
      applyEditorChrome();
      setTool("select");
      B.enter(E.draft);
      renderAll();
      if (forced) {
        setHint("已从文件库载入 " + (E.sourceFile || "拓扑") + "，尚未应用");
        $("#edNote").textContent = "已载入文件库文件。修改后可直接应用；结果与原文件不同会自动另存，原文件不会被覆盖。";
      } else if (saved) {
        setHint("已恢复本地草稿（" + new Date(saved.ts).toLocaleString() + "）");
        $("#edNote").textContent = "已恢复浏览器本地草稿。可从当前 Mininet 导入覆盖，或导出备份。";
      } else {
        setHint("已载入当前拓扑；修改完成后点「应用至 Mininet」");
        $("#edNote").textContent = "草稿自动保存在浏览器本地；应用成功后才切换当前生效文件，重启服务会回到启动基线。";
      }
      // 面板可见且内容渲染完再套用记忆坐标（隐藏时量不到尺寸）。
      B.applyPanelPosition("editor");
      requestAnimationFrame(function () { B.ensurePanelInView("editor"); });
      loadAiStatus();
      return true;
    });
  }

  /* 从文件库（或其他外部入口）强制载入一份 spec，绕过 localStorage 草稿优先。 */
  function openWithSpec(spec, meta) {
    meta = meta || {};
    if (!spec || typeof spec !== "object") {
      return Promise.reject(new Error("载入的拓扑为空"));
    }
    var file = meta.file || meta.sourceFile || null;
    var absPath = meta.absPath || meta.abs_path || meta.sourcePath || "";
    if (!E.active) {
      return openEditor({ spec: spec, sourceFile: file, sourcePath: absPath })
        .then(function (ok) {
          if (ok && meta.hint) setHint(meta.hint);
          return ok;
        });
    }
    var before = clone(E.draft);
    E.draft = sanitizeSpec(spec);
    E.sourceFile = file;
    E.sourcePath = absPath;
    E.selection = null;
    E.linkFrom = null;
    pushUndo(before);
    E.dirty = true;
    saveDraft();
    renderAll();
    fitCanvasSoon();
    setHint(meta.hint || ("已从文件库载入 " + (file || "拓扑") + "，尚未应用"));
    return Promise.resolve(true);
  }

  function openAtNode(id) {
    var p = openEditor();
    return Promise.resolve(p).then(function () {
      if (!E.active) return;
      var isSwitch = E.draft.switches.some(function (s) { return s.name === id; });
      var isHost = E.draft.hosts.some(function (h) { return h.name === id; });
      if (!isSwitch && !isHost) return;
      select({ type: "node", id: id });
      var net = window.__demo && window.__demo.network;
      if (net) {
        try { net.selectNodes([id]); } catch (err) { /* ignore */ }
      }
    });
  }

  function exitEditorUI(applied) {
    E.active = false;
    E.selection = null;
    E.linkFrom = null;
    E.dialogOpen = false;
    show($("#editorPanel"), false);
    B.exit();
    if (!applied) setHint(TOOL_HINT.select);
  }

  function closeEditor() {
    if (E.applying) {
      if (!window.confirm("重建任务正在运行，退出编辑不会停止任务。确定退出？")) return;
    }
    exitEditorUI(false);
  }

  /* ------------------------------------------------------------ 事件绑定 */
  function bind() {
    if (E.initialized) return;
    E.initialized = true;

    $("#editorOpen").addEventListener("click", openEditor);
    $("#editorClose").addEventListener("click", closeEditor);
    $("#editorUndo").addEventListener("click", undo);
    $("#editorRedo").addEventListener("click", redo);
    $("#editorValidate").addEventListener("click", validateNow);
    $("#editorApply").addEventListener("click", openApplyDialog);
    $("#edTemplateApply").addEventListener("click", applyTemplate);
    // 数量输入实时夹到合法范围，并在提示里显示当前总数
    ["#edTplSwitches", "#edTplHosts"].forEach(function (sel) {
      var el = $(sel);
      if (!el) return;
      el.addEventListener("change", function () {
        var counts = templateCounts();
        var note = $("#edTemplateNote");
        if (note) {
          note.textContent = "当前 " + counts.switches + " 台交换机 + "
            + counts.hosts + " 台主机 = " + (counts.switches + counts.hosts)
            + " 个节点（上限 64）；主机按顺序平均挂到各交换机下。";
        }
      });
    });
    if ($("#edLayoutReset")) {
      $("#edLayoutReset").addEventListener("click", autoLayoutDraft);
    }
    if ($("#edLayoutForce")) {
      $("#edLayoutForce").addEventListener("click", spreadLayoutDraft);
    }
    if ($("#edRoundCoords")) {
      $("#edRoundCoords").addEventListener("click", roundDraftCoords);
    }
    $("#aiGenerate").addEventListener("click", generateAiDraft);
    $("#aiPrompt").addEventListener("keydown", function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        generateAiDraft();
      }
    });
    $("#edExport").addEventListener("click", exportSpec);
    if ($("#edSaveLib")) {
      $("#edSaveLib").addEventListener("click", saveToLibrary);
    }
    $("#edFromLive").addEventListener("click", fromLive);
    $("#edImport").addEventListener("click", function () { $("#edFile").click(); });
    $("#edFile").addEventListener("change", function (e) {
      var file = e.target.files && e.target.files[0];
      if (file) importFile(file);
      e.target.value = "";
    });

    $$("#editorPanel .editor-tools button").forEach(function (btn) {
      btn.addEventListener("click", function () { setTool(btn.dataset.tool); });
    });

    /* 页签：点击切换，↑↓/←→ 键盘也能在页签之间移动 */
    $$("#editorPanel .editor-tab").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setEditorTab(btn.dataset.editorTab, true);
      });
      btn.addEventListener("keydown", function (e) {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
        e.preventDefault();
        var idx = EDITOR_TABS.indexOf(chrome.tab);
        var next = EDITOR_TABS[(idx + (e.key === "ArrowRight" ? 1 : -1) + EDITOR_TABS.length) % EDITOR_TABS.length];
        setEditorTab(next, true);
        var target = $('#editorPanel .editor-tab[data-editor-tab="' + next + '"]');
        if (target) target.focus();
      });
    });

    $("#editorCollapse").addEventListener("click", function () {
      setEditorCollapsed(!chrome.collapsed, true);
    });

    $("#edName").addEventListener("focus", onPropFocus);
    $("#edName").addEventListener("input", function (e) {
      E.draft.name = e.target.value;
      $("#edTitle").textContent = E.draft.name || "未命名";
      setErrors(validate(E.draft));
    });
    $("#edName").addEventListener("change", function () {
      var before = E.propBefore;
      E.propBefore = null;
      if (before && JSON.stringify(before) !== JSON.stringify(E.draft)) {
        pushUndo(before);
        E.dirty = true;
        saveDraft();
      }
      renderAll();
    });

    var props = $("#edProps");
    props.addEventListener("focusin", onPropFocus);
    props.addEventListener("input", onPropInput);
    props.addEventListener("change", onPropChange);

    $("#applyConfirm").addEventListener("change", function (e) {
      var go = $("#applyGo");
      if (go && !E.applying) go.disabled = !e.target.checked;
    });
    $("#applyGo").addEventListener("click", startApply);
    $("#applyDialog").addEventListener("close", function () { E.dialogOpen = false; });

    document.addEventListener("keydown", function (e) {
      if (!E.active) return;
      var tag = (e.target && e.target.tagName || "").toLowerCase();
      var typing = tag === "input" || tag === "textarea" || tag === "select";
      if ((e.ctrlKey || e.metaKey) && !e.altKey) {
        if (e.key.toLowerCase() === "z" && !typing) {
          e.preventDefault();
          if (e.shiftKey) redo(); else undo();
        } else if (e.key.toLowerCase() === "y" && !typing) {
          e.preventDefault();
          redo();
        }
        return;
      }
      if (e.key === "Escape" && !E.dialogOpen) {
        if (E.tool === "link" && E.linkFrom) {
          resetLinkSelection();
          e.preventDefault();
        } else if (E.selection) {
          select(null);
          e.preventDefault();
        }
      }
      if ((e.key === "Delete" || e.key === "Backspace") && !typing && E.selection) {
        e.preventDefault();
        if (E.selection.type === "node") deleteNode(E.selection.id);
        else deleteLink(E.selection.id);
      }
    });

    B.setClickHandler(onCanvasClick);
    B.setDragStartHandler(onDragStart);
    B.setDragHandler(onDragEnd);
  }

  bind();

  window.__editor = {
    get active() { return E.active; },
    get draft() { return E.draft; },
    get selection() { return E.selection; },
    get errors() { return E.active ? validate(E.draft) : []; },
    validate: function () { return validate(E.draft); },
    validateRemote: remoteValidate,
    validateNow: validateNow,
    open: openEditor,
    openAt: openAtNode,
    openWithSpec: openWithSpec,
    close: closeEditor,
    select: select,
    setTool: setTool,
    undo: undo,
    redo: redo,
    saveToLibrary: saveToLibrary,
    setSourceFile: setSourceFile,
    getSourceFile: function () { return E.sourceFile; },
    get sourceFile() { return E.sourceFile; },
    get sourcePath() { return E.sourcePath; },
    apply: openApplyDialog
  };
})();
