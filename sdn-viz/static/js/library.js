/* ================================================================== *
 * 拓扑文件库（T9C）
 *
 * 侧栏「拓扑库」页签：浏览 / 上传 / 复制 / 下载 / 删除 / 载入编辑器 /
 * 应用至 Mininet。文件库路径始终完整展示；删除由服务端二次校验。
 * ================================================================== */
(function () {
  "use strict";

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var MAX_UPLOAD = 1024 * 1024;

  var L = {
    files: [],
    dir: "",
    active: null,
    baseline: null,
    selected: null,
    loading: false,
    applying: false,
    jobId: null,
    initialized: false
  };

  function esc(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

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

  function log(cls, text) {
    var demo = window.__demo;
    if (demo && demo.addTerm) demo.addTerm("SPEC", cls || "", text);
  }

  function setStatus(text, kind) {
    var el = $("#specStatus");
    if (!el) return;
    el.textContent = text || "";
    el.classList.remove("ok", "is-error");
    if (kind === "ok") el.classList.add("ok");
    else if (kind === "error") el.classList.add("is-error");
  }

  function setButtons() {
    var info = selectedInfo();
    var valid = !!(info && info.exists && info.valid);
    var disabled = L.applying;
    ["#specApplyBtn", "#specLoadBtn", "#specDownloadBtn", "#specCopyBtn"]
      .forEach(function (sel) {
        var btn = $(sel);
        if (btn) btn.disabled = disabled || !valid;
      });
    var del = $("#specDeleteBtn");
    if (del) del.disabled = disabled || !(info && info.deletable);
    var reason = $("#specDeleteReason");
    if (reason) {
      var text = info && info.delete_block_reason ? info.delete_block_reason : "";
      reason.textContent = text;
      reason.hidden = !text;
    }
  }

  function selectedInfo() {
    if (!L.selected) return null;
    return L.files.filter(function (item) {
      return item.file === L.selected;
    })[0] || null;
  }

  function badge(label, cls) {
    var span = document.createElement("span");
    span.className = "spec-badge " + cls;
    span.textContent = label;
    return span;
  }

  function renderList() {
    var list = $("#specList");
    if (!list) return;
    list.textContent = "";
    L.files.forEach(function (info) {
      var row = document.createElement("button");
      row.type = "button";
      row.className = "spec-file" +
        (info.file === L.selected ? " is-selected" : "") +
        (info.valid ? "" : " is-invalid");
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", String(info.file === L.selected));
      row.dataset.file = info.file;
      row.title = info.abs_path;

      var head = document.createElement("span");
      head.className = "spec-file-head";
      var name = document.createElement("span");
      name.className = "spec-file-name";
      name.textContent = info.file;
      head.appendChild(name);

      var badges = document.createElement("span");
      badges.className = "spec-badges";
      if (info.active) badges.appendChild(badge("生效", "active"));
      if (info.baseline) badges.appendChild(badge("基线", "baseline"));
      if (info.valid && info.p3_capable) {
        var p3badge = badge("P3 可用", "p3");
        p3badge.title = info.p3_reason || "满足 P3 静态预检";
        badges.appendChild(p3badge);
      }
      if (!info.valid) badges.appendChild(badge("无效", "invalid"));
      head.appendChild(badges);
      row.appendChild(head);

      var meta = document.createElement("span");
      meta.className = "spec-file-meta";
      if (info.valid && info.summary) {
        meta.textContent = info.summary.n_switches + " 交换机 · " +
          info.summary.n_hosts + " 主机 · " + info.summary.n_links + " 链路";
      } else {
        meta.textContent = info.error || "无法读取";
      }
      row.appendChild(meta);

      var path = document.createElement("span");
      path.className = "spec-file-path";
      path.textContent = info.rel_path || info.abs_path;
      row.appendChild(path);

      row.addEventListener("click", function () { selectFile(info.file); });
      row.addEventListener("dblclick", function () {
        selectFile(info.file);
        loadSelected();
      });
      list.appendChild(row);
    });
    var empty = $("#specListEmpty");
    if (empty) empty.hidden = L.files.length > 0;
  }

  function renderDetail() {
    var box = $("#specDetail");
    if (!box) return;
    var info = selectedInfo();
    if (!info) {
      box.textContent = L.loading ? "正在读取文件库…" : "选择上方文件查看详情。";
      setButtons();
      return;
    }
    var rows = [
      ["文件名", info.file],
      ["绝对路径", info.abs_path || "—"],
      ["相对路径", info.rel_path || "—"],
      ["大小", info.size == null ? "—" : info.size + " B"],
      ["修改时间", info.mtime_iso || (info.mtime == null ? "—" : String(info.mtime))],
      ["SHA-256", info.sha256 ? info.sha256.slice(0, 16) + "…" : "—"],
      ["校验", info.valid ? "通过" : (info.error || "不合法")],
      ["规模", info.valid && info.summary
        ? info.summary.n_switches + " 交换机 / " + info.summary.n_hosts +
          " 主机 / " + info.summary.n_links + " 链路"
        : "—"],
      ["生效", info.active ? "是（当前 /api/spec 的来源）" : "否"],
      ["启动基线", info.baseline ? "是（start_all 启动时使用）" : "否"],
      ["P3 压测（静态预检）", info.valid
        ? (info.p3_capable ? "可用 · " + (info.p3_reason || "满足预检")
                           : "不可用 · " + (info.p3_reason || "不满足预检"))
        : "—"],
      ["可删除", info.deletable ? "是" : (info.delete_block_reason || "否")]
    ];
    box.innerHTML = "<dl>" + rows.map(function (pair) {
      var value = esc(pair[1]);
      if (pair[0] === "绝对路径") value = "<code>" + value + "</code>";
      var cls = pair[0] === "校验" && !info.valid ? ' class="spec-detail-error"' : "";
      return "<dt>" + esc(pair[0]) + "</dt><dd" + cls + ">" + value + "</dd>";
    }).join("") + "</dl>";
    setButtons();
  }

  function renderPaths() {
    var dir = $("#specDirPath");
    if (dir) {
      dir.textContent = L.dir || "—";
      dir.title = L.dir || "";
    }
    var active = $("#specActivePath");
    if (active) {
      active.textContent = L.active
        ? (L.active.abs_path || L.active.file || "—") +
          (L.active.valid ? "" : "（不可用）")
        : "—";
      active.title = active.textContent;
    }
    var baseline = $("#specBaselinePath");
    if (baseline) {
      baseline.textContent = L.baseline ? (L.baseline.abs_path || "—") : "—";
      baseline.title = baseline.textContent;
    }
    var count = $("#specCount");
    if (count) count.textContent = L.files.length ? String(L.files.length) : "—";
  }

  function selectFile(file) {
    L.selected = file || null;
    renderList();
    renderDetail();
  }

  function refresh() {
    if (L.loading) return Promise.resolve(L);
    L.loading = true;
    setStatus("正在读取文件库…");
    return api("/api/specs").then(function (data) {
      L.loading = false;
      L.dir = data.dir || "";
      L.active = data.active || null;
      L.baseline = data.baseline || null;
      L.files = Array.isArray(data.files) ? data.files : [];
      var keep = L.selected && L.files.some(function (item) {
        return item.file === L.selected;
      });
      if (!keep) {
        var activeFile = L.active && L.active.in_library ? L.active.file : null;
        L.selected = (activeFile && L.files.some(function (item) {
          return item.file === activeFile;
        })) ? activeFile : (L.files[0] ? L.files[0].file : null);
      }
      renderPaths();
      renderList();
      renderDetail();
      setStatus("文件库：" + L.files.length + " 个文件", "ok");
      return L;
    }).catch(function (err) {
      L.loading = false;
      setStatus("读取文件库失败：" + err.message, "error");
      throw err;
    });
  }

  function loadSelected() {
    var info = selectedInfo();
    if (!info) return Promise.resolve(null);
    if (!info.valid) {
      setStatus("该文件不合法，无法载入。", "error");
      return Promise.resolve(null);
    }
    var editor = window.__editor;
    if (editor && editor.active) {
      if (!window.confirm("载入文件库文件会替换编辑器当前草稿，是否继续？")) {
        return Promise.resolve(null);
      }
    }
    setStatus("正在载入 " + info.file + "…");
    return api("/api/specs/load", { method: "POST", body: { file: info.file } })
      .then(function (data) {
        if (!editor || !editor.openWithSpec) throw new Error("编辑器尚未就绪");
        return editor.openWithSpec(data.spec, {
          file: data.file,
          absPath: data.info ? data.info.abs_path : info.abs_path,
          hint: "已从文件库载入 " + info.file + "，尚未应用"
        }).then(function () {
          setStatus("已载入编辑器（未应用）：" + info.file, "ok");
          log("", "载入编辑器：" + info.abs_path + "（未应用）");
          return data;
        });
      }).catch(function (err) {
        setStatus("载入失败：" + err.message, "error");
        throw err;
      });
  }

  function dispatchChanged() {
    try {
      window.dispatchEvent(new CustomEvent("sdnviz:specs-changed"));
    } catch (err) { /* ignore */ }
  }

  function applySelected() {
    var info = selectedInfo();
    if (!info || !info.valid || L.applying) return;
    var editor = window.__editor;
    if (editor && editor.active) {
      if (!window.confirm("从文件库应用会退出编辑器（浏览器本地草稿仍保留），是否继续？")) {
        return;
      }
      editor.close();
    }
    var dialog = $("#specApplyDialog");
    var summary = $("#specApplySummary");
    if (summary) {
      summary.textContent = "将应用 " + info.file + "（" + info.abs_path + "）：" +
        info.summary.n_switches + " 台交换机 / " + info.summary.n_hosts +
        " 台主机 / " + info.summary.n_links + " 条链路。";
    }
    var check = $("#specApplyConfirm");
    var go = $("#specApplyGo");
    if (check) check.checked = false;
    if (go) go.disabled = true;
    var progress = $("#specApplyProgress");
    if (progress) { progress.textContent = ""; progress.hidden = true; }
    L.applyFile = info.file;
    if (dialog && dialog.showModal) dialog.showModal();
  }

  function applyProgress(text) {
    var el = $("#specApplyProgress");
    if (!el) return;
    el.hidden = false;
    el.textContent = text;
  }

  function jobDone(job) {
    if (!job || job.ok === false) return false;
    var state = String(job.status || job.state || "").toLowerCase();
    return /^(done|success|succeeded|completed|applied|finished)$/.test(state);
  }

  function jobFailed(job) {
    var state = String(job.status || job.state || "").toLowerCase();
    return !!(job && (job.ok === false ||
      /^(failed|error|rolled_back|rollback_failed|cancelled)$/.test(state)));
  }

  function jobText(job) {
    if (!job) return "等待任务…";
    var lines = [];
    if (job.stage) lines.push("阶段：" + job.stage);
    if (job.status || job.state) lines.push("状态：" + (job.status || job.state));
    if (job.error) lines.push("错误：" + job.error);
    if (Array.isArray(job.logs)) lines = lines.concat(job.logs);
    if (job.elapsed_ms != null) lines.push("用时：" + job.elapsed_ms + " ms");
    return lines.join("\n");
  }

  function finishApply(job) {
    L.applying = false;
    setButtons();
    var dialog = $("#specApplyDialog");
    if (dialog && dialog.open) dialog.close();
    var active = job && job.active_spec;
    if (job && job.saved_to) {
      log("ok", "应用成功；结果与来源不同，已另存：" + job.saved_to);
    } else if (active) {
      log("ok", "应用成功；原文件未改动，当前生效：" + (active.abs_path || active.file));
    } else {
      log("ok", "应用成功");
    }
    var p3Known = job && typeof job.p3_ready === "boolean";
    var p3Bad = p3Known && !job.p3_ready;
    var p3Reason = (job && job.p3_reason) || "未通过 P3 压测校验";
    if (p3Known && job.p3_ready) {
      log("ok", "P3 压测校验通过，可启动压测");
    } else if (p3Bad) {
      log("ret", "拓扑已应用，但 P3 压测不可用：" + p3Reason);
    }
    if (p3Bad) {
      setStatus("应用成功；P3 压测不可用：" + p3Reason, "error");
    } else {
      setStatus("应用成功，当前生效：" +
        (active && (active.abs_path || active.file) || "—"), "ok");
    }
    refresh().then(function () {
      if (active && active.in_library) selectFile(active.file);
      var demo = window.__demo;
      if (demo && demo.refreshLive) demo.refreshLive();
      dispatchChanged();
    }).catch(function () {});
  }

  function pollJob(jobId, attempt) {
    var n = attempt || 0;
    if (n > 240) {
      L.applying = false;
      setButtons();
      applyProgress("等待超时：任务仍在运行，请稍后刷新文件库。");
      return;
    }
    api("/api/topology/apply/" + encodeURIComponent(jobId)).then(function (job) {
      applyProgress(jobText(job));
      if (jobFailed(job)) {
        L.applying = false;
        setButtons();
        applyProgress(jobText(job) +
          "\n应用失败；当前生效文件未改变。若代理以 CLI 模式启动，在线重建会被拒绝（409）。");
        setStatus("应用失败：" + (job.error || "见进度"), "error");
        log("ret", "应用失败：" + (job.error || jobText(job)));
        return;
      }
      if (jobDone(job)) {
        finishApply(job);
        return;
      }
      setTimeout(function () { pollJob(jobId, n + 1); }, 500);
    }).catch(function (err) {
      L.applying = false;
      setButtons();
      applyProgress("读取任务状态失败：" + err.message);
      setStatus("读取任务状态失败：" + err.message, "error");
    });
  }

  function startApply() {
    if (L.applying || !L.applyFile) return;
    L.applying = true;
    setButtons();
    applyProgress("正在提交重建任务…");
    api("/api/topology/apply", { method: "POST", body: { source_file: L.applyFile } })
      .then(function (data) {
        if (data && data.job_id) {
          L.jobId = data.job_id;
          applyProgress("任务 " + data.job_id + " 已排队");
          log("", "应用文件库文件：" + L.applyFile + "（job " + data.job_id + "）");
          pollJob(data.job_id, 0);
          return;
        }
        if (data && data.ok === false) throw new Error(data.message || "应用失败");
        finishApply(data || {});
      }).catch(function (err) {
        L.applying = false;
        setButtons();
        applyProgress("应用失败：" + err.message);
        setStatus("应用失败：" + err.message, "error");
        log("ret", "应用失败：" + err.message);
      });
  }

  function uploadFile(file) {
    if (!file) return;
    if (file.size > MAX_UPLOAD) {
      setStatus("文件超过 1 MiB，已拒绝。", "error");
      return;
    }
    var reader = new FileReader();
    reader.onload = function () {
      var raw = null;
      try { raw = JSON.parse(String(reader.result || "")); }
      catch (err) {
        setStatus("JSON 解析失败：" + err.message, "error");
        return;
      }
      var name = file.name.replace(/\.json$/i, "");
      setStatus("正在保存 " + file.name + " 到文件库…");
      api("/api/specs/save", { method: "POST", body: { spec: raw, name: name } })
        .then(function (saved) {
          L.selected = saved.file;
          return refresh();
        }).then(function () {
          setStatus("已新增 " + L.selected + "（未应用）", "ok");
          log("ok", "上传新增：" + (selectedInfo() ? selectedInfo().abs_path : L.selected));
          dispatchChanged();
        }).catch(function (err) {
          setStatus("上传失败：" + err.message, "error");
        });
    };
    reader.onerror = function () { setStatus("读取本地文件失败", "error"); };
    reader.readAsText(file);
  }

  function copySelected() {
    var info = selectedInfo();
    if (!info || L.applying) return;
    setStatus("正在复制 " + info.file + "…");
    api("/api/specs/copy", { method: "POST", body: { file: info.file } })
      .then(function (saved) {
        L.selected = saved.file;
        return refresh();
      }).then(function () {
        setStatus("已复制为 " + L.selected + "（未应用）", "ok");
        log("ok", "复制文件：" + L.selected);
        dispatchChanged();
      }).catch(function (err) {
        setStatus("复制失败：" + err.message, "error");
      });
  }

  function downloadSelected() {
    var info = selectedInfo();
    if (!info) return;
    var a = document.createElement("a");
    a.href = "/api/specs/download/" + encodeURIComponent(info.file);
    a.download = info.file;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setStatus("已请求下载 " + info.file, "ok");
  }

  function openDeleteDialog() {
    var info = selectedInfo();
    if (!info || !info.deletable) return;
    var name = $("#specDeleteName");
    if (name) name.textContent = "将删除：" + info.abs_path;
    var check = $("#specDeleteConfirm");
    var go = $("#specDeleteGo");
    if (check) check.checked = false;
    if (go) go.disabled = true;
    var dialog = $("#specDeleteDialog");
    if (dialog && dialog.showModal) dialog.showModal();
  }

  function deleteConfirmed() {
    var info = selectedInfo();
    if (!info || L.applying) return;
    var go = $("#specDeleteGo");
    var dialog = $("#specDeleteDialog");
    if (go) go.disabled = true;
    api("/api/specs/" + encodeURIComponent(info.file), { method: "DELETE" })
      .then(function () {
        log("ok", "已删除：" + info.abs_path);
        if (dialog && dialog.open) dialog.close();
        L.selected = null;
        return refresh();
      }).then(function () {
        setStatus("已删除 " + info.file, "ok");
        dispatchChanged();
      }).catch(function (err) {
        if (go) go.disabled = false;
        setStatus("删除失败：" + err.message, "error");
        if (dialog && dialog.open) dialog.close();
      });
  }

  function copyDirPath() {
    var text = L.dir || "";
    if (!text) return;
    var done = function (ok) {
      setStatus(ok ? "已复制文件库路径：" + text : "复制失败，请手动选中路径复制",
        ok ? "ok" : "error");
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); },
        function () { done(false); });
      return;
    }
    var area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try { done(document.execCommand("copy")); } catch (err) { done(false); }
    area.remove();
  }

  function bind() {
    if (L.initialized) return;
    L.initialized = true;
    var on = function (sel, event, fn) {
      var el = $(sel);
      if (el) el.addEventListener(event, fn);
    };
    on("#specRefresh", "click", function () { refresh().catch(function () {}); });
    on("#specCopyDir", "click", copyDirPath);
    on("#specUploadBtn", "click", function () { $("#specUploadInput").click(); });
    on("#specUploadInput", "change", function (e) {
      var file = e.target.files && e.target.files[0];
      if (file) uploadFile(file);
      e.target.value = "";
    });
    on("#specLoadBtn", "click", function () { loadSelected().catch(function () {}); });
    on("#specApplyBtn", "click", applySelected);
    on("#specCopyBtn", "click", copySelected);
    on("#specDownloadBtn", "click", downloadSelected);
    on("#specDeleteBtn", "click", openDeleteDialog);
    on("#specApplyConfirm", "change", function (e) {
      var go = $("#specApplyGo");
      if (go && !L.applying) go.disabled = !e.target.checked;
    });
    on("#specApplyGo", "click", startApply);
    on("#specDeleteConfirm", "change", function (e) {
      var go = $("#specDeleteGo");
      if (go) go.disabled = !e.target.checked;
    });
    on("#specDeleteGo", "click", deleteConfirmed);

    var tab = $("#tabSpecs");
    if (tab) {
      tab.addEventListener("click", function () {
        refresh().catch(function () {});
      });
    }
    window.addEventListener("sdnviz:specs-changed", function () {
      refresh().catch(function () {});
    });
    var pane = $("#paneSpecs");
    if (pane && !pane.hidden) refresh().catch(function () {});
  }

  bind();

  window.__specLibrary = {
    refresh: refresh,
    selectFile: selectFile,
    loadSelected: loadSelected,
    applySelected: applySelected,
    copySelected: copySelected,
    downloadSelected: downloadSelected,
    deleteFile: function (file) { selectFile(file); return deleteConfirmed(); },
    saveSpec: function (spec, name) {
      return api("/api/specs/save", { method: "POST", body: { spec: spec, name: name } });
    },
    get state() { return L; }
  };
})();
