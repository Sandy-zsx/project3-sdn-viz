/* T32/T33：P3 算法与场景展示页。
   只读本地 static/data/p3_showcase/，不调用 Ryu/Mininet/P3。
   算法动画按所选拓扑 spec 动态生成，不自动播放、不循环。 */
(function () {
  "use strict";

  var $ = function (sel) { return document.querySelector(sel); };
  var $$ = function (sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); };
  var MANIFEST_URL = "/static/data/p3_showcase/index.json";
  var DATA_BASE = "/static/data/p3_showcase/";
  /* CUSTOM 示意剧本：连续 3 条流，每条占用所经链路 45% 容量。 */
  var FLOW_COUNT = 3;
  var FLOW_LOAD = 0.45;

  var ALGO_META = {
    spf: {
      title: "SPF · Dijkstra 最短路径",
      summary: "边权取静态代价（延迟 + 100×丢包 + 10/带宽），从源点逐步确定最小代价；目标第一次被确定时即为最短代价路径。",
      complexity: "O(E log V)（二叉堆）",
      pros: "简单、确定、时延低；控制器默认策略。",
      cons: "不感知实时负载，所有流挤向同一最短路，热点链路易拥塞。"
    },
    mst: {
      title: "MST · Kruskal 生成树",
      summary: "按静态代价升序考察链路，用并查集拒绝成环，得到覆盖全部交换机的生成树；再在树上找主机间路径。MST 优化的是整棵树的总代价，不是两点间最短路径。",
      complexity: "O(E log E) / 并查集近似 O(E α(V))",
      pros: "结构稳定、无环，避免广播风暴；树边天然复用。",
      cons: "树径可能明显绕远，不保证最短；不感知流量，单条树边仍可能成为瓶颈。"
    },
    custom: {
      title: "CUSTOM · 剩余带宽加权",
      summary: "连续下发 3 条示意流：每条流占用所经链路 45% 容量；每次下发前按 静态代价 × 带宽/残余带宽 重新计算，动态避开已占用链路。",
      complexity: "O(K · E log V)（K 为流数/权重更新次数）",
      pros: "避开拥塞、比 SPF 更均衡；适合在线负载感知。",
      cons: "逐流贪心、缺少全局重排；可能绕远或转移压力；45% 占用是示意值，非真实采集。"
    }
  };

  var S = {
    manifest: null,
    topologies: [],
    bundled: [],
    library: [],
    selected: null,
    spec: null,
    savedPos: {},
    needsFit: true,
    inspect: null,
    tipEdge: null,
    network: null,
    nodes: null,
    edges: null,
    tab: "algorithm",
    loading: false,
    error: "",
    history: {},
    historyLoading: false,
    load: "heavy",
    graph: null,
    endpoints: null,
    frame: null,
    weights: null,
    flowWeights: [],
    flowPhases: [],
    flowCount: FLOW_COUNT,
    activeFlow: 0,
    loadedUtil: {},
    distState: null,
    compare: {
      datasets: [], invalid: [], allDatasets: [], captureSignature: null,
      capturePinned: false, loading: false, error: "", disabled: false,
      strategies: ["spf", "custom"], charts: {}
    },
    limitation: {
      data: null, network: null, nodes: null, edges: null,
      edgeMap: null, index: 0, timer: null, playing: false, loading: false,
      strategy: "custom", scenarioId: null, loadSeq: 0
    },
    algo: "spf",
    speed: 1,
    steps: [],
    stepIndex: -1,
    playing: false,
    timer: null
  };

  function apiJson(url) {
    return fetch(url, { cache: "no-store" }).then(function (resp) {
      if (!resp.ok) throw new Error("HTTP " + resp.status + "：" + url);
      return resp.json();
    });
  }

  function isShowcase() {
    return document.body.classList.contains("is-showcase");
  }

  function reducedMotion() {
    return !!(window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function setStatus(text, isError) {
    var el = $("#showcaseCanvasNote");
    if (el) {
      el.textContent = text || "";
      el.classList.toggle("is-error", !!isError);
    }
  }

  function setState(text, running) {
    var el = $("#showcaseAlgoState");
    if (!el) return;
    el.textContent = text || "";
    el.classList.toggle("is-running", !!running);
  }

  function historyText(topo) {
    if (!topo || !topo.history || !topo.history.length) {
      return topo && topo.live_only ? "暂无本机采集" : "暂无历史数据";
    }
    return topo.history.length + " 组（" +
      topo.history.map(function (h) { return h.label || h.load || h.kind; }).join(" / ") +
      "）";
  }

  function fillSelector() {
    var sel = $("#showcaseTopo");
    if (!sel) return;
    sel.innerHTML = "";
    S.topologies.forEach(function (topo) {
      var opt = document.createElement("option");
      opt.value = topo.id;
      var n = (topo.history || []).length;
      var tags = [];
      if (topo.source === "library") tags.push("拓扑库");
      else tags.push("内置");
      if (topo.source === "bundled" && topo.library_file) tags.push("同步库");
      if (topo.active) tags.push("生效");
      if (topo.baseline) tags.push("基线");
      if (n) tags.push("历史 " + n + " 组");
      else if (topo.live_only) tags.push("暂无本机采集");
      else tags.push("暂无历史");
      if (topo.summary) {
        tags.push(topo.summary.n_switches + " 交换机/" +
          topo.summary.n_hosts + " 主机");
      }
      opt.textContent = topo.name + " · " + tags.join(" · ");
      sel.appendChild(opt);
    });
    if (S.selected) sel.value = S.selected.id;
  }

  function palette() {
    var d = window.__demo;
    if (d && d.palette) return d.palette();
    var css = getComputedStyle(document.documentElement);
    return {
      edge: css.getPropertyValue("--line-strong").trim() || "rgba(76,83,95,.24)",
      labelEdge: css.getPropertyValue("--text-muted").trim() || "#666"
    };
  }

  function iconFor(group, state) {
    var d = window.__demo;
    if (d && d.iconDataUri) return d.iconDataUri(group, state || "normal");
    return null;
  }

  function edgeIdFor(link, index) {
    return "e:" + link.a + "-" + link.b + ":" + index;
  }

  function basename(path) {
    return String(path || "").split("/").pop();
  }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;",
               '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  /* 拓扑库与内置离线包合并：内置条目保留历史，其余库文件只读载入。 */
  function mergeTopologies(bundled) {
    var list = (bundled || []).map(function (topo) {
      var item = Object.assign({}, topo);
      item.source = "bundled";
      return item;
    });
    var known = {};
    var infoByFile = {};
    (S.library || []).forEach(function (info) {
      if (info && info.file) infoByFile[info.file] = info;
    });
    list.forEach(function (topo) {
      var file = basename(topo.spec);
      known[file] = true;
      var info = infoByFile[file];
      if (info) {
        /* 内置条目仍保留打包历史，但 spec 优先读实时库文件，
           这样编辑器/库里的参数修改能直接进入算法演示。 */
        topo.library_file = info.file;
        topo.active = !!info.active;
        topo.baseline = !!info.baseline;
      }
    });
    (S.library || []).forEach(function (info) {
      if (!info || !info.valid || known[info.file]) return;
      known[info.file] = true;
      list.push({
        id: "lib:" + info.file,
        name: info.name || info.file,
        library_file: info.file,
        spec: null,
        signature: info.signature || null,
        source: "library",
        active: !!info.active,
        baseline: !!info.baseline,
        summary: info.summary || null,
        capabilities: { algorithm: true, compare: false, limitation: false },
        history: [],
        notes: "来自实时界面拓扑库：" + info.file +
          "（只读载入，算法演示按当前文件内容运行）。"
      });
    });
    return list;
  }

  function loadLibrary() {
    return apiJson("/api/specs").then(function (data) {
      S.library = (data.files || []).filter(function (info) {
        return info && info.valid;
      });
      return S.library;
    }).catch(function () {
      S.library = [];
      return [];
    });
  }

  function postJson(url, body) {
    return fetch(url, {
      method: "POST",
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (resp) {
      return resp.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) {}
        if (!resp.ok) {
          throw new Error((data && (data.message || data.error)) ||
            ("HTTP " + resp.status));
        }
        return data;
      });
    });
  }

  function fetchSpecFor(topo) {
    if (topo.library_file) {
      return postJson("/api/specs/load", { file: topo.library_file })
        .then(function (data) {
          if (!data || !data.spec) throw new Error("拓扑库返回空 spec");
          return data.spec;
        });
    }
    return apiJson(DATA_BASE + topo.spec);
  }

  function topoKey(topo) {
    if (!topo) return "";
    return topo.library_file ? "lib:" + topo.library_file : topo.id;
  }

  function readPositions(topo) {
    try {
      var all = JSON.parse(localStorage.getItem("sdnviz.showcase.positions") || "{}");
      return all[topoKey(topo)] || {};
    } catch (e) {
      return {};
    }
  }

  function writePositions(topo, positions) {
    try {
      var all = JSON.parse(localStorage.getItem("sdnviz.showcase.positions") || "{}");
      all[topoKey(topo)] = positions || {};
      localStorage.setItem("sdnviz.showcase.positions", JSON.stringify(all));
    } catch (e) {}
  }

  function savePositionsNow() {
    if (!S.network || !S.selected) return;
    var raw = S.network.getPositions();
    var out = {};
    Object.keys(raw).forEach(function (id) {
      out[id] = { x: Math.round(raw[id].x * 10) / 10,
                  y: Math.round(raw[id].y * 10) / 10 };
    });
    S.savedPos = out;
    writePositions(S.selected, out);
  }

  function resetLayout() {
    if (!S.selected) return;
    writePositions(S.selected, {});
    S.savedPos = {};
    S.needsFit = true;
    renderTopology();
  }

  function pairKey(a, b) {
    return a < b ? a + "|" + b : b + "|" + a;
  }

  function fmtPct(v) {
    return (Number(v) || 0).toFixed(2) + "%";
  }

  function fmtMbps(v) {
    if (v == null || !isFinite(v)) return "—";
    if (v >= 1) return Number(v).toFixed(2) + " Mbps";
    return Math.round(Number(v) * 1000) + " Kbps";
  }

  /* ------------------------------------------------------------------ *
   * 画布
   * ------------------------------------------------------------------ */
  function renderTopology() {
    if (!S.spec || !isShowcase()) return;
    var visLib = window.vis;
    var container = $("#showcaseCanvas");
    if (!visLib || !container) {
      setStatus("vis-network 未加载，无法绘制展示拓扑", true);
      return;
    }
    var P = palette();
    var nodeData = [];
    (S.spec.switches || []).forEach(function (s) {
      var img = iconFor("switch");
      var saved = S.savedPos && S.savedPos[s.name];
      nodeData.push({
        id: s.name, label: s.name, group: "switch",
        x: Number(saved ? saved.x : s.x), y: Number(saved ? saved.y : s.y),
        fixed: false,
        shape: img ? "image" : "dot",
        image: img || undefined,
        size: img ? 30 : 14,
        font: { color: P.nodeLabel || P.labelEdge, size: 11,
                face: "DejaVu Sans Mono" }
      });
    });
    (S.spec.hosts || []).forEach(function (h) {
      var img = iconFor("host");
      var saved = S.savedPos && S.savedPos[h.name];
      nodeData.push({
        id: h.name, label: h.name, group: "host",
        x: Number(saved ? saved.x : h.x), y: Number(saved ? saved.y : h.y),
        fixed: false,
        shape: img ? "image" : "dot",
        image: img || undefined,
        size: img ? 22 : 12,
        font: { color: P.nodeLabel || P.labelEdge, size: 10,
                face: "DejaVu Sans Mono" }
      });
    });
    var edgeData = (S.spec.links || []).map(function (l, i) {
      return {
        id: edgeIdFor(l, i),
        from: l.a, to: l.b,
        color: { color: P.edge, highlight: P.edge },
        width: 1.6,
        label: " ",
        font: { color: P.labelEdge, size: 9, face: "DejaVu Sans Mono",
                background: P.labelHalo },
        smooth: { enabled: true, type: "continuous", roundness: 0.42 },
        arrows: { to: { enabled: false } }
      };
    });

    if (!S.network) {
      S.nodes = new visLib.DataSet(nodeData);
      S.edges = new visLib.DataSet(edgeData);
      S.network = new visLib.Network(container, { nodes: S.nodes, edges: S.edges }, {
        physics: { enabled: false },
        interaction: { dragNodes: true, dragView: true, hover: true,
                       tooltipDelay: 999999 },
        nodes: { borderWidth: 0 },
        edges: { selectionWidth: 0 }
      });
      S.network.on("dragStart", function () {
        var wrap = container.parentElement;
        if (wrap) wrap.classList.add("dragging");
        hideEdgeTip();
      });
      S.network.on("dragEnd", function (params) {
        var wrap = container.parentElement;
        if (wrap) wrap.classList.remove("dragging");
        if (params && params.nodes && params.nodes.length) savePositionsNow();
      });
      S.network.on("click", function (params) {
        if (params && params.nodes && params.nodes.length) {
          showShowcaseNode(params.nodes[0]);
        } else if (params && params.edges && params.edges.length) {
          showShowcaseEdge(params.edges[0]);
        } else {
          hideShowcaseInspect();
        }
        hideEdgeTip();
      });
      S.network.on("hoverEdge", function (params) {
        if (params && params.edge) showEdgeTip(params.edge, params.pointer);
      });
      S.network.on("blurEdge", hideEdgeTip);
      S.network.on("hoverNode", function (params) {
        if (params && params.node) showNodeTips(params.node, params.pointer);
      });
      S.network.on("blurNode", hideEdgeTip);
      var ro = new ResizeObserver(function () {
        if (!S.network || !isShowcase()) return;
        clearTimeout(S._resizeTimer);
        S._resizeTimer = setTimeout(function () {
          S.network.setSize("100%", "100%");
          S.network.redraw();
        }, 140);
      });
      ro.observe(container);
    } else {
      S.nodes.clear();
      S.edges.clear();
      S.nodes.add(nodeData);
      S.edges.add(edgeData);
    }
    requestAnimationFrame(function () {
      if (!S.network) return;
      S.network.setSize("100%", "100%");
      if (S.needsFit) {
        S.network.fit({ animation: false });
        S.needsFit = false;
      }
      applyStepView(S.stepIndex);
      refreshInspect();
      S.network.redraw();
    });
  }

  /* ------------------------------------------------------------------ *
   * 图结构 / 端点 / 算法
   * ------------------------------------------------------------------ */
  function graphOf(spec) {
    if (!spec) return null;
    var nodes = {};
    var adj = {};
    (spec.switches || []).forEach(function (s) {
      nodes[s.name] = { id: s.name, group: "switch" };
      adj[s.name] = [];
    });
    (spec.hosts || []).forEach(function (h) {
      nodes[h.name] = { id: h.name, group: "host" };
      adj[h.name] = [];
    });
    var edges = (spec.links || []).map(function (l, i) {
      return {
        id: edgeIdFor(l, i),
        a: l.a, b: l.b,
        port_a: l.port_a,
        port_b: l.port_b,
        bw: Number(l.bw) || 10,
        delay: Number(l.delay_ms) || 0,
        loss: Number(l.loss) || 0
      };
    }).filter(function (e) {
      return !!(nodes[e.a] && nodes[e.b]);
    });
    edges.forEach(function (e) {
      adj[e.a].push(e);
      adj[e.b].push(e);
    });
    Object.keys(adj).forEach(function (id) {
      adj[id].sort(function (x, y) {
        var ox = x.a === id ? x.b : x.a;
        var oy = y.a === id ? y.b : y.a;
        return ox.localeCompare(oy);
      });
    });
    return { nodes: nodes, edges: edges, adj: adj };
  }

  function edgeBetween(G, a, b) {
    var list = (G && G.adj[a]) || [];
    for (var i = 0; i < list.length; i++) {
      var e = list[i];
      if ((e.a === a && e.b === b) || (e.a === b && e.b === a)) return e;
    }
    return null;
  }

  /* SPF/MST 的静态代价：延迟(ms) + 100×丢包率 + 10/带宽(Mbps)。
     单位不是物理毫秒，只用于同拓扑内比较。 */
  function staticCost(edge) {
    return (Number(edge.delay) || 0) +
      100 * (Number(edge.loss) || 0) +
      10 / (Number(edge.bw) || 10);
  }

  function bfsHops(G, src, dst) {
    var seen = {};
    var queue = [{ id: src, d: 0 }];
    seen[src] = true;
    while (queue.length) {
      var cur = queue.shift();
      if (cur.id === dst) return cur.d;
      (G.adj[cur.id] || []).forEach(function (e) {
        var other = e.a === cur.id ? e.b : e.a;
        if (seen[other]) return;
        seen[other] = true;
        queue.push({ id: other, d: cur.d + 1 });
      });
    }
    return null;
  }

  /* 等权图的最短路径条数（SPF 说明用）。仅在静态代价全部相同时调用。 */
  function countShortestPaths(G, src, dst) {
    var dist = {};
    var ways = {};
    var queue = [src];
    Object.keys(G.nodes).forEach(function (id) { dist[id] = Infinity; ways[id] = 0; });
    dist[src] = 0;
    ways[src] = 1;
    while (queue.length) {
      var cur = queue.shift();
      (G.adj[cur] || []).forEach(function (e) {
        var other = e.a === cur ? e.b : e.a;
        if (dist[other] > dist[cur] + 1) {
          dist[other] = dist[cur] + 1;
          ways[other] = ways[cur];
          queue.push(other);
        } else if (dist[other] === dist[cur] + 1) {
          ways[other] += ways[cur];
        }
      });
    }
    return isFinite(dist[dst]) ? ways[dst] : null;
  }

  function findEndpoints(spec) {
    var hosts = ((spec && spec.hosts) || []).map(function (h) { return h.name; });
    if (hosts.length < 2) return null;
    var src = null;
    var dst = null;
    if (hosts.indexOf("h1") >= 0) src = "h1";
    if (hosts.indexOf("h4") >= 0) {
      dst = "h4";
      if (src === dst) dst = null;
    }
    if (!src || !dst) {
      for (var i = 0; i < hosts.length; i++) {
        if (!src && hosts[i] !== dst) src = hosts[i];
        else if (src && !dst && hosts[i] !== src) dst = hosts[i];
        if (src && dst) break;
      }
    }
    if (!src || !dst) return null;
    return { src: src, dst: dst };
  }

  function hostSwitch(G, host) {
    var list = (G && G.adj[host]) || [];
    for (var i = 0; i < list.length; i++) {
      var e = list[i];
      if (e.a === host) return e.b;
      if (e.b === host) return e.a;
    }
    return null;
  }

  function fmtDist(v, mode) {
    if (!isFinite(v)) return "∞";
    return (mode === "custom" || mode === "spf")
      ? Number(v).toFixed(2)
      : String(Math.round(v));
  }

  function runDijkstra(G, src, dst, weights, mode, steps) {
    var ids = Object.keys(G.nodes);
    var dist = {};
    var prev = {};
    var done = {};
    ids.forEach(function (id) { dist[id] = Infinity; });
    if (!(src in dist) || !(dst in dist)) {
      steps.push({ kind: "error", text: "演示端点不在当前拓扑中。" });
      return null;
    }
    dist[src] = 0;
    function frontier() {
      var out = [];
      ids.forEach(function (id) {
        if (done[id] || !isFinite(dist[id])) return;
        out.push({ id: id, dist: dist[id] });
      });
      out.sort(function (x, y) {
        if (Math.abs(x.dist - y.dist) > 1e-12) return x.dist - y.dist;
        return x.id.localeCompare(y.id);
      });
      return out;
    }
    while (true) {
      /* 每一轮真正的 Dijkstra 步骤：在“所有未确定节点”里选距离最小者，
         而不是按邻接顺序或节点编号访问。把候选队列一起写进步骤，
         动画和逐帧面板可直接核对。 */
      var candidates = frontier();
      if (!candidates.length) break;
      var cur = candidates[0].id;
      done[cur] = true;
      var shown = candidates.slice(0, 5).map(function (c) {
        return c.id + " " + fmtDist(c.dist, mode);
      }).join(" · ");
      var prevNode = prev[cur];
      var prevEdge = prevNode ? edgeBetween(G, prevNode, cur) : null;
      steps.push({
        kind: "visit", node: cur, dist: dist[cur],
        chosen: cur,
        prevEdge: prevEdge ? prevEdge.id : null,
        prevNode: prevNode || null,
        candidates: candidates.slice(0, 12),
        text: "确定 " + cur + "（" + fmtDist(dist[cur], mode) + "）" +
          (prevEdge
            ? " · 加入最短路树：" + prevNode + "–" + cur
            : " · 源点") +
          " · 候选：" + shown + (candidates.length > 5 ? " …" : "")
      });
      if (cur === dst) break;
      /* 一次访问只产生一个“松弛批次”步骤：把所有出边一起展示，
         避免动画看起来像逐边 BFS。下一步选谁由候选队列明确给出。 */
      var batch = [];
      (G.adj[cur] || []).forEach(function (edge) {
        var other = edge.a === cur ? edge.b : edge.a;
        if (done[other]) return;
        var w = weights.cost[edge.id] != null ? weights.cost[edge.id] : 1;
        var old = dist[other];
        var nd = dist[cur] + w;
        var accepted = nd < old - 1e-12;
        if (accepted) {
          dist[other] = nd;
          prev[other] = cur;
        }
        batch.push({
          edge: edge.id, to: other, accepted: accepted,
          oldDist: old, newDist: nd, weight: w
        });
      });
      var after = frontier();
      var next = after[0] || null;
      var nextPrev = next ? prev[next.id] : null;
      var nextEdge = nextPrev ? edgeBetween(G, nextPrev, next.id) : null;
      var details = batch.map(function (b) {
        return b.to + " " + fmtDist(b.newDist, mode) +
          (b.accepted ? "（更新）" : "（不更新）");
      }).join(" · ");
      steps.push({
        kind: "relax", node: cur, edges: batch,
        chosen: next ? next.id : null,
        nextNode: next ? next.id : null,
        nextDist: next ? next.dist : null,
        nextEdge: nextEdge ? nextEdge.id : null,
        candidates: after.slice(0, 12),
        text: "对比 " + cur + " 的 " + batch.length + " 条出边（全部高亮）：" +
          details +
          (next ? " · 下一步最小 " + next.id + " " +
            fmtDist(next.dist, mode) : "")
      });
    }
    if (!isFinite(dist[dst])) {
      steps.push({ kind: "error", text: "目标不可达：当前拓扑不连通。" });
      return null;
    }
    var path = [];
    var node = dst;
    while (node !== undefined) {
      path.unshift(node);
      if (node === src) break;
      node = prev[node];
    }
    if (path[0] !== src) return null;
    var pathEdges = [];
    for (var i = 1; i < path.length; i++) {
      var e = edgeBetween(G, path[i - 1], path[i]);
      if (e) pathEdges.push(e.id);
    }
    return { path: path, edges: pathEdges, cost: dist[dst] };
  }

  function runMst(G, src, dst, weights, steps) {
    var switchIds = Object.keys(G.nodes).filter(function (id) {
      return G.nodes[id].group === "switch";
    });
    if (switchIds.length < 2) {
      steps.push({ kind: "error", text: "交换机少于 2 台，无法演示生成树。" });
      return null;
    }
    var parent = {};
    switchIds.forEach(function (id) { parent[id] = id; });
    function find(x) {
      while (parent[x] !== x) {
        parent[x] = parent[parent[x]];
        x = parent[x];
      }
      return x;
    }
    var tree = {};
    switchIds.forEach(function (id) { tree[id] = []; });
    var candidates = G.edges.filter(function (e) {
      return G.nodes[e.a].group === "switch" && G.nodes[e.b].group === "switch";
    }).sort(function (x, y) {
      /* Kruskal 必须先按边权升序；边权相同才用端点名稳定排序 */
      var wx = Number(weights.cost[x.id]);
      var wy = Number(weights.cost[y.id]);
      if (Math.abs(wx - wy) > 1e-12) return wx - wy;
      return (x.a + "|" + x.b).localeCompare(y.a + "|" + y.b);
    });
    function treePath(a, b) {
      var seen = {};
      var prev = {};
      var queue = [a];
      seen[a] = true;
      while (queue.length) {
        var cur = queue.shift();
        if (cur === b) break;
        (tree[cur] || []).forEach(function (nb) {
          if (seen[nb]) return;
          seen[nb] = true;
          prev[nb] = cur;
          queue.push(nb);
        });
      }
      if (!seen[b]) return { nodes: [], edges: [] };
      var nodes = [];
      var x = b;
      while (x !== undefined) {
        nodes.unshift(x);
        if (x === a) break;
        x = prev[x];
      }
      var edges = [];
      for (var i = 1; i < nodes.length; i++) {
        var link = edgeBetween(G, nodes[i - 1], nodes[i]);
        if (link) edges.push(link.id);
      }
      return { nodes: nodes, edges: edges };
    }

    var accepted = 0;
    candidates.forEach(function (e) {
      var ra = find(e.a);
      var rb = find(e.b);
      var ok = ra !== rb;
      var cycle = ok ? { nodes: [], edges: [] } : treePath(e.a, e.b);
      steps.push({
        kind: "mst", phase: "compare", edge: e.id, accepted: ok,
        cycleNodes: cycle.nodes, cycleEdges: cycle.edges,
        text: "考察 " + e.a + "–" + e.b + "（边权 " +
          Number(weights.cost[e.id]).toFixed(2) + "）：" +
          (ok
            ? "两端属于不同连通块 → 可以加入"
            : "两端已连通，树径 " + cycle.nodes.join("–") +
              " 会成环 → 准备跳过")
      });
      if (ok) {
        parent[ra] = rb;
        tree[e.a].push(e.b);
        tree[e.b].push(e.a);
        accepted++;
      }
      steps.push({
        kind: "mst", phase: "commit", edge: e.id, accepted: ok,
        cycleNodes: cycle.nodes, cycleEdges: cycle.edges,
        text: ok
          ? "加入 " + e.a + "–" + e.b + " → 已加入生成树（" +
            accepted + " 条树边）"
          : "跳过 " + e.a + "–" + e.b + " → 未加入树，保持原样"
      });
    });
    if (accepted < switchIds.length - 1) {
      steps.push({ kind: "error", text: "交换机子图不连通，生成树不完整。" });
      return null;
    }
    var srcSw = hostSwitch(G, src);
    var dstSw = hostSwitch(G, dst);
    if (!srcSw || !dstSw) {
      steps.push({ kind: "error", text: "主机未接入交换机。" });
      return null;
    }
    var prev = {};
    var seen = {};
    var queue = [srcSw];
    seen[srcSw] = true;
    while (queue.length) {
      var cur = queue.shift();
      if (cur === dstSw) break;
      (tree[cur] || []).forEach(function (nb) {
        if (seen[nb]) return;
        seen[nb] = true;
        prev[nb] = cur;
        queue.push(nb);
      });
    }
    if (!seen[dstSw]) {
      steps.push({ kind: "error", text: "生成树中找不到两端交换机的路径。" });
      return null;
    }
    var swPath = [];
    var p = dstSw;
    while (p !== undefined) {
      swPath.unshift(p);
      if (p === srcSw) break;
      p = prev[p];
    }
    var path = [src].concat(swPath).concat([dst]);
    var pathEdges = [];
    for (var i = 1; i < path.length; i++) {
      var e = edgeBetween(G, path[i - 1], path[i]);
      if (e) pathEdges.push(e.id);
    }
    return { path: path, edges: pathEdges };
  }

  function pathCost(res, weights) {
    if (res.cost != null) return res.cost;
    var total = 0;
    (res.edges || []).forEach(function (id) {
      total += Number(weights.cost[id] || 0);
    });
    return total;
  }

  function pathStep(G, res, weights, mode, extra) {
    extra = extra || {};
    var hops = res.path.length - 1;
    var cost = pathCost(res, weights);
    var text;
    if (mode === "spf") {
      var hopNote = extra.bfsHops == null ? "—" :
        (extra.bfsHops === hops
          ? "最少 " + hops + " 跳（一致）"
          : "最少 " + extra.bfsHops + " 跳；按代价选择 " + hops + " 跳");
      text = "最短代价路径 " + res.path.join(" → ") + " · " + hops +
        " 跳 · 总代价 " + Number(cost).toFixed(2) +
        " · 独立 BFS 校验：" + hopNote +
        (extra.shortestCount && extra.shortestCount > 1
          ? " · 共 " + extra.shortestCount + " 条等长最短路" : "");
    } else if (mode === "mst") {
      text = "生成树路径 " + res.path.join(" → ") + " · " + hops +
        " 跳 · 树径代价 " + Number(cost).toFixed(2) +
        (extra.spfHops != null
          ? " · 对比 SPF：" + extra.spfHops + " 跳/" +
            Number(extra.spfCost).toFixed(2) : "") +
        "（MST 不保证最短）";
    } else {
      var narrow = null;
      res.edges.forEach(function (id) {
        var r = weights.residual[id];
        if (r != null && (narrow === null || r < narrow)) narrow = r;
      });
      text = "残余带宽路径 " + res.path.join(" → ") +
        " · " + hops + " 跳 · 瓶颈 " + fmtMbps(narrow) +
        (extra.avoided
          ? " · 避开 " + extra.avoided + " 条已占用链路" : "") +
        " · 总代价 " + Number(cost).toFixed(2);
    }
    return {
      kind: "path", path: res.path, edges: res.edges,
      text: text, cost: cost, hops: hops
    };
  }

  /* ------------------------------------------------------------------ *
   * 历史负载帧（CUSTOM）
   * ------------------------------------------------------------------ */
  function historyEntries() {
    return (S.selected && S.selected.history) || [];
  }

  function fillLoadSelect() {
    var sel = $("#showcaseLoad");
    var wrap = $("#showcaseLoadWrap");
    if (!sel) return;
    var entries = historyEntries();
    var seen = {};
    var opts = [];
    entries.forEach(function (h) {
      var key = h.load || h.kind || h.label;
      if (!key || seen[key]) return;
      seen[key] = true;
      opts.push({ key: key, label: h.label || key });
    });
    sel.innerHTML = "";
    opts.forEach(function (o) {
      var opt = document.createElement("option");
      opt.value = o.key;
      opt.textContent = o.label;
      sel.appendChild(opt);
    });
    if (opts.length && !opts.some(function (o) { return o.key === S.load; })) {
      S.load = opts[0].key;
    }
    sel.value = S.load;
    /* CUSTOM 用 3 条流示意剧本；SPF/MST 仍可用历史帧查看链路负载 */
    if (wrap) wrap.hidden = S.algo === "custom" || !opts.length;
  }

  function pickFrame() {
    var entries = historyEntries();
    if (!entries.length) return null;
    var entry = entries.filter(function (h) { return h.load === S.load; })[0] || entries[0];
    if (!entry || !entry.file) return null;
    var data = S.history[entry.file];
    if (!data) return null;
    var best = null;
    var strategies = data.strategies || {};
    Object.keys(strategies).forEach(function (name) {
      var samples = (strategies[name] || {}).samples || [];
      samples.forEach(function (sample) {
        var max = Number(sample.max_util) || 0;
        if (!best || max > best.maxUtil) {
          best = {
            strategy: name,
            sample: sample,
            maxUtil: max,
            avgUtil: Number(sample.avg_util) || 0
          };
        }
      });
    });
    if (!best) return null;
    var sample = best.sample;
    var util = {};
    (data.links || []).forEach(function (hl) {
      var val = sample.links[hl.src + "-" + hl.dst];
      if (val === undefined) val = sample.links[hl.dst + "-" + hl.src];
      if (val === undefined && hl.id) val = sample.links[hl.id];
      if (val === undefined) {
        Object.keys(sample.links || {}).some(function (raw) {
          var parts = raw.split("-");
          if (parts.length === 2 &&
              pairKey(parts[0], parts[1]) === pairKey(hl.src, hl.dst)) {
            val = sample.links[raw];
            return true;
          }
          return false;
        });
      }
      if (val !== undefined && isFinite(Number(val))) {
        util[pairKey(hl.src, hl.dst)] = Number(val);
      }
    });
    if (!Object.keys(util).length) {
      Object.keys(sample.links || {}).forEach(function (raw) {
        var parts = raw.split("-");
        if (parts.length === 2) {
          util[pairKey(parts[0], parts[1])] = Number(sample.links[raw]);
        }
      });
    }
    return {
      entry: entry,
      strategy: best.strategy,
      sample: sample,
      maxUtil: best.maxUtil,
      avgUtil: best.avgUtil,
      utilByPair: util,
      t: Number(sample.t) || 0
    };
  }

  /* ------------------------------------------------------------------ *
   * 动画步骤
   * ------------------------------------------------------------------ */
  function clearTimer() {
    if (S.timer) {
      clearTimeout(S.timer);
      S.timer = null;
    }
  }

  function flowTag() {
    return S.algo === "custom"
      ? "流 " + ((S.activeFlow || 0) + 1) + "/" + FLOW_COUNT + " · "
      : "";
  }

  function updatePlayButton() {
    var b = $("#showcasePlay");
    if (b) b.textContent = S.playing ? "暂停" : "播放";
    var step = $("#showcaseStepBtn");
    if (step) {
      step.disabled = !S.steps.length || S.stepIndex >= S.steps.length - 1;
    }
  }

  function stopPlayback(reset) {
    clearTimer();
    S.playing = false;
    if (reset) S.stepIndex = -1;
    updatePlayButton();
  }

  function updateKnowledge() {
    var meta = ALGO_META[S.algo] || ALGO_META.spf;
    if ($("#algoCardTitle")) $("#algoCardTitle").textContent = meta.title;
    if ($("#algoCardSummary")) {
      var summary = meta.summary;
      if (S.algo === "custom") {
        summary += " 演示剧本：连续 " + FLOW_COUNT +
          " 条流，每条占用所经链路 " + Math.round(FLOW_LOAD * 100) +
          "% 容量；每流后重新计算代价。";
      }
      $("#algoCardSummary").textContent = summary;
    }
    if ($("#algoCardComplexity")) $("#algoCardComplexity").textContent = meta.complexity;
    if ($("#algoCardPros")) $("#algoCardPros").textContent = meta.pros;
    if ($("#algoCardCons")) $("#algoCardCons").textContent = meta.cons;
  }

  function edgeById(G, id) {
    var list = (G && G.edges) || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === id) return list[i];
    }
    return null;
  }

  function updateModel() {
    var el = $("#showcaseModel");
    if (!el) return;
    if (!S.graph || !S.weights) {
      el.textContent = "—";
      return;
    }
    if (S.algo === "custom") {
      var flowIdx = S.activeFlow || 0;
      var loadedCount = Object.keys(S.loadedUtil || {}).length;
      el.textContent =
        "代价 = 静态代价 × 带宽 / 残余带宽；空载时等于静态代价，" +
        "所以流 1 与 SPF 同路。每条示意流占用所经链路 " +
        Math.round(FLOW_LOAD * 100) + "% 容量。当前：流 " +
        (flowIdx + 1) + "/" + FLOW_COUNT + " · 已占用 " +
        loadedCount + " 条链路。";
      return;
    }
    var costs = S.graph.edges.map(function (e) { return S.weights.cost[e.id]; });
    var min = Math.min.apply(null, costs);
    var max = Math.max.apply(null, costs);
    var uniform = Math.abs(max - min) < 1e-9;
    el.textContent = "代价 = 延迟(ms) + 100×丢包率 + 10/带宽(Mbps)。" +
      (uniform
        ? "本拓扑 " + costs.length + " 条边代价均为 " + min.toFixed(2) +
          "（均匀链路）：SPF 退化为最少跳数；MST 任意生成树总代价相同，Kruskal 的决策只剩成环检查（本演示按链路名稳定排序）。"
        : "本拓扑边权范围 " + min.toFixed(2) + "–" + max.toFixed(2) +
          "，SPF/MST 会按不同边权做选择。");
    if (S.algo === "mst" && S.stepExtras && S.stepExtras.treeEdges) {
      el.textContent += " 当前生成树：" + S.stepExtras.treeEdges +
        " 条树边，整树总代价 " + Number(S.stepExtras.treeCost).toFixed(2) +
        "；树径由树上 BFS 得到。";
    }
  }

  function updateTrace() {
    var el = $("#showcaseTrace");
    if (!el) return;
    if (!S.graph || !S.weights) {
      el.textContent = "";
      return;
    }
    var lines = [];
    var currentStep = S.stepIndex >= 0 ? S.steps[S.stepIndex] : null;
    var isFinal = currentStep && currentStep.kind === "path";

    if (S.algo === "custom") {
      var flowIdx = S.activeFlow || 0;
      var loadedIds = Object.keys(S.loadedUtil);
      lines.push("流 " + (flowIdx + 1) + "/" + FLOW_COUNT +
        " · 已占用 " + loadedIds.length + " 条链路（每条流 +" +
        Math.round(FLOW_LOAD * 100) + "% 容量）");
      var flowSpt = 0;
      for (var fs = 0; fs <= S.stepIndex && fs < S.steps.length; fs++) {
        var fst = S.steps[fs];
        if (fst.kind === "visit" && fst.prevEdge &&
            fst.flowIndex === flowIdx) flowSpt++;
      }
      lines.push("当前流最短路树：" + flowSpt + " 条边");
      if (currentStep && currentStep.kind === "flow") {
        lines.push("刚刚生效：流 " + (flowIdx + 1) + " 占用 " +
          (currentStep.edges || []).length + " 条链路");
      }
      if (loadedIds.length) {
        var loadedTop = S.graph.edges.map(function (e) {
          return { e: e, u: S.loadedUtil[e.id] || 0 };
        }).sort(function (a, b) { return b.u - a.u; }).slice(0, 4);
        lines.push("已占用链路（利用率 / 残余）：");
        loadedTop.forEach(function (x) {
          lines.push("  " + x.e.a + "–" + x.e.b + "  " + fmtPct(x.u) +
            "  R=" + fmtMbps(x.e.bw * Math.max(0.02, 1 - x.u / 100)));
        });
      }
    } else {
      var visitedCount = 0;
      var edgeCount = 0;
      for (var i = 0; i <= S.stepIndex && i < S.steps.length; i++) {
        if (S.steps[i].kind === "visit") visitedCount++;
        if (S.steps[i].kind === "relax") {
          edgeCount += S.steps[i].edges ? S.steps[i].edges.length : 1;
        } else if (S.steps[i].kind === "mst" &&
                   S.steps[i].phase === "compare") {
          edgeCount++;
        }
      }
      lines.push("静态代价 = 延迟 + 100×丢包 + 10/带宽" +
        (S.stepExtras && S.stepExtras.uniformCost
          ? "（本拓扑所有边权相同，SPF 等价于最少跳数）" : ""));
      if (!isFinal && S.stepIndex >= 0) {
        lines.push("进度：已访问 " + visitedCount + " 节点 · 已考察 " +
          edgeCount + " 条边");
      }
      if (S.algo === "spf" && S.stepIndex >= 0) {
        var sptCount = 0;
        for (var sc = 0; sc <= S.stepIndex && sc < S.steps.length; sc++) {
          if (S.steps[sc].kind === "visit" && S.steps[sc].prevEdge) sptCount++;
        }
        lines.push("最短路树：" + sptCount + " 条已确定边");
      }
      if (S.algo === "mst" && S.stepExtras &&
          S.stepExtras.treeEdges) {
        lines.push("生成树：" + S.stepExtras.treeEdges + " 条树边 · 整树总代价 " +
          Number(S.stepExtras.treeCost).toFixed(2) +
          "（MST 优化整棵树，不优化单条路径）");
      }
    }

    /* 当前这一轮的选择依据：真正的“全局最小”候选队列 */
    if (S.stepIndex >= 0) {
      var lastVisit = null;
      for (var v = 0; v <= S.stepIndex && v < S.steps.length; v++) {
        if (S.steps[v] && S.steps[v].kind === "visit") lastVisit = S.steps[v];
      }
      var sel = (currentStep && currentStep.candidates &&
                 currentStep.candidates.length) ? currentStep : lastVisit;
      if (sel && sel.candidates && sel.candidates.length) {
        var head = sel.chosen ? sel.candidates.filter(function (c) {
          return c.id === sel.chosen;
        })[0] : null;
        lines.push((sel.kind === "visit"
          ? "本轮选择（未确定节点中全局最小）："
          : "松弛后候选队列（下一步最小）：") +
          sel.chosen + (head ? " " + fmtDist(head.dist, S.algo) : ""));
        lines.push("候选：" + sel.candidates.map(function (c) {
          return c.id + " " + fmtDist(c.dist, S.algo);
        }).join(" · "));
      }
    }

    /* 最近几步决策轨迹：让“为什么选/不选这条边”可见 */
    if (S.stepIndex >= 0) {
      var decisions = [];
      var recentFlow = S.algo === "custom" ? (S.activeFlow || 0) : null;
      for (var r = 0; r <= S.stepIndex && r < S.steps.length; r++) {
        var rs = S.steps[r];
        if (!rs) continue;
        if (recentFlow != null && rs.flowIndex != null &&
            rs.flowIndex !== recentFlow) continue;
        if (rs.kind === "relax") {
          if (rs.edges) {
            rs.edges.forEach(function (b) {
              decisions.push({
                kind: "relax", flowIndex: rs.flowIndex,
                from: rs.node, to: b.to, edge: b.edge,
                accepted: b.accepted
              });
            });
          } else {
            decisions.push(rs);
          }
        } else if (rs.kind === "mst" &&
                   (rs.phase === "compare" || !rs.phase)) {
          decisions.push(rs);
        }
      }
      var recent = decisions.slice(-6);
      if (recent.length) {
        lines.push("最近决策：");
        recent.forEach(function (rs) {
          var rw = (S.algo === "custom" && S.flowWeights[rs.flowIndex])
            ? S.flowWeights[rs.flowIndex] : S.weights;
          if (rs.kind === "relax") {
            var w = rw.cost[rs.edge];
            var rv = rw.residual[rs.edge];
            lines.push("  " + rs.from + "→" + rs.to + "  " +
              (S.algo === "custom"
                ? "R=" + fmtMbps(rv) + "  c=" + Number(w).toFixed(2)
                : "w=" + Number(w).toFixed(2)) +
              (rs.accepted ? "  更新" : "  不更新"));
          } else {
            var me = edgeById(S.graph, rs.edge);
            lines.push("  " + (rs.accepted ? "加入 " : "跳过 ") +
              (me ? me.a + "–" + me.b : rs.edge) + "  w=" +
              Number(S.weights.cost[rs.edge]).toFixed(2) +
              (rs.accepted
                ? ""
                : "（成环" +
                  (rs.cycleNodes && rs.cycleNodes.length
                    ? "：" + rs.cycleNodes.join("–") : "") + "）"));
          }
        });
      }
    }

    if (isFinal) {
      var finalWeights = (S.algo === "custom" &&
                          S.flowWeights[currentStep.flowIndex])
        ? S.flowWeights[currentStep.flowIndex] : S.weights;
      lines.push((S.algo === "custom"
        ? "流 " + ((currentStep.flowIndex || 0) + 1) + " "
        : "") + "最终路径逐跳（含累计代价）：");
      var acc = 0;
      (currentStep.edges || []).forEach(function (id, idx) {
        var e = edgeById(S.graph, id);
        if (!e) return;
        var w = Number(finalWeights.cost[id]) || 0;
        var r = finalWeights.residual[id];
        var u = finalWeights.util[id];
        acc += w;
        lines.push("  " + (idx + 1) + ". " + e.a + "–" + e.b + "  " +
          (S.algo === "custom"
            ? "u=" + fmtPct(u) + "  R=" + fmtMbps(r) + "  "
            : "w=" + w.toFixed(2) + "  ") +
          "累计 " + acc.toFixed(2));
      });
    }
    el.textContent = lines.join("\n");
  }

  function updateStepText() {
    var el = $("#showcaseStep");
    if (!el) return;
    var text;
    if (!S.graph || !S.endpoints) {
      text = "当前拓扑没有可演示的主机端点（至少需要 2 台主机）。";
    } else if (S.stepIndex >= 0 && S.steps[S.stepIndex]) {
      var stepFlow = S.steps[S.stepIndex].flowIndex;
      text = (S.algo === "custom" && stepFlow != null
        ? "流 " + (stepFlow + 1) + "/" + FLOW_COUNT + " · " : "") +
        "[" + (S.stepIndex + 1) + "/" + S.steps.length + "] " +
        S.steps[S.stepIndex].text;
    } else if (S.algo === "custom") {
      text = "连续 " + FLOW_COUNT + " 条流演示：流 1 空载（与 SPF 同路）→ " +
        "占用链路 → 流 2 重新算代价并避开 → 流 3 再次重算。" +
        "对比帧全部出边变色，选节点后只有最短路树边保持青色。" +
        "点击播放，或直接点流 1/2/3 查看各阶段。";
    } else if (S.algo === "spf") {
      text = "点击播放：按静态代价运行 Dijkstra，从 " + S.endpoints.src +
        " 扩展到 " + S.endpoints.dst +
        "。松弛帧所有出边一起变色；选节点帧只有进入最短路树的前驱边变青色。";
    } else {
      text = "点击播放：Kruskal 从最小边权开始考察，成环则跳过；" +
        "生成树路径不保证最短，最终会与 SPF 对比。";
    }
    el.textContent = text;
  }

  function buildSteps() {
    stopPlayback(true);
    S.graph = graphOf(S.spec);
    S.endpoints = findEndpoints(S.spec);
    S.steps = [];
    S.stepExtras = null;
    S.frame = null;
    S.weights = null;
    fillLoadSelect();

    if (!S.graph || !S.endpoints) {
      updateKnowledge();
      updateModel();
      applyStepView(-1);
      updateStepText();
      updateTrace();
      updateLegend();
      setState("无演示端点");
      return;
    }

    var weights = { cost: {}, residual: {}, util: {} };
    /* 历史帧只用于 SPF/MST 的链路详情；CUSTOM 用独立的 3 条流剧本。 */
    S.frame = S.algo === "custom" ? null : pickFrame();
    S.flowWeights = [];
    S.flowPhases = [];
    S.loadedUtil = {};

    if (S.algo === "custom") {
      var flowResidual = {};
      S.graph.edges.forEach(function (e) { flowResidual[e.id] = e.bw; });
      for (var f = 0; f < FLOW_COUNT; f++) {
        var fw = { cost: {}, residual: {}, util: {} };
        S.graph.edges.forEach(function (e) {
          var r = flowResidual[e.id];
          fw.residual[e.id] = r;
          fw.util[e.id] = 100 * Math.max(0, 1 - r / e.bw);
          /* 空载时 cost = 静态代价，所以流 1 与 SPF 同路；
             占用后 cost 随 bw/残余 上升。 */
          fw.cost[e.id] = staticCost(e) * e.bw / Math.max(r, 1e-9);
        });
        S.flowWeights.push(fw);
        S.flowPhases.push(S.steps.length);
        var flowStart = S.steps.length;
        var flowRes = runDijkstra(S.graph, S.endpoints.src, S.endpoints.dst,
                                  fw, "custom", S.steps);
        if (!flowRes) {
          S.steps.push({ kind: "error", flowIndex: f,
                         text: "流 " + (f + 1) + " 找不到可用路径。" });
          break;
        }
        var flowExtras = { flowIndex: f };
        flowExtras.avoided = S.graph.edges.filter(function (e) {
          return fw.util[e.id] >= 40 && flowRes.edges.indexOf(e.id) < 0;
        }).length;
        for (var tag = flowStart; tag < S.steps.length; tag++) {
          S.steps[tag].flowIndex = f;
        }
        S.steps.push(pathStep(S.graph, flowRes, fw, "custom", flowExtras));
        S.steps[S.steps.length - 1].flowIndex = f;

        var beforeUtil = {};
        var afterUtil = {};
        flowRes.edges.forEach(function (id) {
          var e = edgeById(S.graph, id);
          var r = flowResidual[id];
          var nr = Math.max(0.02 * e.bw, r - FLOW_LOAD * e.bw);
          beforeUtil[id] = 100 * Math.max(0, 1 - r / e.bw);
          afterUtil[id] = 100 * Math.max(0, 1 - nr / e.bw);
          flowResidual[id] = nr;
        });
        S.steps.push({
          kind: "flow", flowIndex: f,
          path: flowRes.path, edges: flowRes.edges,
          beforeUtil: beforeUtil, afterUtil: afterUtil,
          text: "流 " + (f + 1) + "/" + FLOW_COUNT + " 生效：占用 " +
            flowRes.edges.length + " 条链路，每条利用率 +" +
            Math.round(FLOW_LOAD * 100) + "%；下一流重新计算代价。"
        });
      }
      S.weights = S.flowWeights[0] || weights;
      S.stepExtras = { flowCount: FLOW_COUNT };
    } else {
      S.graph.edges.forEach(function (e) {
        var c = staticCost(e);
        weights.cost[e.id] = c;
        weights.residual[e.id] = e.bw;
        weights.util[e.id] = 0;
      });
      S.weights = weights;

      var extras = {};
      var res = S.algo === "mst"
        ? runMst(S.graph, S.endpoints.src, S.endpoints.dst, weights, S.steps)
        : runDijkstra(S.graph, S.endpoints.src, S.endpoints.dst,
                      weights, S.algo, S.steps);

      if (res && S.algo === "spf") {
        extras.bfsHops = bfsHops(S.graph, S.endpoints.src, S.endpoints.dst);
        var costs = S.graph.edges.map(function (e) { return weights.cost[e.id]; });
        var uniform = costs.every(function (c) {
          return Math.abs(c - costs[0]) < 1e-9;
        });
        extras.uniformCost = uniform;
        extras.shortestCount = uniform
          ? countShortestPaths(S.graph, S.endpoints.src, S.endpoints.dst) : null;
      }
      if (res && S.algo === "mst") {
        var spfSteps = [];
        var spfRes = runDijkstra(S.graph, S.endpoints.src, S.endpoints.dst,
                                 weights, "spf", spfSteps);
        if (spfRes) {
          extras.spfHops = spfRes.path.length - 1;
          extras.spfCost = pathCost(spfRes, weights);
        }
        extras.treeEdges = 0;
        extras.treeCost = 0;
        S.steps.forEach(function (step) {
          if (step.kind === "mst" && step.phase === "commit" &&
              step.accepted) {
            extras.treeEdges++;
            extras.treeCost += Number(weights.cost[step.edge] || 0);
          }
        });
      }
      if (res) S.steps.push(pathStep(S.graph, res, weights, S.algo, extras));
      S.stepExtras = extras;
    }

    if (reducedMotion() && S.steps.length) {
      S.stepIndex = S.steps.length - 1;
      applyStepView(S.stepIndex);
      setState(flowTag() + "最终状态 · " + S.steps.length + "/" + S.steps.length +
        "（减少动态效果）");
    } else {
      S.stepIndex = -1;
      applyStepView(-1);
      setState(S.steps.length
        ? flowTag() + "待播放 · 0/" + S.steps.length
        : "无法演示");
    }
    updateKnowledge();
    updateModel();
    updateStepText();
    updateTrace();
    updateLegend();
    updatePlayButton();
  }

  function play() {
    if (!S.steps.length) {
      setState("无法演示");
      return;
    }
    if (reducedMotion()) {
      S.stepIndex = S.steps.length - 1;
      applyStepView(S.stepIndex);
      updateStepText();
      updateTrace();
      setState(flowTag() + "最终状态 · " + S.steps.length + "/" + S.steps.length +
        "（减少动态效果）");
      return;
    }
    if (S.stepIndex >= S.steps.length - 1) {
      S.stepIndex = -1;
      applyStepView(-1);
    }
    S.playing = true;
    updatePlayButton();
    setState(flowTag() + "播放中 · " + Math.max(0, S.stepIndex + 1) + "/" +
      S.steps.length, true);
    tick();
  }

  function tick() {
    clearTimer();
    if (!S.playing) return;
    if (S.stepIndex >= S.steps.length - 1) {
      finishPlayback();
      return;
    }
    S.stepIndex++;
    applyStepView(S.stepIndex);
    updateStepText();
    updateModel();
    updateTrace();
    setState(flowTag() + "播放中 · " + (S.stepIndex + 1) + "/" + S.steps.length, true);
    var st = S.steps[S.stepIndex];
    if ((st && st.kind === "error") || S.stepIndex >= S.steps.length - 1) {
      finishPlayback();
      return;
    }
    var delay = Math.max(90, Math.round(700 / S.speed));
    /* “流生效”这一步多停一会儿，让占用色和残余下降被看见 */
    if (st && st.kind === "flow") delay = Math.round(delay * 2.2);
    if (st && st.kind === "mst") {
      delay = Math.round(delay * (st.phase === "compare" ? 1.5 : 0.8));
    }
    S.timer = setTimeout(tick, delay);
  }

  function pause() {
    if (!S.playing) return;
    clearTimer();
    S.playing = false;
    updatePlayButton();
    setState(S.stepIndex >= 0
      ? flowTag() + "已暂停 · " + (S.stepIndex + 1) + "/" + S.steps.length
      : "已暂停");
  }

  function finishPlayback() {
    clearTimer();
    S.playing = false;
    updatePlayButton();
    updateTrace();
    setState(flowTag() + "播放完成 · " + S.steps.length + "/" + S.steps.length);
  }

  function singleStep() {
    if (!S.steps.length) return;
    pause();
    if (S.stepIndex >= S.steps.length - 1) {
      setState(flowTag() + "已到末步 · " + S.steps.length + "/" + S.steps.length);
      return;
    }
    S.stepIndex++;
    applyStepView(S.stepIndex);
    updateStepText();
    updateModel();
    updateTrace();
    updatePlayButton();
    if (S.stepIndex >= S.steps.length - 1) {
      setState(flowTag() + "播放完成 · " + S.steps.length + "/" + S.steps.length);
    } else {
      setState(flowTag() + "单步 · " + (S.stepIndex + 1) + "/" + S.steps.length);
    }
  }

  function replay() {
    if (!S.steps.length) return;
    stopPlayback(true);
    applyStepView(-1);
    updateStepText();
    updateTrace();
    play();
  }

  function setAlgo(algo) {
    if (!ALGO_META[algo] || S.algo === algo) return;
    S.algo = algo;
    $$(".algo-btn[data-algo]").forEach(function (btn) {
      var on = btn.getAttribute("data-algo") === algo;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    fillLoadSelect();
    buildSteps();
    var meta = ALGO_META[algo];
    setStatus("算法示意 · " + meta.title + " · 点击播放");
  }

  /* ------------------------------------------------------------------ *
   * T33：展示页节点/链路详情、悬停提示、图例
   * ------------------------------------------------------------------ */
  function stepMarks(target) {
    var out = {
      visited: {}, dist: {}, current: null,
      relaxAccepted: {}, currentCompare: {},
      spt: {}, mst: {}, rejected: {}, pathNodes: {}, pathEdges: {},
      compareEdge: null, compareCycle: {},
      finalStep: null
    };
    for (var i = 0; i <= target && i < S.steps.length; i++) {
      var st = S.steps[i];
      if (!st) continue;
      if (st.kind === "visit") {
        out.visited[st.node] = true;
        out.dist[st.node] = st.dist;
        out.current = st.node;
        if (st.prevEdge) out.spt[st.prevEdge] = true;
      } else if (st.kind === "relax") {
        if (st.edges) {
          st.edges.forEach(function (b) {
            if (b.accepted) out.relaxAccepted[b.edge] = true;
          });
        } else if (st.accepted) {
          out.relaxAccepted[st.edge] = true;
        }
      } else if (st.kind === "mst") {
        if (st.phase !== "compare") {
          if (st.accepted) out.mst[st.edge] = true;
          else out.rejected[st.edge] = true;
        }
      } else if (st.kind === "path") {
        out.finalStep = st;
      } else if (st.kind === "flow") {
        out.finalStep = null;
        out.visited = {};
        out.dist = {};
        out.current = null;
        out.relaxAccepted = {};
        out.currentCompare = {};
        out.spt = {};
        out.pathNodes = {};
        out.pathEdges = {};
      }
    }
    var cur = target >= 0 ? S.steps[target] : null;
    out.currentCompare = {};
    if (cur && cur.kind === "relax" && cur.edges) {
      cur.edges.forEach(function (b) {
        out.currentCompare[b.edge] = b.accepted ? "accepted" : "rejected";
      });
    }
    out.compareEdge = cur && cur.kind === "mst" && cur.phase === "compare"
      ? cur.edge : null;
    out.compareCycle = {};
    if (out.compareEdge) {
      (cur.cycleEdges || []).forEach(function (id) {
        out.compareCycle[id] = true;
      });
    }
    if (out.finalStep) {
      (out.finalStep.path || []).forEach(function (id) { out.pathNodes[id] = true; });
      (out.finalStep.edges || []).forEach(function (id) { out.pathEdges[id] = true; });
    }
    return out;
  }

  function hostSpec(name) {
    return ((S.spec && S.spec.hosts) || []).filter(function (h) {
      return h.name === name;
    })[0] || null;
  }

  function switchSpec(name) {
    return ((S.spec && S.spec.switches) || []).filter(function (s) {
      return s.name === name;
    })[0] || null;
  }

  function nodeRole(id, marks) {
    if (marks.pathNodes[id]) return "最终路径节点";
    if (marks.current === id) return "当前访问";
    if (marks.visited[id]) {
      return "已访问 · " + (S.algo === "custom" ? "累计代价 c " : "累计 d ") +
        fmtDist(marks.dist[id], S.algo);
    }
    return "未访问";
  }

  function edgeRole(edgeId, marks) {
    if (marks.pathEdges[edgeId]) return "最终路径";
    if (marks.currentCompare && marks.currentCompare[edgeId]) {
      return marks.currentCompare[edgeId] === "accepted"
        ? "对比中（可更新）" : "对比中（不改进）";
    }
    if (marks.compareEdge === edgeId) return "正在对比";
    if (marks.compareCycle && marks.compareCycle[edgeId]) return "成环树径";
    if (marks.spt[edgeId]) return "最短路树边";
    if (marks.relaxAccepted[edgeId]) return "松弛成功";
    if (marks.mst[edgeId]) return "生成树边";
    if (marks.rejected[edgeId]) return "成环跳过";
    return "未使用";
  }

  function edgePorts(edge) {
    function port(node, port) {
      var n = S.graph && S.graph.nodes[node];
      if (n && n.group === "host") return node + "-eth0";
      return port == null ? node : node + "-eth" + port;
    }
    return port(edge.a, edge.port_a) + "  ⇄  " + port(edge.b, edge.port_b);
  }

  function edgeLoad(edge) {
    if (!S.weights) return null;
    if (S.algo === "custom") {
      var u = S.loadedUtil[edge.id];
      if (u == null) u = (S.weights.util && S.weights.util[edge.id]) || 0;
      return {
        u: u,
        r: edge.bw * Math.max(0.02, 1 - u / 100),
        c: S.weights.cost[edge.id],
        loaded: S.loadedUtil[edge.id] != null
      };
    }
    var u2 = null;
    if (S.frame) u2 = S.frame.utilByPair[pairKey(edge.a, edge.b)];
    var r = S.weights.residual ? S.weights.residual[edge.id] : null;
    if (S.frame && u2 != null) {
      r = edge.bw * Math.max(0.02, 1 - u2 / 100);
    }
    var c = S.weights.cost ? S.weights.cost[edge.id] : null;
    return { u: u2, r: r, c: c, loaded: false };
  }

  function edgeTipText(edge) {
    var load = edgeLoad(edge);
    var lines = [edge.a + " ⇄ " + edge.b,
                 "bw " + edge.bw + " Mbps · delay " + edge.delay +
                   " ms · loss " + (edge.loss * 100).toFixed(3) + "%"];
    if (S.algo === "custom") {
      lines.push("静态边权 w " + staticCost(edge).toFixed(2));
      lines.push(load && load.u != null
        ? "利用率 " + fmtPct(load.u) + " · R " + fmtMbps(load.r)
        : "无历史负载数据");
      lines.push(load ? "当前代价 c " + Number(load.c).toFixed(2) +
        (load.loaded ? " · 已占用" : " · 未占用") : "");
    } else {
      lines.push("静态边权 w " + staticCost(edge).toFixed(2));
      if (S.frame && load && load.u != null) {
        lines.push("历史利用率 " + fmtPct(load.u) +
          " · R " + fmtMbps(load.r));
      }
    }
    lines.push("点击查看完整详情");
    return lines.filter(Boolean).join("\n");
  }

  function positionTip(el, pointer) {
    var wrap = el.parentElement;
    var x = pointer && pointer.DOM ? pointer.DOM.x : 20;
    var y = pointer && pointer.DOM ? pointer.DOM.y : 20;
    var left = x + 14;
    var top = y + 14;
    var w = el.offsetWidth;
    var h = el.offsetHeight;
    if (left + w > wrap.clientWidth - 8) left = x - w - 14;
    if (top + h > wrap.clientHeight - 8) top = y - h - 14;
    el.style.left = Math.max(8, left) + "px";
    el.style.top = Math.max(8, top) + "px";
  }

  function showEdgeTip(edgeId, pointer) {
    var el = $("#showcaseTip");
    var edge = edgeById(S.graph, edgeId);
    if (!el || !edge) return;
    el.textContent = edgeTipText(edge);
    el.hidden = false;
    positionTip(el, pointer);
  }

  function showNodeTips(nodeId, pointer) {
    var el = $("#showcaseTip");
    if (!el || !S.graph || !S.graph.nodes[nodeId]) return;
    var info = S.graph.nodes[nodeId];
    var lines = [nodeId + " · " + (info.group === "host" ? "主机" : "交换机")];
    var ds = S.distState;
    if (S.stepIndex < 0 || !ds) {
      lines.push("尚未开始 · 播放后显示到源距离");
    } else if (S.algo === "mst") {
      lines.push("MST 不维护单源距离");
    } else {
      var unit = S.algo === "custom" ? "代价 c" : "距离 d";
      if (ds.current === nodeId) lines.push("当前节点");
      if (ds.visited && ds.visited[nodeId]) {
        lines.push("已确定 · " + unit + "=" +
          fmtDist(ds.dist[nodeId], S.algo));
      } else if (ds.tentative && ds.tentative[nodeId] != null) {
        lines.push("待定 · ~" + fmtDist(ds.tentative[nodeId], S.algo));
      } else {
        lines.push("未确定 · ∞");
      }
      if (S.algo === "custom") {
        lines.push("流 " + ((S.activeFlow || 0) + 1) + "/" + FLOW_COUNT);
      }
    }
    el.textContent = lines.join("\n");
    el.hidden = false;
    positionTip(el, pointer);
  }

  function hideEdgeTip() {
    var el = $("#showcaseTip");
    if (el) el.hidden = true;
  }

  function paintInspect() {
    if (!S.inspect || !S.graph) return;
    var kindEl = $("#showcaseInspKind");
    var titleEl = $("#showcaseInspTitle");
    var body = $("#showcaseInspBody");
    var panel = $("#showcaseInspector");
    if (!body || !panel) return;
    var marks = stepMarks(S.stepIndex);
    var rows = [];

    if (S.inspect.type === "node") {
      var id = S.inspect.id;
      var info = S.graph.nodes[id];
      if (!info) { hideShowcaseInspect(); return; }
      var host = info.group === "host" ? hostSpec(id) : null;
      var sw = info.group === "switch" ? switchSpec(id) : null;
      if (kindEl) kindEl.textContent = host ? "主机节点" : "交换机节点";
      if (titleEl) titleEl.textContent = id;
      if (host) {
        var access = (S.graph.adj[id] || [])[0];
        var swName = access ? (access.a === id ? access.b : access.a) : "—";
        var swPort = access
          ? (access.a === id ? access.port_b : access.port_a) : "—";
        rows.push(["IP", host.ip || "—"]);
        rows.push(["MAC", host.mac || "—"]);
        rows.push(["接入", swName + " : " + (swPort == null ? "—" : swPort)]);
        rows.push(["链路", access ? edgePorts(access) : "—"]);
      } else if (sw) {
        var neighbors = (S.graph.adj[id] || []).map(function (e) {
          return e.a === id ? e.b : e.a;
        });
        rows.push(["DPID", String(sw.dpid)]);
        rows.push(["度", String(neighbors.length)]);
        rows.push(["相邻", neighbors.join("、") || "—"]);
      }
      rows.push(["算法状态", nodeRole(id, marks)]);
      rows.push(["状态", "离线展示（未连接 Ryu/Mininet）"]);
    } else {
      var e = edgeById(S.graph, S.inspect.id);
      if (!e) { hideShowcaseInspect(); return; }
      if (kindEl) kindEl.textContent = "物理链路";
      if (titleEl) titleEl.textContent = e.a + " ⇄ " + e.b;
      var load = edgeLoad(e);
      rows.push(["端口", edgePorts(e)]);
      rows.push(["带宽", e.bw + " Mbps"]);
      rows.push(["延迟", e.delay + " ms"]);
      rows.push(["丢包", (e.loss * 100).toFixed(3) + " %"]);
      rows.push(["静态代价", staticCost(e).toFixed(2)]);
      if (S.algo === "custom") {
        rows.push(["演示流", "流 " + ((S.activeFlow || 0) + 1) +
          "/" + FLOW_COUNT]);
        rows.push(["利用率", load ? fmtPct(load.u) : "—"]);
        rows.push(["残余带宽", load ? fmtMbps(load.r) : "—"]);
        rows.push(["当前代价", load && load.c != null
          ? Number(load.c).toFixed(2) : "—"]);
        rows.push(["占用状态", load && load.loaded
          ? "已被前序流占用" : "未占用"]);
        rows.push(["剧本", "连续 " + FLOW_COUNT + " 条流，每条占用所经链路 " +
          Math.round(FLOW_LOAD * 100) + "% 容量"]);
      } else if (S.frame) {
        rows.push(["历史利用率", load && load.u != null
          ? fmtPct(load.u) : "未出现在该帧"]);
        rows.push(["残余带宽", load && load.r != null
          ? fmtMbps(load.r) : "—"]);
        rows.push(["当前代价", load && load.c != null
          ? Number(load.c).toFixed(2) : "—"]);
        rows.push(["数据帧", S.frame.entry.label + " · " +
          S.frame.strategy.toUpperCase() + " · t=" +
          Number(S.frame.t).toFixed(1) + "s"]);
      } else {
        rows.push(["历史利用率", "无历史负载数据"]);
        rows.push(["当前代价", load && load.c != null
          ? Number(load.c).toFixed(2) : "—"]);
      }
      rows.push(["算法状态", edgeRole(e.id, marks)]);
      rows.push(["状态", S.algo === "custom"
        ? "离线示意（3 条流剧本）" : "离线展示（历史/静态数据）"]);
    }

    body.innerHTML = rows.map(function (row) {
      return "<div><dt>" + esc(row[0]) + "</dt><dd>" +
        esc(row[1]) + "</dd></div>";
    }).join("");
    panel.hidden = false;
  }

  function showShowcaseNode(id) {
    S.inspect = { type: "node", id: id };
    hideEdgeTip();
    paintInspect();
  }

  function showShowcaseEdge(edgeId) {
    S.inspect = { type: "edge", id: edgeId };
    hideEdgeTip();
    paintInspect();
  }

  function hideShowcaseInspect() {
    S.inspect = null;
    var panel = $("#showcaseInspector");
    if (panel) panel.hidden = true;
  }

  function refreshInspect() {
    if (S.inspect) paintInspect();
  }

  function updateFlowTabs() {
    var wrap = $("#showcaseFlowTabs");
    if (!wrap) return;
    wrap.hidden = S.algo !== "custom";
    var flow = S.activeFlow || 0;
    $$("#showcaseFlowTabs .algo-btn").forEach(function (btn) {
      var on = Number(btn.getAttribute("data-flow")) === flow;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
  }

  function jumpToFlow(flow) {
    if (!S.flowPhases || !S.flowPhases.length) return;
    flow = Math.max(0, Math.min(flow, S.flowPhases.length - 1));
    pause();
    S.stepIndex = flow === 0 ? -1 : S.flowPhases[flow];
    applyStepView(S.stepIndex);
    updateStepText();
    updateModel();
    updateTrace();
    updateFlowTabs();
    setState("流 " + (flow + 1) + "/" + FLOW_COUNT + " · 待播放");
  }

  function updateLegend() {
    var el = $("#showcaseLegend");
    if (!el) return;
    if (S.algo === "custom") {
      el.hidden = false;
      el.innerHTML =
        '<span>灰=0%</span>' +
        '<span><i class="lg-mid"></i>已占用</span>' +
        '<span><i class="lg-high"></i>≥80%</span>' +
        '<span><i class="lg-over"></i>&gt;100% 超卖</span>' +
        '<span><i class="lg-path"></i>当前流路径</span>' +
        '<span>青色=当前流最短路树</span>' +
        '<span>对比：更新=代价变小 · 不更新=保持</span>' +
        '<span>R=残余带宽</span>';
    } else if (S.algo === "mst") {
      el.hidden = false;
      el.innerHTML =
        '<span><i class="lg-path"></i>最终路径</span>' +
        '<span>青色=已加入生成树</span>' +
        '<span>未变色=未加入树</span>' +
        '<span><i class="lg-path"></i>橙=对比中的成环树径</span>' +
        '<span>w=静态边权</span>';
    } else {
      el.hidden = false;
      el.innerHTML =
        '<span><i class="lg-path"></i>最终路径</span>' +
        '<span>青色=最短路树</span>' +
        '<span>对比：更新=距离变小 · 不更新=保持原值</span>' +
        '<span>w=静态边权 · ~=暂定距离</span>' +
        (S.stepExtras && S.stepExtras.uniformCost
          ? '<span>本拓扑边权均匀</span>' : "") +
        (S.frame ? '<span>悬停/点击链路看历史负载</span>' : "");
    }
  }

  /* ------------------------------------------------------------------ *
   * 逐步渲染：节点/边样式一次批量更新
   * ------------------------------------------------------------------ */
  function applyStepView(target) {
    if (!S.nodes || !S.edges || !S.graph) return;
    var G = S.graph;
    var P = palette();
    var visited = {};
    var tentative = {};
    var distLabels = {};
    var current = null;
    var mst = {};
    var mstRejected = {};
    var finalStep = null;
    var sptEdges = {};
    var compareInfo = {};
    var mstCompare = null;
    var loadedUtil = {};
    var currentFlow = 0;

    for (var i = 0; i <= target && i < S.steps.length; i++) {
      var st = S.steps[i];
      if (!st) continue;
      if (st.flowIndex != null) currentFlow = st.flowIndex;
      if (st.kind === "visit") {
        visited[st.node] = true;
        distLabels[st.node] = st.dist;
        current = st.node;
        delete tentative[st.node];
        if (st.prevEdge) sptEdges[st.prevEdge] = true;
      } else if (st.kind === "relax") {
        if (st.edges) {
          st.edges.forEach(function (b) {
            if (b.accepted && !visited[b.to]) tentative[b.to] = b.newDist;
          });
        } else if (st.accepted && !visited[st.to]) {
          tentative[st.to] = st.newDist;
        }
      } else if (st.kind === "mst") {
        if (st.phase !== "compare") {
          if (st.accepted) mst[st.edge] = true;
          else mstRejected[st.edge] = true;
        }
      } else if (st.kind === "path") {
        finalStep = st;
      } else if (st.kind === "flow") {
        /* 路径已生效：把它的边转为“已占用”，不再是当前琥珀路径；
           同时清掉本轮的访问/松弛标记，下一流从干净状态重新选路。 */
        (st.edges || []).forEach(function (id) {
          if (st.afterUtil && st.afterUtil[id] != null) {
            loadedUtil[id] = st.afterUtil[id];
          }
        });
        finalStep = null;
        visited = {};
        distLabels = {};
        tentative = {};
        sptEdges = {};
        current = null;
      }
    }
    /* Dijkstra 的两阶段视觉：
       - 松弛/对比帧：当前节点的全部出边一起变色；
       - 选节点/提交帧：只有给该节点定距的前驱边进入最短路树并变青色，
         其余对比边恢复原样。
       已确定的 SPT 边在后续帧持续保持青色。 */
    var curStep = target >= 0 ? S.steps[target] : null;
    compareInfo = {};
    if (curStep && curStep.kind === "relax" && curStep.edges) {
      curStep.edges.forEach(function (b) { compareInfo[b.edge] = b; });
    }
    mstCompare = curStep && curStep.kind === "mst" &&
      curStep.phase === "compare" ? curStep : null;

    var activeWeights = (S.algo === "custom" && S.flowWeights[currentFlow])
      ? S.flowWeights[currentFlow]
      : S.weights;
    if (activeWeights) S.weights = activeWeights;
    S.loadedUtil = loadedUtil;
    S.activeFlow = currentFlow;
    S.distState = {
      visited: visited, dist: distLabels, tentative: tentative,
      current: current, algo: S.algo, flow: currentFlow
    };

    var pathNodes = {};
    var pathEdges = {};
    if (finalStep) {
      (finalStep.path || []).forEach(function (id) { pathNodes[id] = true; });
      (finalStep.edges || []).forEach(function (id) { pathEdges[id] = true; });
    }

    var custom = S.algo === "custom";
    var nUpd = [];
    Object.keys(G.nodes).forEach(function (id) {
      var info = G.nodes[id];
      var isPath = !!pathNodes[id];
      var isCurrent = current === id;
      var state = isPath ? "path"
        : (isCurrent ? "path" : (visited[id] ? "selected" : "normal"));
      var img = iconFor(info.group, state);
      var fontColor = P.labelEdge;
      if (finalStep && !isPath) fontColor = P.dimLabel || P.labelEdge;
      else if (isCurrent) fontColor = P.primary || P.nodeLabel || P.labelEdge;
      var size = info.group === "host" ? 22 : 30;
      if (isCurrent) size += 5;
      if (isPath) size += 2;
      var label = (isCurrent ? "▶ " : "") + id;
      var tentativeDist = tentative[id];
      if (distLabels[id] != null) {
        label += "\n" + (custom ? "c " : "d ") +
          fmtDist(distLabels[id], S.algo);
      } else if (tentativeDist != null && isFinite(tentativeDist)) {
        label += "\n~" + fmtDist(tentativeDist, S.algo);
        fontColor = P.dimLabel || P.labelEdge;
      }
      var upd = {
        id: id,
        label: label,
        size: size,
        font: {
          color: fontColor,
          size: (distLabels[id] != null || tentativeDist != null)
            ? 9 : (info.group === "host" ? 10 : 11),
          face: "DejaVu Sans Mono"
        }
      };
      if (img) {
        upd.shape = "image";
        upd.image = img;
      } else {
        upd.shape = "dot";
        upd.color = {
          background: isPath ? P.amber : (visited[id] ? P.fwd : P.nodeBg),
          border: isPath ? P.amber : P.nodeBorder
        };
      }
      nUpd.push(upd);
    });

    var eUpd = [];
    G.edges.forEach(function (e) {
      var label = " ";
      var width = 1.6;
      var color = P.edge;
      var dashes = false;
      var phaseUtil = (activeWeights && activeWeights.util)
        ? activeWeights.util[e.id] : 0;
      var u = custom
        ? (loadedUtil[e.id] != null ? loadedUtil[e.id] : phaseUtil)
        : null;

      if (custom && u != null) {
        if (u <= 0) {
          /* 利用率恰好为 0：明确的空闲灰，与任何非 0 利用率区分 */
          color = P.edge;
          width = 1.5;
          dashes = false;
          label = " ";
        } else if (u > 100) {
          color = P.utilOver;
          width = 2.4;
          dashes = [7, 4];
          label = "超卖";
        } else if (u >= 80) {
          color = P.utilHigh;
          width = 2.3;
          label = Math.round(u) + "%";
        } else {
          color = P.utilMid;
          width = 2.0;
          label = Math.round(u) + "%";
        }
      }
      if (mst[e.id]) {
        color = P.fwd;
        width = 2.8;
        dashes = false;
        label = "树";
      }
      var cost = activeWeights && activeWeights.cost
        ? activeWeights.cost[e.id] : null;
      /* 已加入最短路树的边保持青色 */
      if (sptEdges[e.id]) {
        color = P.fwd;
        width = 2.8;
        dashes = false;
        label = "树";
      }
      /* 对比帧：当前节点的全部出边一起变色；接受/拒绝用不同颜色 */
      var cmp = compareInfo[e.id];
      if (cmp) {
        dashes = !cmp.accepted;
        if (cmp.accepted) {
          color = P.accent;
          width = 3.2;
          label = "更新 " + fmtDist(cmp.newDist, S.algo);
        } else {
          color = P.amber;
          width = 2.6;
          label = "不更新 " + fmtDist(cmp.newDist, S.algo);
        }
      }
      /* Kruskal 对比阶段：候选边和会成环的树径一起变色；
         提交后只有真正加入树的边保持青色，其余恢复原样。 */
      if (mstCompare) {
        if (mstCompare.edge === e.id) {
          color = P.accent;
          width = 3.6;
          dashes = false;
          label = (mstCompare.accepted ? "可加入" : "会成环") +
            " w" + Number(cost).toFixed(2);
        } else if ((mstCompare.cycleEdges || []).indexOf(e.id) >= 0) {
          color = P.amber;
          width = 3.2;
          dashes = false;
          label = "环";
        }
      }
      if (finalStep) {
        if (pathEdges[e.id]) {
          color = P.amber;
          width = 4.4;
          dashes = false;
          label = custom
            ? "R " + fmtMbps(activeWeights.residual[e.id])
            : "w " + Number(cost).toFixed(2);
        } else if (S.algo === "mst" && mst[e.id]) {
          /* 最终路径之外，已加入树的边仍保持青色 */
          width = 2.4;
        } else if (sptEdges[e.id]) {
          /* 最终路径之外，最短路树边仍保持青色 */
          width = 2.4;
        } else if (custom && u != null && u > 0) {
          /* 保留已占用/被避开链路的颜色，让“绕开了什么”可见 */
          width = 2.0;
        } else {
          color = P.edgeDim;
          width = 1;
          dashes = false;
          label = " ";
        }
      }
      eUpd.push({
        id: e.id,
        width: width,
        color: { color: color, highlight: color },
        label: label,
        dashes: dashes,
        font: {
          color: P.labelEdge,
          size: 8,
          face: "DejaVu Sans Mono",
          background: P.labelHalo
        }
      });
    });

    S.nodes.update(nUpd);
    S.edges.update(eUpd);
    refreshInspect();
    updateFlowTabs();
  }

  /* ------------------------------------------------------------------ *
   * 信息卡 / 拓扑选择
   * ------------------------------------------------------------------ */
  /* ------------------------------------------------------------------ *
   * T34：历史采集对比
   * ------------------------------------------------------------------ */
  var STRATEGY_LABELS = { spf: "SPF", mst: "MST", custom: "CUSTOM" };
  var LOAD_LABELS = { heavy: "重载", light: "轻载", custom: "自定义",
                      trap: "贪心陷阱" };
  var STRATEGY_COLORS = {
    spf: "#4F7FC4", mst: "#7EB89E", custom: "#E3A455"
  };

  function compareLoads(datasets) {
    var order = ["heavy", "light", "custom"];
    var seen = {};
    datasets.forEach(function (d) {
      if (d.label) seen[d.label] = true;
    });
    var loads = order.filter(function (k) { return seen[k]; });
    Object.keys(seen).sort().forEach(function (k) {
      if (order.indexOf(k) < 0) loads.push(k);
    });
    return loads;
  }

  function localDatasets(items) {
    var datasets = [];
    var invalid = [];
    (items || []).forEach(function (d) {
      if (d.summary &&
          (d.summary.valid === false ||
           (d.summary.active_flows_peak === 0 &&
            d.summary.valid !== true))) {
        /* 没有活跃流的采集不进入图表；保留用于来源列表提示 */
        d.invalid = true;
        invalid.push(d);
        return;
      }
      datasets.push(d);
    });
    return { datasets: datasets, invalid: invalid };
  }

  function chartTextColors() {
    var css = getComputedStyle(document.documentElement);
    return {
      text: css.getPropertyValue("--text-muted").trim() || "#6b7280",
      line: css.getPropertyValue("--line").trim() || "#e5e7eb",
      main: css.getPropertyValue("--text-main").trim() || "#374151"
    };
  }

  function ensureCompareCharts() {
    if (!window.echarts) return false;
    var utilEl = $("#compareUtilChart");
    if (!utilEl) return false;
    if (!S.compare.charts.util) {
      S.compare.charts.util = window.echarts.init(utilEl);
    }
    return true;
  }

  function emptyChart(title, colors) {
    return {
      title: {
        text: title,
        left: "center",
        top: "42%",
        textStyle: { color: colors.text, fontSize: 12, fontWeight: 400 }
      },
      xAxis: { show: false },
      yAxis: { show: false },
      series: []
    };
  }

  function renderCompareCharts() {
    var colors = chartTextColors();
    if (!ensureCompareCharts()) {
      var stateEl = $("#showcaseCompareState");
      if (stateEl) stateEl.textContent = "ECharts 未加载，无法绘制对比图";
      return;
    }
    var datasets = S.compare.datasets || [];
    var loads = compareLoads(datasets);
    var strategies = S.compare.strategies || [];
    var utilChart = S.compare.charts.util;
    if (!loads.length) {
      utilChart.setOption(emptyChart("暂无采集数据", colors), true);
      return;
    }
    if (!strategies.length) {
      utilChart.setOption(emptyChart("请选择至少一个策略", colors), true);
      return;
    }
    var categories = loads.map(function (k) { return LOAD_LABELS[k] || k; });
    function find(load, strategy) {
      return datasets.filter(function (d) {
        return !d.invalid && d.label === load && d.strategy === strategy;
      })[0] || null;
    }
    var utilSeries = [];
    strategies.forEach(function (strategy) {
      var color = STRATEGY_COLORS[strategy] || "#888";
      var peak = loads.map(function (load) {
        var d = find(load, strategy);
        var v = d && d.summary && d.summary.peak_max_util;
        return (v == null) ? null : Number(v);
      });
      var avg = loads.map(function (load) {
        var d = find(load, strategy);
        var v = d && d.summary && d.summary.mean_active_link_peak_util;
        return (v == null) ? null : Number(v);
      });
      utilSeries.push({
        name: STRATEGY_LABELS[strategy] + " 峰值",
        type: "bar",
        data: peak,
        barMaxWidth: 26,
        itemStyle: { color: color },
        emphasis: { focus: "series" }
      });
      utilSeries.push({
        name: STRATEGY_LABELS[strategy] + " 活跃链路峰值均",
        type: "bar",
        data: avg,
        barMaxWidth: 26,
        itemStyle: { color: color, opacity: 0.45 },
        emphasis: { focus: "series" }
      });
    });
    var axisCommon = {
      axisLabel: { color: colors.text, fontSize: 9 },
      axisLine: { lineStyle: { color: colors.line } },
      splitLine: { lineStyle: { color: colors.line } }
    };
    utilChart.setOption({
      color: Object.values(STRATEGY_COLORS),
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: function (params) {
          var lines = [params[0] ? params[0].axisValue : ""];
          params.forEach(function (p) {
            lines.push(p.marker + p.seriesName + "：" +
              (p.value == null ? "未采集" : Number(p.value).toFixed(2) + "%"));
          });
          return lines.join("<br>");
        }
      },
      legend: {
        top: 2,
        type: "scroll",
        textStyle: { color: colors.text, fontSize: 9 },
        itemWidth: 10,
        itemHeight: 7
      },
      grid: { left: 40, right: 14, top: 46, bottom: 26 },
      xAxis: Object.assign({ type: "category", data: categories }, axisCommon),
      yAxis: Object.assign({
        type: "value", name: "%", nameTextStyle: { color: colors.text }
      }, axisCommon),
      series: utilSeries
    }, true);

  }

  function renderCompareRuns() {
    var stateEl = $("#showcaseCompareState");
    var body = $("#compareRuns");
    if (!body) return;
    var datasets = (S.compare.datasets || []).slice();
    (S.compare.invalid || []).forEach(function (d) {
      if (datasets.indexOf(d) < 0) datasets.push(d);
    });
    datasets.sort(function (a, b) {
      return String(b.started_at || "").localeCompare(String(a.started_at || ""));
    });
    var validCount = (S.compare.datasets || []).filter(function (d) {
      return !d.invalid;
    }).length;
    var invalidCount = (S.compare.invalid || []).length;
    if (stateEl) {
      stateEl.textContent = S.compare.loading
        ? "正在读取数据…"
        : (validCount
          ? "本机实测采集 · 非实时 · " + validCount + " 组" +
            (S.compare.topologyName ? " · " + S.compare.topologyName : "")
          : "暂无本机实测采集；以该拓扑为启动基线跑一次压测后生成。");
      if (invalidCount) {
        stateEl.textContent += " · 忽略无效采集 " + invalidCount + " 个（无活跃流）";
      }
      if (S.compare.error) stateEl.textContent += " · " + S.compare.error;
    }
    body.innerHTML = "";
    if (!datasets.length) {
      var empty = document.createElement("div");
      empty.className = "compare-empty";
      empty.textContent = "暂无本机实测采集。以该拓扑为启动基线跑一次 P3 压测后会自动生成。";
      body.appendChild(empty);
      return;
    }
    datasets.forEach(function (d) {
      var row = document.createElement("div");
      row.className = "compare-run";
      var src = document.createElement("strong");
      src.textContent = d.source;
      var label = document.createElement("span");
      label.textContent = LOAD_LABELS[d.label] || d.label || "—";
      var strategy = document.createElement("span");
      strategy.textContent = STRATEGY_LABELS[d.strategy] || d.strategy || "—";
      var detail = document.createElement("span");
      var sm = d.summary || {};
      var bits = [];
      if (sm.peak_max_util != null) bits.push("峰 " + Number(sm.peak_max_util).toFixed(1) + "%");
      if (sm.mean_active_link_peak_util != null) {
        bits.push("活跃峰均 " + Number(sm.mean_active_link_peak_util).toFixed(1) + "%" +
          (sm.active_links != null ? "（" + sm.active_links + " 条活跃链路）" : ""));
      }
      if (sm.samples != null) bits.push(sm.samples + " 样本");
      if (d.started_at) bits.push(d.started_at);
      if (d.note) bits.push(d.note);
      detail.textContent = d.invalid
        ? "无效采集：没有活跃流，未进入图表"
        : (bits.join(" · ") || "未提供摘要");
      row.appendChild(src);
      row.appendChild(label);
      row.appendChild(strategy);
      row.appendChild(detail);
      body.appendChild(row);
    });
  }

  function compareTopologyGroups(items) {
    var groups = {};
    (items || []).forEach(function (d) {
      var sig = d.signature || d.topology_signature;
      if (!sig) return;
      var group = groups[sig] || (groups[sig] = {
        signature: sig,
        name: d.topology_name || sig,
        items: [],
        newest: ""
      });
      group.items.push(d);
      var stamp = String(d.started_at || "");
      if (stamp > group.newest) group.newest = stamp;
      if (d.topology_name) group.name = d.topology_name;
    });
    return groups;
  }

  function fillCompareTopologySelect(groups) {
    var select = $("#compareTopology");
    if (!select) return;
    select.innerHTML = "";
    var auto = document.createElement("option");
    auto.value = "";
    auto.textContent = "自动（最新采集）";
    select.appendChild(auto);
    var keys = Object.keys(groups).sort(function (a, b) {
      return String(groups[b].newest).localeCompare(String(groups[a].newest));
    });
    keys.forEach(function (sig) {
      var group = groups[sig];
      var opt = document.createElement("option");
      opt.value = sig;
      opt.textContent = group.name + " · " + group.items.length + " 组";
      select.appendChild(opt);
    });
    select.value = (S.compare.capturePinned && S.compare.captureSignature)
      ? S.compare.captureSignature : "";
  }

  function loadCompareData() {
    var seq = (S.compare.seq || 0) + 1;
    S.compare.seq = seq;
    S.compare.loading = true;
    S.compare.error = "";
    S.compare.invalid = [];
    renderCompareRuns();
    var allPromise = apiJson("/api/showcase/datasets")
      .then(function (data) { return data.datasets || []; })
      .catch(function (err) {
        if (seq === S.compare.seq) {
          S.compare.error = "本机采集不可用：" + err.message;
        }
        return [];
      });
    return allPromise.then(function (items) {
      if (seq !== S.compare.seq) return;
      S.compare.allDatasets = items;
      var groups = compareTopologyGroups(items);
      var sig = null;
      if (S.compare.capturePinned && groups[S.compare.captureSignature]) {
        sig = S.compare.captureSignature;
      } else if (S.compare.capturePinned) {
        S.compare.capturePinned = false;
      }
      if (!sig) {
        sig = Object.keys(groups).sort(function (a, b) {
          return String(groups[b].newest).localeCompare(
            String(groups[a].newest));
        })[0] || null;
      }
      S.compare.captureSignature = sig;
      fillCompareTopologySelect(groups);
      if (!sig) {
        S.compare.datasets = [];
        S.compare.invalid = [];
        S.compare.topologyName = null;
        S.compare.loading = false;
        renderCompareRuns();
        renderCompareCharts();
        return;
      }
      var group = groups[sig];
      S.compare.topologyName = group.name;
      var local = group.items.map(function (d) {
        return Object.assign({}, d, {
          sourceKey: "local", source: "本机采集"
        });
      });
      var filtered = localDatasets(local);
      S.compare.datasets = filtered.datasets;
      S.compare.invalid = filtered.invalid;
      S.compare.loading = false;
      renderCompareRuns();
      renderCompareCharts();
      setTimeout(resizeCompareCharts, 30);
    });
  }

  function resizeCompareCharts() {
    if (S.compare.charts.util) S.compare.charts.util.resize();
  }

  function readCompareStrategies() {
    var boxes = $$("#compareStrategies input:checked");
    return boxes.map(function (b) { return b.value; });
  }

  /* ------------------------------------------------------------------ *
   * T35：局限性分析（P3 算法推演）
   * ------------------------------------------------------------------ */
  function limNote(text, isError) {
    var el = $("#limitNote");
    if (!el) return;
    el.textContent = text || "";
    el.classList.toggle("is-error", !!isError);
  }

  function limitationIsAnalysis(data) {
    return !!(data && data.kind === "flow_analysis" && data.strategies);
  }

  function limitationSeries(data) {
    if (!data) return null;
    if (limitationIsAnalysis(data)) {
      var strategy = S.limitation.strategy;
      if (!data.strategies[strategy]) {
        strategy = data.default_strategy || Object.keys(data.strategies)[0];
        S.limitation.strategy = strategy;
      }
      return data.strategies[strategy] || null;
    }
    return {
      label: data.label || "离线数据",
      steps: data.samples || [],
      summary: data.summary || {},
      legacy: true
    };
  }

  function limitationSteps(data) {
    var series = limitationSeries(data);
    return (series && series.steps) || [];
  }

  function limitationBottleneck(data) {
    var series = limitationSeries(data);
    if (series && series.summary && series.summary.bottleneck) {
      return series.summary.bottleneck;
    }
    return (data && (data.min_cut_link || data.bottleneck)) || null;
  }

  function limitationScenarioList() {
    return (S.topologies || []).filter(function (topo) {
      return topo && topo.limitation && topo.limitation.file;
    });
  }

  function limitationScenario(id) {
    return limitationScenarioList().filter(function (topo) {
      return topo.id === id;
    })[0] || null;
  }

  function updateLimitationStrategyButtons() {
    $$("#limitStrategies [data-limit-strategy]").forEach(function (btn) {
      var on = btn.getAttribute("data-limit-strategy") ===
        S.limitation.strategy;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
  }

  function updateLimitationFlowButtons() {
    $$("#limitFlowTabs [data-limit-step]").forEach(function (btn) {
      var on = Number(btn.getAttribute("data-limit-step")) ===
        S.limitation.index;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
  }

  function fillLimitationFlowButtons(data) {
    var box = $("#limitFlowTabs");
    if (!box) return;
    box.innerHTML = "";
    if (!limitationIsAnalysis(data)) {
      box.hidden = true;
      return;
    }
    var steps = limitationSteps(data);
    box.hidden = !steps.length;
    steps.forEach(function (step, index) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "algo-btn";
      btn.setAttribute("data-limit-step", String(index));
      btn.setAttribute("role", "tab");
      btn.textContent = step.flow_id || "初始";
      btn.title = step.flow_label || "";
      box.appendChild(btn);
    });
    updateLimitationFlowButtons();
  }

  function renderLimitationKnowledge(data) {
    var card = $("#limitKnowledge");
    if (!card) return;
    var knowledge = data && data.knowledge;
    var title = $("#limitKnowledgeTitle");
    var summary = $("#limitKnowledgeSummary");
    var facts = $("#limitKnowledgeFacts");
    var table = $("#limitComparison");
    if (!knowledge) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    if (title) title.textContent = knowledge.title || "局限性说明";
    if (summary) summary.textContent = knowledge.summary || "";
    if (facts) {
      facts.innerHTML = "";
      (knowledge.facts || []).forEach(function (row) {
        var div = document.createElement("div");
        var dt = document.createElement("dt");
        var dd = document.createElement("dd");
        dt.textContent = row.term || "";
        dd.textContent = row.text || "";
        div.appendChild(dt);
        div.appendChild(dd);
        facts.appendChild(div);
      });
    }
    if (table) {
      table.innerHTML = "";
      var rows = knowledge.comparison || [];
      if (rows.length) {
        var head = document.createElement("tr");
        ["策略", "峰值", "超卖", "F1 跳数"].forEach(function (text) {
          var th = document.createElement("th");
          th.textContent = text;
          head.appendChild(th);
        });
        table.appendChild(head);
        rows.forEach(function (row) {
          var tr = document.createElement("tr");
          if (row.strategy === S.limitation.strategy) {
            tr.className = "is-current";
          }
          [row.label || String(row.strategy || "").toUpperCase(),
           row.peak_max_util != null ? fmtPct(row.peak_max_util) : "—",
           row.overcommit_flows != null ? String(row.overcommit_flows) : "—",
           row.f1_switch_hops != null ? String(row.f1_switch_hops) : "—"
          ].forEach(function (value) {
            var td = document.createElement("td");
            td.textContent = value;
            tr.appendChild(td);
          });
          table.appendChild(tr);
        });
      }
    }
  }

  function setLimitationStrategy(strategy) {
    var data = S.limitation.data;
    if (!limitationIsAnalysis(data) || !data.strategies[strategy]) return;
    if (S.limitation.strategy === strategy &&
        S.limitation.index === 0) return;
    stopLimitationPlay();
    S.limitation.strategy = strategy;
    S.limitation.index = 0;
    updateLimitationStrategyButtons();
    renderLimitationKnowledge(data);
    setLimitationIndex(0);
  }

  function setLimitationStep(index) {
    var steps = limitationSteps(S.limitation.data);
    if (!steps.length) return;
    stopLimitationPlay();
    setLimitationIndex(index);
  }

  function loadLimitationScenario(id) {
    var topo = limitationScenario(id);
    if (!topo) {
      clearLimitationData("当前没有可用的局限性分析场景。");
      return Promise.resolve();
    }
    S.limitation.scenarioId = topo.id;
    var select = $("#limitScenario");
    if (select) select.value = topo.id;
    clearLimitationData("正在读取分析数据…");
    return loadLimitationUrl(DATA_BASE + topo.limitation.file, false);
  }

  function initLimitationScenarios() {
    var box = $("#limitScenario");
    var list = limitationScenarioList();
    if (!list.length) {
      if (box) box.innerHTML = "";
      clearLimitationData("当前没有可用的局限性分析场景。");
      return;
    }
    if (box) {
      box.innerHTML = "";
      list.forEach(function (topo) {
        var opt = document.createElement("option");
        opt.value = topo.id;
        opt.textContent = topo.limitation.label || topo.name || topo.id;
        box.appendChild(opt);
      });
    }
    var wanted = S.limitation.scenarioId;
    if (!limitationScenario(wanted)) {
      var def = S.manifest && S.manifest.limitation_default;
      wanted = (def && def.topology_id) || "";
    }
    if (!limitationScenario(wanted)) wanted = list[0].id;
    if (box) box.value = wanted;
    if (S.limitation.scenarioId !== wanted || !S.limitation.data) {
      loadLimitationScenario(wanted);
    }
  }

  function ensureLimitationScenario() {
    if (!S.manifest) return;
    initLimitationScenarios();
  }

  function clearLimitationTimer() {
    if (S.limitation.timer) {
      clearTimeout(S.limitation.timer);
      S.limitation.timer = null;
    }
  }

  function updateLimitationPlayButton() {
    var btn = $("#limitPlay");
    if (btn) btn.textContent = S.limitation.playing ? "暂停" : "播放";
  }

  function limitationCurrentSample() {
    var steps = limitationSteps(S.limitation.data);
    if (!steps.length) return null;
    var idx = Math.max(0, Math.min(S.limitation.index, steps.length - 1));
    return steps[idx];
  }

  function limitationEdgeUtil(edge, sample) {
    if (!sample || !sample.links) return null;
    var direct = sample.links[pairKey(edge.a, edge.b)];
    if (direct != null) return Number(direct);
    var alt = sample.links[edge.a + "|" + edge.b];
    if (alt != null) return Number(alt);
    var alt2 = sample.links[edge.b + "|" + edge.a];
    return alt2 != null ? Number(alt2) : null;
  }

  function paintLimitationFrame() {
    var data = S.limitation.data;
    if (!data || !S.limitation.network || !S.limitation.nodes) return;
    var sample = limitationCurrentSample();
    var P = palette();
    var analysis = limitationIsAnalysis(data);
    var pathSet = {};
    if (sample && sample.path) {
      sample.path.forEach(function (name, i, path) {
        if (i > 0) pathSet[pairKey(path[i - 1], name)] = true;
      });
    }
    var cut = limitationBottleneck(data);
    var cutKey = cut ? pairKey(cut.a, cut.b) : null;
    var cutNodes = {};
    if (cut) {
      cutNodes[cut.a] = true;
      cutNodes[cut.b] = true;
    }
    var nUpd = [];
    (data.spec.switches || []).forEach(function (sw) {
      var alarm = cutNodes[sw.name] && cut && cut.peak_util != null &&
        cut.peak_util >= 80;
      var img = iconFor("switch", alarm ? "alarm" : "normal");
      nUpd.push({
        id: sw.name, label: sw.name,
        shape: img ? "image" : "dot", image: img || undefined,
        size: img ? 30 : 14,
        font: { color: P.nodeLabel || P.labelEdge, size: 11,
                face: "DejaVu Sans Mono" }
      });
    });
    (data.spec.hosts || []).forEach(function (h) {
      var alarm = cutNodes[h.name] && cut && cut.peak_util != null &&
        cut.peak_util >= 80;
      var img = iconFor("host", alarm ? "alarm" : "normal");
      nUpd.push({
        id: h.name, label: h.name,
        shape: img ? "image" : "dot", image: img || undefined,
        size: img ? 22 : 12,
        font: { color: P.nodeLabel || P.labelEdge, size: 10,
                face: "DejaVu Sans Mono" }
      });
    });
    var eUpd = [];
    S.limitation.edges.get().forEach(function (edge) {
      var info = S.limitation.edgeMap[edge.id];
      if (!info) return;
      var u = limitationEdgeUtil(info, sample);
      var color = P.edge;
      var width = 1.5;
      var label = " ";
      var dashes = false;
      if (u != null && u > 0.05) {
        if (u > 100) {
          color = P.utilOver; width = 4.6; dashes = [7, 4];
          label = "超卖";
        } else if (u >= 80) {
          color = P.utilHigh; width = 4.6;
          label = Math.round(u) + "%";
        } else if (u >= 40) {
          color = P.utilMid; width = 3.2;
        } else {
          color = P.utilLow; width = 2.2;
        }
      }
      if (pathSet[pairKey(info.a, info.b)]) {
        width = Math.max(width, 4.8);
        if (u != null && u > 100) {
          color = P.utilOver;
          dashes = [7, 4];
          label = "超卖";
        } else {
          color = P.amber;
          if (label === " ") label = "当前流";
        }
      }
      if (cut && cutKey === pairKey(info.a, info.b)) {
        width = Math.max(width, 4.8);
        if (label === " ") label = "瓶颈";
      }
      eUpd.push({
        id: edge.id, width: width,
        color: { color: color, highlight: color },
        label: label, dashes: dashes,
        font: { color: P.labelEdge, size: 9,
                face: "DejaVu Sans Mono", background: P.labelHalo }
      });
    });
    S.limitation.nodes.update(nUpd);
    S.limitation.edges.update(eUpd);
    var steps = limitationSteps(data);
    var total = steps.length || 0;
    var t = sample ? Number(sample.t) : 0;
    var dur = data.duration_s != null ? Number(data.duration_s) : 0;
    if ($("#limitT")) {
      if (analysis) {
        $("#limitT").textContent = "步骤 " + (S.limitation.index + 1) +
          "/" + total + " · " +
          ((sample && sample.flow_label) || "初始");
      } else {
        $("#limitT").textContent =
          t.toFixed(1) + " s / " + dur.toFixed(1) + " s";
      }
    }
    if ($("#limitMax")) $("#limitMax").textContent =
      sample && sample.max_util != null ? fmtPct(sample.max_util) : "—";
    if ($("#limitAvg")) $("#limitAvg").textContent =
      sample && sample.avg_util != null ? fmtPct(sample.avg_util) : "—";
    if ($("#limitActive")) $("#limitActive").textContent =
      sample && sample.active_flows != null ? String(sample.active_flows) : "—";
    if ($("#limitSources")) {
      if (analysis) {
        $("#limitSources").textContent =
          (sample && sample.flow_label) || "—";
      } else {
        var srcs = data.trace && data.trace.sources;
        $("#limitSources").textContent = srcs && srcs.length
          ? srcs.join(" / ") : "—";
      }
    }
    if ($("#limitPath")) {
      if (analysis && sample && sample.switch_path &&
          sample.switch_path.length) {
        $("#limitPath").textContent = sample.switch_path.join("→") +
          " · " + sample.switch_hops + " 跳";
      } else {
        $("#limitPath").textContent = "—";
      }
    }
    if ($("#limitOvercommit")) {
      if (analysis && sample) {
        var overText = (sample.overcommit_flows || 0) + " 条流";
        if (sample.overcommit_links && sample.overcommit_links.length) {
          overText += " · " + sample.overcommit_links.map(function (item) {
            return item.a + "–" + item.b + " " + fmtPct(item.util);
          }).join("、");
        }
        $("#limitOvercommit").textContent = overText;
      } else {
        $("#limitOvercommit").textContent = "—";
      }
    }
    if ($("#limitBottleneck")) {
      $("#limitBottleneck").textContent = cut
        ? cut.a + "–" + cut.b + (cut.peak_util != null
          ? " · 峰值 " + fmtPct(cut.peak_util) : "")
        : "—";
    }
    if ($("#limitMc")) {
      if (analysis) {
        $("#limitMc").textContent = (data.knowledge &&
          data.knowledge.conclusion) || "—";
      } else {
        var cutCap = cut && cut.capacity_mbps;
        if (cutCap == null && cut) {
          (data.spec.links || []).forEach(function (link) {
            if (pairKey(link.a, link.b) === pairKey(cut.a, cut.b)) {
              cutCap = link.bw;
            }
          });
        }
        $("#limitMc").textContent = cut
          ? ("瓶颈链路：" + cut.a + "–" + cut.b + "，容量 " +
             (cutCap != null ? cutCap + " Mbps" : "—") +
             "；红/紫表示该离线数据中负载最高的链路。")
          : "该离线数据没有提供瓶颈链路信息。";
      }
    }
    limNote(analysis
      ? ("P3 算法推演 · 非实测 · 步骤 " + (S.limitation.index + 1) +
         "/" + total)
      : ("离线数据 · 非实时 · 第 " + (S.limitation.index + 1) +
         "/" + total + " 帧"));
  }

  function renderLimitation() {
    var data = S.limitation.data;
    var container = $("#limitCanvas");
    if (!data || !data.spec || !container) return;
    var visLib = window.vis;
    if (!visLib) {
      limNote("vis-network 未加载，无法绘制局限性分析", true);
      return;
    }
    var P = palette();
    var nodeData = [];
    (data.spec.switches || []).forEach(function (s) {
      var img = iconFor("switch", "normal");
      nodeData.push({
        id: s.name, label: s.name, group: "switch",
        x: Number(s.x), y: Number(s.y), fixed: true,
        shape: img ? "image" : "dot", image: img || undefined,
        size: img ? 30 : 14,
        font: { color: P.nodeLabel || P.labelEdge, size: 11,
                face: "DejaVu Sans Mono" }
      });
    });
    (data.spec.hosts || []).forEach(function (h) {
      var img = iconFor("host", "normal");
      nodeData.push({
        id: h.name, label: h.name, group: "host",
        x: Number(h.x), y: Number(h.y), fixed: true,
        shape: img ? "image" : "dot", image: img || undefined,
        size: img ? 22 : 12,
        font: { color: P.nodeLabel || P.labelEdge, size: 10,
                face: "DejaVu Sans Mono" }
      });
    });
    var edgeData = [];
    var edgeMap = {};
    (data.spec.links || []).forEach(function (l, i) {
      var id = edgeIdFor(l, i);
      edgeMap[id] = l;
      edgeData.push({
        id: id, from: l.a, to: l.b,
        color: { color: P.edge, highlight: P.edge },
        width: 1.5, label: " ",
        font: { color: P.labelEdge, size: 9,
                face: "DejaVu Sans Mono", background: P.labelHalo },
        smooth: { enabled: true, type: "continuous", roundness: 0.42 },
        arrows: { to: { enabled: false } }
      });
    });
    if (!S.limitation.network) {
      S.limitation.nodes = new visLib.DataSet(nodeData);
      S.limitation.edges = new visLib.DataSet(edgeData);
      S.limitation.network = new visLib.Network(
        container, { nodes: S.limitation.nodes, edges: S.limitation.edges },
        { physics: { enabled: false },
          interaction: { dragNodes: false, hover: true,
                         tooltipDelay: 999999 },
          nodes: { borderWidth: 0 }, edges: { selectionWidth: 0 } });
      var ro = new ResizeObserver(function () {
        if (!S.limitation.network) return;
        clearTimeout(S.limitation._resize);
        S.limitation._resize = setTimeout(function () {
          S.limitation.network.setSize("100%", "100%");
          S.limitation.network.redraw();
        }, 140);
      });
      ro.observe(container);
    } else {
      S.limitation.nodes.clear();
      S.limitation.edges.clear();
      S.limitation.nodes.add(nodeData);
      S.limitation.edges.add(edgeData);
    }
    S.limitation.edgeMap = edgeMap;
    requestAnimationFrame(function () {
      if (!S.limitation.network) return;
      S.limitation.network.setSize("100%", "100%");
      S.limitation.network.fit({ animation: false });
      paintLimitationFrame();
      S.limitation.network.redraw();
    });
  }

  function setLimitationIndex(idx, fromPlay) {
    var data = S.limitation.data;
    var steps = limitationSteps(data);
    if (!steps.length) return;
    var max = steps.length - 1;
    idx = Math.max(0, Math.min(max, idx));
    S.limitation.index = idx;
    updateLimitationFlowButtons();
    paintLimitationFrame();
    if (fromPlay && idx >= max) {
      stopLimitationPlay();
    }
  }

  function stopLimitationPlay() {
    clearLimitationTimer();
    S.limitation.playing = false;
    updateLimitationPlayButton();
  }

  function limitTick() {
    clearLimitationTimer();
    if (!S.limitation.playing) return;
    var steps = limitationSteps(S.limitation.data);
    if (!steps.length || S.limitation.index >= steps.length - 1) {
      stopLimitationPlay();
      return;
    }
    setLimitationIndex(S.limitation.index + 1, true);
    S.limitation.timer = setTimeout(limitTick, 900);
  }

  function playLimitation() {
    var steps = limitationSteps(S.limitation.data);
    if (!steps.length) return;
    if (S.limitation.index >= steps.length - 1) {
      setLimitationIndex(0);
    }
    S.limitation.playing = true;
    updateLimitationPlayButton();
    limitTick();
  }

  function showLimitationData(data, autoplay) {
    S.limitation.data = data;
    if (limitationIsAnalysis(data)) {
      S.limitation.strategy = data.default_strategy ||
        Object.keys(data.strategies)[0] || "custom";
    } else {
      S.limitation.strategy = "custom";
    }
    S.limitation.index = 0;
    stopLimitationPlay();
    var source = $("#limitSource");
    if (source) {
      source.textContent = (data.label || data.id || "离线数据") +
        " · " + (data.notice || "离线数据 · 非实时");
    }
    updateLimitationStrategyButtons();
    renderLimitationKnowledge(data);
    fillLimitationFlowButtons(data);
    renderLimitation();
    setLimitationIndex(0);
    if (autoplay) playLimitation();
  }

  function clearLimitationData(text) {
    S.limitation.data = null;
    stopLimitationPlay();
    if (S.limitation.nodes) S.limitation.nodes.clear();
    if (S.limitation.edges) S.limitation.edges.clear();
    if ($("#limitFlowTabs")) $("#limitFlowTabs").innerHTML = "";
    if ($("#limitKnowledge")) $("#limitKnowledge").hidden = true;
    if ($("#limitSource")) $("#limitSource").textContent = "暂无分析数据";
    if ($("#limitMax")) $("#limitMax").textContent = "—";
    if ($("#limitAvg")) $("#limitAvg").textContent = "—";
    if ($("#limitT")) $("#limitT").textContent = "—";
    if ($("#limitActive")) $("#limitActive").textContent = "—";
    if ($("#limitSources")) $("#limitSources").textContent = "—";
    if ($("#limitPath")) $("#limitPath").textContent = "—";
    if ($("#limitOvercommit")) $("#limitOvercommit").textContent = "—";
    if ($("#limitBottleneck")) $("#limitBottleneck").textContent = "—";
    if ($("#limitMc")) $("#limitMc").textContent = "—";
    limNote(text || "暂无分析数据", false);
  }

  function loadLimitationUrl(url, autoplay) {
    var seq = (S.limitation.loadSeq || 0) + 1;
    S.limitation.loadSeq = seq;
    S.limitation.loading = true;
    limNote("正在读取分析数据…");
    return apiJson(url).then(function (data) {
      if (seq !== S.limitation.loadSeq) return;
      S.limitation.loading = false;
      showLimitationData(data, autoplay);
    }).catch(function (err) {
      if (seq !== S.limitation.loadSeq) return;
      S.limitation.loading = false;
      clearLimitationData("分析数据读取失败：" + err.message);
    });
  }

  function refreshInfo() {
    var topo = S.selected;
    var spec = S.spec || {};
    if ($("#showcaseSwitches")) $("#showcaseSwitches").textContent = (spec.switches || []).length;
    if ($("#showcaseHosts")) $("#showcaseHosts").textContent = (spec.hosts || []).length;
    if ($("#showcaseLinks")) $("#showcaseLinks").textContent = (spec.links || []).length;
    if ($("#showcaseEndpoints")) {
      $("#showcaseEndpoints").textContent = S.endpoints
        ? (S.endpoints.src + " → " + S.endpoints.dst)
        : "—";
    }
    if ($("#showcaseHistory")) $("#showcaseHistory").textContent = historyText(topo);
    var note = $("#showcaseNote");
    if (note) {
      note.textContent = topo && topo.notes
        ? topo.notes
        : "动画不自动播放、不循环；切换页签会暂停。";
    }
    var cmp = $("#showcaseCompareState");
    if (cmp && S.tab !== "compare") {
      var hist = (topo && topo.history) || [];
      cmp.textContent = hist.length
        ? ("已打包历史：" + hist.map(function (h) { return h.label || h.load; }).join("、"))
        : "当前拓扑暂无历史采集；T34 将合并本机压测采集。";
    }
    updateKnowledge();
    updateModel();
    updateTrace();
    updateLegend();
  }

  function loadHistoryFor(topo) {
    S.history = {};
    S.frame = null;
    var entries = (topo && topo.history) || [];
    var loads = entries.map(function (h) { return h.load; }).filter(Boolean);
    if (loads.indexOf(S.load) < 0) S.load = loads[0] || "heavy";
    fillLoadSelect();
    if (!entries.length) {
      if (S.algo === "custom") buildSteps();
      return Promise.resolve();
    }
    S.historyLoading = true;
    return Promise.all(entries.map(function (h) {
      if (!h.file) return null;
      return apiJson(DATA_BASE + h.file).then(function (data) {
        S.history[h.file] = data;
        return data;
      }).catch(function () {
        S.history[h.file] = null;
        return null;
      });
    })).then(function () {
      S.historyLoading = false;
      if (topoKey(S.selected) !== topoKey(topo)) return;
      if (S.algo === "custom") {
        buildSteps();
      } else {
        S.frame = pickFrame();
        refreshInfo();
        refreshInspect();
      }
    });
  }

  function selectTopology(id) {
    var topo = S.topologies.filter(function (t) { return t.id === id; })[0];
    if (!topo) return;
    S.selected = topo;
    S.spec = null;
    S.graph = null;
    S.endpoints = null;
    S.frame = null;
    S.history = {};
    S.stepExtras = null;
    S.weights = null;
    S.savedPos = readPositions(topo);
    S.needsFit = true;
    stopPlayback(true);
    S.steps = [];
    hideShowcaseInspect();
    hideEdgeTip();
    refreshInfo();
    updateStepText();
    setStatus("正在读取拓扑 " + topo.name + "…");
    fetchSpecFor(topo).then(function (spec) {
      if (topoKey(S.selected) !== topoKey(topo)) return;
      S.spec = spec;
      S.graph = graphOf(spec);
      S.endpoints = findEndpoints(spec);
      refreshInfo();
      if (isShowcase()) renderTopology();
      buildSteps();
      setStatus("算法示意 · 选择算法后点击播放（不自动播放）" +
        " · 可拖动节点、点击节点/链路查看详情" +
        (topo.source === "library" ? " · 来自实时拓扑库" : ""));
      loadHistoryFor(topo);
      if (S.tab === "compare") loadCompareData();
    }).catch(function (err) {
      setStatus("拓扑读取失败：" + err.message, true);
    });
  }

  function setTab(tab) {
    S.tab = tab;
    $$(".showcase-tab").forEach(function (btn) {
      var on = btn.getAttribute("data-showcase-tab") === tab;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    var panes = {
      algorithm: $("#showcaseAlgorithmPane"),
      compare: $("#showcaseComparePane"),
      limitation: $("#showcaseLimitationPane")
    };
    Object.keys(panes).forEach(function (key) {
      if (!panes[key]) return;
      panes[key].hidden = key !== tab;
      panes[key].classList.toggle("is-active", key === tab);
    });
    if (tab === "algorithm" && isShowcase()) {
      pause();
      renderTopology();
    } else {
      pause();
      hideShowcaseInspect();
      hideEdgeTip();
    }
    if (tab === "compare" && isShowcase()) {
      loadCompareData();
      setTimeout(resizeCompareCharts, 80);
    }
    if (tab === "limitation" && isShowcase()) {
      stopLimitationPlay();
      ensureLimitationScenario();
      setTimeout(function () {
        if (S.limitation.network) {
          S.limitation.network.setSize("100%", "100%");
          S.limitation.network.fit({ animation: false });
          S.limitation.network.redraw();
        }
      }, 80);
    } else {
      stopLimitationPlay();
    }
  }

  function refreshLibrary(silent) {
    if (S.libraryLoading) return Promise.resolve();
    S.libraryLoading = true;
    return loadLibrary().then(function () {
      S.topologies = mergeTopologies(S.bundled);
      var currentId = S.selected ? S.selected.id : null;
      var same = null;
      if (currentId) {
        same = S.topologies.filter(function (t) {
          return t.id === currentId;
        })[0] || null;
      }
      if (currentId && same) {
        S.selected = same;
        fillSelector();
        refreshInfo();
        if (!silent && same.library_file) {
          selectTopology(same.id);
          return;
        }
      } else if (S.topologies.length) {
        fillSelector();
        selectTopology(S.topologies[0].id);
      } else {
        S.selected = null;
        fillSelector();
      }
      if (S.tab === "limitation" && isShowcase()) {
        initLimitationScenarios();
      }
      if (!silent) {
        setStatus("拓扑库已刷新 · 共 " + S.topologies.length +
          " 个拓扑（内置 + 实时库）");
      }
    }).finally(function () { S.libraryLoading = false; });
  }

  function loadManifest() {
    if (S.loading) return Promise.resolve();
    S.loading = true;
    setStatus("正在读取本地展示数据…");
    return Promise.all([apiJson(MANIFEST_URL), loadLibrary()])
      .then(function (results) {
        S.manifest = results[0];
        S.bundled = results[0].topologies || [];
        S.topologies = mergeTopologies(S.bundled);
        if (!S.topologies.length) throw new Error("manifest 中没有拓扑");
        fillSelector();
        var saved = null;
        try { saved = localStorage.getItem("sdnviz.showcase.topology"); } catch (e) {}
        var initial = S.topologies.filter(function (t) { return t.id === saved; })[0] ||
          S.topologies[0];
        selectTopology(initial.id);
        if (S.tab === "limitation") ensureLimitationScenario();
      }).catch(function (err) {
        S.error = err.message;
        setStatus("展示数据读取失败：" + err.message, true);
      }).finally(function () { S.loading = false; });
  }

  function onAppView(ev) {
    if (!ev.detail || ev.detail.view !== "showcase") {
      pause();
      return;
    }
    if (!S.manifest) {
      loadManifest();
    } else {
      refreshLibrary(true);
      if (S.spec) setTimeout(function () { renderTopology(); }, 30);
      if (S.tab === "compare") {
        loadCompareData();
        setTimeout(resizeCompareCharts, 80);
      }
      if (S.tab === "limitation") {
        ensureLimitationScenario();
        setTimeout(function () {
          if (S.limitation.network) {
            S.limitation.network.setSize("100%", "100%");
            S.limitation.network.redraw();
          }
        }, 80);
      }
    }
  }

  function bindNav() {
    $$(".app-nav-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var view = btn.getAttribute("data-app-view");
        if (window.__demo && window.__demo.setAppView) {
          if (window.__demo.setAppView(view) === false) return;
        } else {
          document.body.classList.toggle("is-showcase", view === "showcase");
          document.body.dataset.appView = view;
          var live = $("#liveWorkspace");
          var show = $("#appShowcase");
          if (live) live.hidden = view === "showcase";
          if (show) show.hidden = view !== "showcase";
        }
        if (view === "showcase") onAppView({ detail: { view: "showcase" } });
      });
    });
    var exit = $("#showcaseExit");
    if (exit) exit.addEventListener("click", function () {
      if (window.__demo && window.__demo.setAppView) window.__demo.setAppView("live");
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key !== "Escape" || !isShowcase()) return;
      if (S.inspect) {
        hideShowcaseInspect();
        return;
      }
      if (window.__demo && window.__demo.setAppView) {
        window.__demo.setAppView("live");
      }
    });
    document.addEventListener("appviewchange", onAppView);
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) pause();
    });
  }

  function bindTabs() {
    $$(".showcase-tab").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setTab(btn.getAttribute("data-showcase-tab"));
      });
    });
    var sel = $("#showcaseTopo");
    if (sel) sel.addEventListener("change", function () {
      try { localStorage.setItem("sdnviz.showcase.topology", sel.value); } catch (e) {}
      selectTopology(sel.value);
    });
  }

  function bindAlgo() {
    $$(".algo-btn[data-algo]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setAlgo(btn.getAttribute("data-algo"));
      });
    });
    var playBtn = $("#showcasePlay");
    if (playBtn) playBtn.addEventListener("click", function () {
      if (S.playing) pause();
      else play();
    });
    var replayBtn = $("#showcaseReplay");
    if (replayBtn) replayBtn.addEventListener("click", replay);
    var stepBtn = $("#showcaseStepBtn");
    if (stepBtn) stepBtn.addEventListener("click", singleStep);
    $$("#showcaseFlowTabs .algo-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        jumpToFlow(Number(btn.getAttribute("data-flow")) || 0);
      });
    });
    var speed = $("#showcaseSpeed");
    if (speed) speed.addEventListener("change", function () {
      S.speed = Number(speed.value) || 1;
    });
    var load = $("#showcaseLoad");
    if (load) load.addEventListener("change", function () {
      S.load = load.value;
      if (S.algo === "custom") {
        buildSteps();
      } else {
        S.frame = pickFrame();
        refreshInfo();
        refreshInspect();
      }
    });
    var refresh = $("#showcaseRefreshLibrary");
    if (refresh) refresh.addEventListener("click", function () {
      refreshLibrary(false);
    });
    var reset = $("#showcaseResetLayout");
    if (reset) reset.addEventListener("click", resetLayout);
    var close = $("#showcaseInspClose");
    if (close) close.addEventListener("click", hideShowcaseInspect);
  }

  function bindLimitation() {
    var scenario = $("#limitScenario");
    if (scenario) scenario.addEventListener("change", function () {
      loadLimitationScenario(scenario.value);
    });
    $$("#limitStrategies [data-limit-strategy]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setLimitationStrategy(btn.getAttribute("data-limit-strategy"));
      });
    });
    var flows = $("#limitFlowTabs");
    if (flows) flows.addEventListener("click", function (ev) {
      var btn = ev.target.closest("[data-limit-step]");
      if (!btn || !flows.contains(btn)) return;
      setLimitationStep(Number(btn.getAttribute("data-limit-step")) || 0);
    });
    var play = $("#limitPlay");
    if (play) play.addEventListener("click", function () {
      if (S.limitation.playing) stopLimitationPlay();
      else playLimitation();
    });
    var replay = $("#limitReplay");
    if (replay) replay.addEventListener("click", function () {
      stopLimitationPlay();
      setLimitationIndex(0);
      playLimitation();
    });
  }

  function bindCompare() {
    var topology = $("#compareTopology");
    if (topology) topology.addEventListener("change", function () {
      var value = topology.value;
      S.compare.capturePinned = !!value;
      S.compare.captureSignature = value || null;
      loadCompareData();
    });
    $$("#compareStrategies input").forEach(function (box) {
      box.addEventListener("change", function () {
        S.compare.strategies = readCompareStrategies();
        renderCompareCharts();
      });
    });
    var refresh = $("#compareRefresh");
    if (refresh) refresh.addEventListener("click", function () {
      loadCompareData();
    });
    window.addEventListener("resize", resizeCompareCharts);
  }

  function watchTheme() {
    var html = document.documentElement;
    var obs = new MutationObserver(function () {
      if (!isShowcase()) return;
      if (S.spec && S.tab === "algorithm") renderTopology();
      if (S.tab === "compare" && S.compare.datasets.length) {
        renderCompareCharts();
      }
      if (S.tab === "limitation" && S.limitation.data) renderLimitation();
    });
    obs.observe(html, { attributes: true, attributeFilter: ["data-theme", "data-dark"] });
  }

  function init() {
    if (!$("#appShowcase")) return;
    bindNav();
    bindTabs();
    bindAlgo();
    bindCompare();
    bindLimitation();
    watchTheme();
    if (isShowcase()) loadManifest();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  window.__showcase = {
    get state() { return S; },
    reload: loadManifest,
    select: selectTopology,
    setTab: setTab,
    setAlgo: setAlgo,
    play: play,
    pause: pause,
    replay: replay,
    render: renderTopology,
    refreshLibrary: refreshLibrary,
    resetLayout: resetLayout,
    stepTo: function (index) {
      pause();
      S.stepIndex = Math.max(-1, Math.min(index, S.steps.length - 1));
      applyStepView(S.stepIndex);
      updateStepText();
      updateModel();
      updateTrace();
      updateFlowTabs();
      setState(S.stepIndex >= 0
        ? flowTag() + "跳转 · " + (S.stepIndex + 1) + "/" + S.steps.length
        : flowTag() + "待播放 · 0/" + S.steps.length);
    },
    showNode: showShowcaseNode,
    showEdge: showShowcaseEdge,
    hideInspect: hideShowcaseInspect,
    get algo() { return S.algo; },
    get steps() { return S.steps; },
    get stepIndex() { return S.stepIndex; },
    get playing() { return S.playing; },
    get frame() { return S.frame; },
    get graph() { return S.graph; },
    get endpoints() { return S.endpoints; },
    get weights() { return S.weights; },
    get inspect() { return S.inspect; },
    get library() { return S.library; },
    get savedPos() { return S.savedPos; },
    setLimitStrategy: setLimitationStrategy,
    setLimitStep: setLimitationStep,
    loadLimitScenario: function (id) { return loadLimitationScenario(id); },
    get limitation() { return S.limitation; }
  };
})();
