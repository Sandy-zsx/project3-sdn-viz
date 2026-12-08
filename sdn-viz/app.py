#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sdn-viz Flask 入口。

浏览器只访问本服务；本服务再按路径转发到：
  - Ryu REST (:8080)   /stats/* /topology /links /hosts /check /paths/*
  - Mininet agent (:9000)  /api/* 中未被本服务显式处理的请求
"""
import argparse
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, Response, jsonify, request

import config
from backend import agent_client, ai_service, p3_client, path_service, ryu_client
from backend.capture_service import (CaptureError, get_capture_service)
from backend.demo_recorder import RecorderError, get_recorder
from backend.flow_service import FlowError, get_tracker
from backend.topology_service import (
    TopologyError, get_service, specs_equivalent as _specs_equivalent,
)
from topology_spec import SpecError, normalize_spec

# 重建任务元数据：job_id -> {kind, source_file, source_spec, seq, settled, result}
_apply_jobs = {}
_apply_jobs_lock = threading.RLock()
_apply_seq = 0
_latest_apply_seq = 0
_persisting_apply_jobs = set()
# 已结算（切过 active / 写过文件）的任务，避免 GET 与后台 watcher 重复处理
_persisted_apply_jobs = set()

app = Flask(__name__, static_folder=str(config.STATIC_DIR), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024


# ------------------------------------------------------------------ 通用工具
def _json_error(status, error, message):
    return jsonify({"ok": False, "error": error, "message": message}), status


def _upstream_error(exc, base):
    if isinstance(exc, requests.Timeout):
        return _json_error(504, "upstream_timeout", "上游超时：%s" % base)
    return _json_error(502, "upstream_unreachable", "上游不可达：%s" % base)


def _proxy(base, timeout, path):
    """把当前请求原样转发到 base + path，并透传状态码与响应体。"""
    url = base + path
    if request.query_string:
        url += "?" + request.query_string.decode("utf-8", "replace")
    headers = {}
    if request.headers.get("Content-Type"):
        headers["Content-Type"] = request.headers["Content-Type"]
    if request.headers.get("Accept"):
        headers["Accept"] = request.headers["Accept"]
    try:
        resp = requests.request(
            method=request.method,
            url=url,
            headers=headers,
            data=request.get_data() or None,
            timeout=timeout,
            allow_redirects=False,
        )
    except (requests.Timeout, requests.ConnectionError, OSError) as exc:
        return _upstream_error(exc, base)
    return Response(
        resp.content,
        status=resp.status_code,
        content_type=resp.headers.get("Content-Type", "application/octet-stream"),
    )


@app.after_request
def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(413)
def _too_large(err):
    return _json_error(413, "request_too_large", "请求体超过 2 MiB")


# ------------------------------------------------------------------ 页面
# 静态资源加 ?v=<mtime>：改完前端普通刷新即可生效，不用 Ctrl+Shift+R。
_ASSET_REF_RE = re.compile(r'((?:href|src)=")(/static/[^"?#]+)(")')


def _asset_version(url_path):
    full = config.STATIC_DIR / url_path[len("/static/"):]
    try:
        return str(int(full.stat().st_mtime))
    except OSError:
        return "0"


@app.get("/")
def index():
    html = (config.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = _ASSET_REF_RE.sub(
        lambda m: "%s%s?v=%s%s"
        % (m.group(1), m.group(2), _asset_version(m.group(2)), m.group(3)),
        html,
    )
    return Response(html, mimetype="text/html")


# ------------------------------------------------------------------ 健康检查
def _probe(url, timeout):
    try:
        resp = requests.get(url, timeout=timeout)
        data = None
        try:
            data = resp.json()
        except ValueError:
            pass
        return {
            "online": resp.ok,
            "status": resp.status_code,
            "data": data,
        }
    except (requests.Timeout, requests.ConnectionError, OSError) as exc:
        return {"online": False, "error": type(exc).__name__}


@app.get("/api/health")
def api_health():
    with ThreadPoolExecutor(max_workers=5) as pool:
        ryu_f = pool.submit(_probe, config.RYU_BASE + "/stats/switches", 1.5)
        agent_f = pool.submit(_probe, config.AGENT_BASE + "/health", 1.5)
        p3_f = pool.submit(_probe, config.P3_REST + "/api/health", 1.5)
        algo_f = pool.submit(_probe, config.P3_REST + "/api/algo/status", 1.5)
        engine_f = pool.submit(_probe, config.P3_ENGINE + "/health", 1.0)
        ryu, agent, p3, algo, engine = (
            ryu_f.result(), agent_f.result(), p3_f.result(),
            algo_f.result(), engine_f.result())
    agent_data = agent.get("data") or {}
    p3_data = p3.get("data") or {}
    algo_data = algo.get("data") or {}
    engine_data = engine.get("data") or {}
    p3_traffic = agent_data.get("p3_traffic") or {}
    topology = p3_data.get("topology") or {}
    p3_ok = bool(p3["online"] and p3_data.get("controller") == "project3")
    engine_ok = bool(engine["online"] or p3_traffic.get("running"))
    return jsonify({
        "ok": bool(ryu["online"] and agent["online"]),
        "ryu": {"online": ryu["online"], "status": ryu.get("status")},
        "agent": {
            "online": agent["online"],
            "version": agent_data.get("version"),
            "status": agent.get("status"),
            "rebuilding": bool(agent_data.get("rebuilding")),
            "spec": agent_data.get("spec"),
            "p3_traffic": p3_traffic,
        },
        "p3": {
            "online": p3_ok,
            "status": p3.get("status"),
            "topology_ready": bool(topology.get("ready")),
            "switches": topology.get("switches"),
            "hosts": topology.get("hosts"),
            "strategy": algo_data.get("strategy", p3_data.get("strategy")),
            "default_flows_installed": algo_data.get("default_flows_installed"),
            "active_flows": algo_data.get("active_flows"),
        },
        "engine": {
            "online": engine_ok,
            "running": bool(engine_data.get("running", p3_traffic.get("running"))),
            "active_flows": int(engine_data.get(
                "active_flows", p3_traffic.get("active_flows") or 0)),
            "ready": bool(p3_traffic.get("ready")),
        },
        "p3_ready": bool(p3_traffic.get("p3_ready")),
        # 兼容旧前端：Ryu 在线即认为拓扑可用
        "topology_ready": bool(ryu["online"]),
        "p3_topology_ready": bool(topology.get("ready")),
    })


# ------------------------------------------------------------------ 自有 API
def _service_error(exc):
    status = getattr(exc, "status", 500)
    code = getattr(exc, "code", "internal_error")
    message = getattr(exc, "message", str(exc))
    return _json_error(status, code, message)


@app.get("/api/topology")
def api_topology():
    try:
        return jsonify(get_service().snapshot())
    except TopologyError as exc:
        return _service_error(exc)


@app.get("/api/spec")
def api_spec():
    try:
        service = get_service()
        spec = service.get_spec()
        active = service.active_info()
        return jsonify({
            "ok": True,
            "spec": spec,
            "file": active.get("file") if active.get("in_library") else None,
            "rel_path": active.get("rel_path"),
            "abs_path": active.get("abs_path"),
            "spec_dir": service.spec_dir,
            "source": active.get("source") or (
                "baseline" if active.get("baseline")
                else "library" if active.get("in_library") else "external"),
        })
    except TopologyError as exc:
        return _service_error(exc)


# ------------------------------------------------------------------ 拓扑文件库
@app.get("/api/specs")
def api_specs():
    try:
        return jsonify(get_service().list_specs())
    except TopologyError as exc:
        return _service_error(exc)


@app.get("/api/specs/<file>")
def api_specs_info(file):
    try:
        return jsonify(get_service().spec_info(file))
    except TopologyError as exc:
        return _service_error(exc)


@app.post("/api/specs/load")
def api_specs_load():
    payload = request.get_json(silent=True)
    file = payload.get("file") if isinstance(payload, dict) else None
    if not isinstance(file, str) or not file.strip():
        return _json_error(400, "missing_file", "请求体需要 {\"file\": \"xxx.json\"}")
    try:
        return jsonify(get_service().read_spec_file(file))
    except TopologyError as exc:
        return _service_error(exc)


@app.post("/api/specs/save")
def api_specs_save():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("spec"), dict):
        return _json_error(400, "missing_spec", "请求体需要 {\"spec\": {...}, \"name\": \"可选\"}")
    name = payload.get("name")
    if name is not None and not isinstance(name, str):
        return _json_error(400, "bad_name", "name 必须是字符串")
    try:
        service = get_service()
        saved = service.save_spec_copy(payload["spec"], name=name)
        saved["spec"] = normalize_spec(payload["spec"])
        return jsonify(saved), 201
    except TopologyError as exc:
        return _service_error(exc)
    except SpecError as exc:
        return _json_error(422, "spec_invalid", str(exc))


@app.post("/api/specs/copy")
def api_specs_copy():
    payload = request.get_json(silent=True)
    file = payload.get("file") if isinstance(payload, dict) else None
    name = payload.get("name") if isinstance(payload, dict) else None
    if not isinstance(file, str) or not file.strip():
        return _json_error(400, "missing_file", "请求体需要 {\"file\": \"xxx.json\"}")
    if name is not None and not isinstance(name, str):
        return _json_error(400, "bad_name", "name 必须是字符串")
    try:
        saved = get_service().copy_spec_file(file, name=name)
        try:
            saved["spec"] = get_service().read_spec_file(saved["file"])["spec"]
        except TopologyError:
            pass
        return jsonify(saved), 201
    except TopologyError as exc:
        return _service_error(exc)


@app.get("/api/specs/download/<file>")
def api_specs_download(file):
    try:
        service = get_service()
        path = service._resolve_library_file(file)
        data = service._read_bytes_no_follow(path)
    except TopologyError as exc:
        return _service_error(exc)
    return Response(
        data,
        mimetype="application/json",
        headers={"Content-Disposition": 'attachment; filename="%s"' % file},
    )


@app.delete("/api/specs/<file>")
def api_specs_delete(file):
    try:
        return jsonify(get_service().delete_spec_file(file))
    except TopologyError as exc:
        return _service_error(exc)


@app.post("/api/spec/validate")
def api_spec_validate():
    """只校验 + 规范化，不写盘、不接触 Mininet。"""
    payload = request.get_json(silent=True)
    raw = payload.get("spec") if isinstance(payload, dict) and "spec" in payload else payload
    if not isinstance(raw, dict):
        return _json_error(400, "missing_spec", "请求体需要是 spec 对象，或 {\"spec\": {...}}")
    try:
        spec = normalize_spec(raw)
    except SpecError as exc:
        return _json_error(422, "spec_invalid", str(exc))
    return jsonify({
        "ok": True,
        "spec": spec,
        "summary": {
            "n_switches": len(spec["switches"]),
            "n_hosts": len(spec["hosts"]),
            "n_links": len(spec["links"]),
        },
    })


def _agent_request(method, path, payload=None):
    """向控制代理发请求，返回 (status_code, data)；连不上时返回 (None, error_response)。"""
    try:
        resp = requests.request(
            method,
            config.AGENT_BASE + path,
            json=payload,
            timeout=config.AGENT_TIMEOUT,
        )
    except (requests.Timeout, requests.ConnectionError, OSError) as exc:
        return None, _upstream_error(exc, config.AGENT_BASE)
    try:
        data = resp.json()
    except ValueError:
        return resp.status_code, _json_error(
            502, "bad_agent_response", "控制代理返回的不是 JSON"
        )
    return resp.status_code, data


def _reset_apply_registry():
    """测试辅助：清空任务注册表与结算状态。"""
    global _apply_seq, _latest_apply_seq
    with _apply_jobs_lock:
        _apply_jobs.clear()
        _persisting_apply_jobs.clear()
        _persisted_apply_jobs.clear()
        _apply_seq = 0
        _latest_apply_seq = 0


def _register_job(job_id, kind, source_file=None, source_spec=None):
    """登记一次重建提交；返回本次提交的 seq 等元数据。"""
    global _apply_seq, _latest_apply_seq
    with _apply_jobs_lock:
        _apply_seq += 1
        _latest_apply_seq = _apply_seq
        meta = {
            "kind": kind,
            "source_file": source_file,
            "source_spec": source_spec,
            "seq": _apply_seq,
            "settled": False,
            "result": None,
        }
        _apply_jobs[job_id] = meta
        return dict(meta)


def _job_settle_fields(meta, **fields):
    """结算结果写入注册表并回填到当前响应。"""
    with _apply_jobs_lock:
        meta["settled"] = True
        meta["result"] = dict(fields)
    return fields


def _merge_settled(job_id, data):
    """已结算任务的后续 GET 用缓存结果补齐字段，避免前端拿不到 saved_to。"""
    with _apply_jobs_lock:
        meta = _apply_jobs.get(job_id)
        result = meta.get("result") if meta else None
    if isinstance(result, dict):
        data.update(result)
    return data


def _persist_job_spec(job_id, data, service):
    """重建成功后按 T9C 语义切换 active 文件（绝不覆盖已有文件）。

    - reset：active 指回启动基线，不写库文件；基线丢失时另存 custom。
    - apply 且结果与来源文件语义相同：active 指向来源文件，不写盘。
    - 其余：新建 custom_*.json 并把 active 指向它。
    - failed / rolled_back / 被新提交取代：不改 active、不写文件。
    """
    if not isinstance(data, dict):
        return
    if data.get("status") != "done" or not isinstance(data.get("spec"), dict):
        if data.get("status") in ("failed", "rolled_back"):
            data["active_switched"] = False
        return
    if service is None:
        return

    with _apply_jobs_lock:
        if job_id in _persisted_apply_jobs:
            _merge_settled(job_id, data)
            return
        if job_id in _persisting_apply_jobs:
            return
        _persisting_apply_jobs.add(job_id)
        meta = _apply_jobs.get(job_id)
        if meta is None:
            meta = {
                "kind": "apply", "source_file": None, "source_spec": None,
                "seq": _latest_apply_seq, "settled": False, "result": None,
            }
        latest_seq = _latest_apply_seq
        meta_snapshot = dict(meta)

    fields = {
        "kind": meta_snapshot.get("kind") or "apply",
        "source_file": meta_snapshot.get("source_file"),
        "saved_to": None,
        "saved_file": None,
        "spec_saved": False,
        "spec_save_error": None,
        "active_switched": False,
        "superseded": False,
        "baseline_missing": False,
    }
    try:
        if meta_snapshot.get("seq") != latest_seq:
            fields["superseded"] = True
            fields["active_skip_reason"] = "superseded"
            _job_settle_fields(meta_snapshot, **fields)
            data.update(fields)
            return

        result_spec = normalize_spec(data["spec"])

        if fields["kind"] == "reset":
            try:
                fields["active_spec"] = service.activate_baseline()
                fields["active_switched"] = True
            except TopologyError:
                saved = service.save_spec_copy(
                    result_spec, name=result_spec.get("name"),
                    source_file=None)
                fields["active_spec"] = service.activate_spec(saved["file"])
                fields["saved_to"] = saved["abs_path"]
                fields["saved_file"] = saved["file"]
                fields["spec_saved"] = True
                fields["active_switched"] = True
                fields["baseline_missing"] = True
        else:
            source_file = meta_snapshot.get("source_file")
            source_spec = meta_snapshot.get("source_spec")
            reuse = False
            if source_file and source_spec is not None:
                try:
                    fresh = service.read_spec_file(source_file)["spec"]
                    if _specs_equivalent(fresh, result_spec):
                        fields["active_spec"] = service.activate_spec(source_file)
                        fields["active_switched"] = True
                        reuse = True
                except TopologyError:
                    reuse = False
            if not reuse:
                saved = service.save_spec_copy(
                    result_spec, name=result_spec.get("name"),
                    source_file=source_file)
                fields["saved_to"] = saved["abs_path"]
                fields["saved_file"] = saved["file"]
                fields["spec_saved"] = True
                fields["active_spec"] = service.activate_spec(saved["file"])
                fields["active_switched"] = True
            fields["source_reused"] = reuse
    except (SpecError, TopologyError, OSError) as exc:
        fields["spec_saved"] = False
        fields["spec_save_error"] = getattr(exc, "message", None) or str(exc)
        fields["active_switched"] = False
        try:
            fields["active_spec"] = service.active_info()
        except (TopologyError, OSError):
            fields["active_spec"] = None
    finally:
        with _apply_jobs_lock:
            _persisting_apply_jobs.discard(job_id)
            _persisted_apply_jobs.add(job_id)
            _apply_jobs[job_id] = meta_snapshot
    _job_settle_fields(meta_snapshot, **fields)
    data.update(fields)


def _watch_job(job_id, service):
    """后台等重建结束并结算 spec；浏览器关了也不影响最终一致性。"""
    if service is None:
        return
    deadline = time.time() + 180
    while time.time() < deadline:
        status, data = _agent_request(
            "GET", "/topology/apply/" + requests.utils.quote(job_id, safe="")
        )
        if status is not None and isinstance(data, dict):
            _persist_job_spec(job_id, data, service)
            if data.get("status") in ("done", "failed"):
                return
        time.sleep(1.0)


def _start_job(data):
    """记录 job_id 并起后台观察线程。"""
    if not (isinstance(data, dict) and data.get("job_id")):
        return
    try:
        service = get_service()
    except TopologyError:
        service = None
    threading.Thread(
        target=_watch_job, args=(data["job_id"], service), daemon=True
    ).start()


@app.post("/api/topology/apply")
def api_topology_apply():
    """把编辑器草稿或文件库文件交给 agent 重建 Mininet（202 + job_id）。

    请求体：{"spec": {...}, "source_file": "可选.json"}
    - 只有 source_file：从文件库读取后再提交（直接应用文件库文件）。
    - 两者都有：以 spec 为准，source_file 只用于判断成功后是否复用原文件。
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error(400, "missing_spec", "请求体需要 {\"spec\": {...}}")
    raw = payload.get("spec")
    source_file = payload.get("source_file")
    source_spec = None
    source_ignored = None
    if not isinstance(raw, dict):
        if not isinstance(source_file, str) or not source_file.strip():
            return _json_error(400, "missing_spec",
                               "请求体需要 {\"spec\": {...}} 或 {\"source_file\": \"xxx.json\"}")
        try:
            loaded = get_service().read_spec_file(source_file)
        except TopologyError as exc:
            return _service_error(exc)
        raw = loaded["spec"]
        source_file = loaded["file"]
        source_spec = loaded["spec"]
    else:
        if isinstance(source_file, str) and source_file.strip():
            try:
                loaded = get_service().read_spec_file(source_file)
                source_file = loaded["file"]
                source_spec = loaded["spec"]
            except TopologyError as exc:
                source_ignored = exc.message
                source_file = None
        else:
            source_file = None
    try:
        spec = normalize_spec(raw)
    except SpecError as exc:
        return _json_error(422, "spec_invalid", str(exc))
    try:
        get_capture_service().stop("topology_apply")
    except Exception:
        pass
    status, data = _agent_request("POST", "/topology/apply", {"spec": spec})
    if status is None:
        return data
    if isinstance(data, dict):
        if source_file:
            data["source_file"] = source_file
        if source_ignored:
            data["source_ignored"] = source_ignored
        job_id = data.get("job_id")
        if job_id and 200 <= status < 300:
            _register_job(job_id, "apply", source_file, source_spec)
    _start_job(data)
    return jsonify(data), status


@app.post("/api/topology/reset")
def api_topology_reset():
    """让 agent 重新应用启动时的基线拓扑。"""
    try:
        get_capture_service().stop("topology_reset")
    except Exception:
        pass
    status, data = _agent_request("POST", "/topology/reset", {})
    if status is None:
        return data
    if isinstance(data, dict) and data.get("job_id") and 200 <= status < 300:
        _register_job(data["job_id"], "reset")
    _start_job(data)
    return jsonify(data), status


@app.get("/api/topology/apply/<job_id>")
def api_topology_apply_status(job_id):
    """透传重建任务状态；任务成功时按 T9C 语义切换当前生效文件。"""
    status, data = _agent_request(
        "GET", "/topology/apply/" + requests.utils.quote(job_id, safe="")
    )
    if status is None:
        return data
    try:
        service = get_service()
    except TopologyError:
        service = None
    _persist_job_spec(job_id, data, service)
    return jsonify(data), status


@app.get("/api/path")
def api_path():
    src = request.args.get("src", "").strip()
    dst = request.args.get("dst", "").strip()
    mode = (request.args.get("mode") or "bfs").strip().lower()
    if not src or not dst:
        return _json_error(400, "missing_params", "需要 src 与 dst 参数")
    max_states = request.args.get("max_states", type=int)
    budget_ms = request.args.get("budget_ms", type=float)
    time_limit_s = budget_ms / 1000.0 if budget_ms is not None else None
    try:
        return jsonify(path_service.compute_path(
            get_service().get_spec(), src, dst, mode=mode,
            max_states=max_states, time_limit_s=time_limit_s))
    except path_service.PathError as exc:
        return _service_error(exc)
    except TopologyError as exc:
        return _service_error(exc)


@app.post("/api/path/apply")
def api_path_apply():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error(400, "missing_body", "请求体需要 JSON 对象")
    src = str(payload.get("src") or "").strip()
    dst = str(payload.get("dst") or "").strip()
    if not src or not dst:
        return _json_error(400, "missing_params", "需要 src 与 dst")
    mode = str(payload.get("mode") or "bfs").strip().lower()
    bidirectional = bool(payload.get("bidirectional", False))
    max_states = payload.get("max_states")
    budget_ms = payload.get("budget_ms")
    try:
        max_states = int(max_states) if max_states is not None else None
        time_limit_s = float(budget_ms) / 1000.0 if budget_ms is not None else None
        service = get_service()
        result = path_service.apply_path(
            service.get_spec(), service.snapshot(), src, dst,
            mode=mode, bidirectional=bidirectional,
            max_states=max_states, time_limit_s=time_limit_s)
        return jsonify(result)
    except path_service.PathError as exc:
        return _service_error(exc)
    except TopologyError as exc:
        return _service_error(exc)
    except ryu_client.RyuError as exc:
        return _service_error(exc)


@app.post("/api/path/clear")
def api_path_clear():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error(400, "missing_body", "请求体需要 JSON 对象")
    scope = str(payload.get("scope") or "pair").strip().lower()
    src = str(payload.get("src") or "").strip() or None
    dst = str(payload.get("dst") or "").strip() or None
    bidirectional = bool(payload.get("bidirectional", True))
    switches = payload.get("switches")
    try:
        service = get_service()
        result = path_service.clear_paths(
            service.get_spec(), service.snapshot(),
            src=src, dst=dst, bidirectional=bidirectional,
            scope=scope, switches=switches)
        return jsonify(result)
    except path_service.PathError as exc:
        return _service_error(exc)
    except TopologyError as exc:
        return _service_error(exc)
    except ryu_client.RyuError as exc:
        return _service_error(exc)


@app.get("/api/flows")
def api_flows():
    try:
        spec = get_service().get_spec()
        return jsonify(get_tracker().poll(
            spec,
            forced_src=request.args.get("src") or None,
            forced_dst=request.args.get("dst") or None))
    except TopologyError as exc:
        return _service_error(exc)
    except FlowError as exc:
        return _service_error(exc)
    except ryu_client.RyuError as exc:
        return _json_error(exc.status, exc.code, exc.message)


@app.get("/api/flows/<int:dpid>")
def api_flows_one(dpid):
    try:
        return jsonify(ryu_client.get_flow(dpid))
    except ryu_client.RyuError as exc:
        return _json_error(exc.status, exc.code, exc.message)


# ------------------------------------------------------------------ AI
@app.get("/api/ai/status")
def api_ai_status():
    return jsonify(ai_service.status())


@app.post("/api/ai/topology")
def api_ai_topology():
    payload = request.get_json(silent=True)
    prompt = payload.get("prompt") if isinstance(payload, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        return _json_error(400, "missing_prompt", "请求体需要 {\"prompt\": \"...\"}")
    name = payload.get("name") if isinstance(payload, dict) else None
    if name is not None and not isinstance(name, str):
        return _json_error(400, "bad_name", "name 必须是字符串")
    try:
        return jsonify(ai_service.generate(prompt, name))
    except ai_service.AiError as exc:
        return _json_error(exc.status, exc.code, exc.message)


# ------------------------------------------------------------------ P3 显式路由
# 这些路由必须先于 /api/<path> 兜底注册，否则会被发到 agent :9000。
def _p3_response(fn, *args, **kwargs):
    try:
        return jsonify(fn(*args, **kwargs))
    except p3_client.P3Error as exc:
        return _service_error(exc)


@app.get("/api/p3/health")
def api_p3_health():
    return _p3_response(p3_client.health)


@app.get("/api/p3/topology")
def api_p3_topology():
    return _p3_response(p3_client.topology)


@app.get("/api/algo/status")
@app.get("/api/p3/algo/status")
def api_algo_status():
    return _p3_response(p3_client.algo_status)


@app.post("/api/algo/switch")
@app.post("/api/p3/algo/switch")
def api_algo_switch():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error(400, "invalid_json", "请求体必须是 JSON 对象")
    strategy = payload.get("strategy")
    if not isinstance(strategy, str):
        return _json_error(400, "missing_field", "缺少 strategy")
    return _p3_response(p3_client.algo_switch, strategy)


@app.get("/api/traffic/status")
@app.get("/api/p3/traffic/status")
def api_traffic_status():
    return _p3_response(p3_client.traffic_status)


def _capture_params(payload):
    trace = payload.get("trace")
    flows = trace.get("flows") if isinstance(trace, dict) else None
    flows = flows if isinstance(flows, list) else []
    rates = []
    durations = []
    for flow in flows:
        if not isinstance(flow, dict):
            continue
        try:
            rates.append(float(flow.get("rate_mbps")))
        except (TypeError, ValueError):
            pass
        try:
            durations.append(float(flow.get("duration_s")))
        except (TypeError, ValueError):
            pass
    return {
        "profile": payload.get("profile"),
        "max_concurrent_flows": payload.get("max_concurrent_flows"),
        "flow_count": len(flows),
        "rate_mbps": rates[0] if rates else None,
        "duration_s": max(durations) if durations else None,
    }


@app.post("/api/traffic/start")
@app.post("/api/p3/traffic/start")
def api_traffic_start():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error(400, "invalid_json", "请求体必须是 JSON 对象")
    # OpenFlow hard_timeout 是 uint16：P3 用 ceil(duration+5)，上限 65535。
    trace = payload.get("trace")
    if isinstance(trace, dict) and isinstance(trace.get("flows"), list):
        for index, flow in enumerate(trace["flows"]):
            if not isinstance(flow, dict):
                continue
            try:
                duration = float(flow.get("duration_s"))
            except (TypeError, ValueError):
                continue
            if duration > 65530:
                return _json_error(
                    400, "invalid_trace_duration",
                    "trace.flows[%d].duration_s 不能超过 65530"
                    "（OpenFlow hard_timeout 为 uint16）" % index)
    # T26：先做 h1/h4、10Mbps、h1↔h4 ping 与 P3 默认流校验；
    # 校验失败只禁止压测，不影响手动 apply 与 ping/UDP。
    try:
        validation = agent_client.validate_p3()
    except agent_client.AgentError as exc:
        return _json_error(
            exc.status if exc.status in (502, 504) else 503,
            exc.code, exc.message)
    if not validation.get("p3_ready"):
        return jsonify({
            "ok": False,
            "error": "p3_topology_unsupported",
            "message": validation.get("reason")
                       or "当前拓扑无法满足 P3 压测路径要求，请检查主机连通性",
            "checks": validation.get("checks"),
        }), 409
    body = dict(payload)
    meta = body.pop("sdnviz", None)
    if not isinstance(meta, dict):
        meta = {}
    label = meta.get("load_label") or meta.get("label") or "custom"
    note = meta.get("note") or ""
    try:
        data = p3_client.traffic_start(body)
    except p3_client.P3Error as exc:
        return _service_error(exc)
    try:
        capture = get_capture_service().start(
            label, note, params=_capture_params(body), trace=body.get("trace"))
        data["capture"] = capture
    except Exception as exc:
        # 压测已经启动，采集失败不能反过来让压测失败；明确暴露原因
        data["capture_error"] = str(exc)
    return jsonify(data)


@app.get("/api/p3/validate")
def api_p3_validate():
    try:
        return jsonify(agent_client.validate_p3())
    except agent_client.AgentError as exc:
        return _json_error(
            exc.status if exc.status in (502, 504) else 503,
            exc.code, exc.message)


@app.post("/api/traffic/stop")
@app.post("/api/p3/traffic/stop")
def api_traffic_stop():
    try:
        data = p3_client.traffic_stop()
        status = 200
    except p3_client.P3Error as exc:
        data = {"ok": False, "error": exc.code, "message": exc.message}
        status = exc.status
    try:
        capture = get_capture_service().stop("traffic_stop")
        if capture:
            data["capture"] = capture
    except Exception as exc:
        data["capture_error"] = str(exc)
    return jsonify(data), status


@app.get("/api/captures/status")
def api_captures_status():
    return jsonify(get_capture_service().status())


@app.get("/api/captures")
def api_captures_list():
    raw = request.args.get("limit", "100")
    try:
        limit = max(1, min(1000, int(raw)))
    except (TypeError, ValueError):
        return _json_error(400, "invalid_parameter", "limit 必须是整数")
    signature = request.args.get("signature") or None
    items = get_capture_service().list_captures(
        signature=signature, limit=limit)
    return jsonify({"ok": True, "captures": items, "dir": str(
        get_capture_service().directory)})


@app.get("/api/captures/<capture_id>")
def api_capture_one(capture_id):
    try:
        return jsonify(get_capture_service().get_capture(capture_id))
    except CaptureError as exc:
        return _json_error(exc.status, exc.code, exc.message)


@app.post("/api/demo/record_funnel")
def api_record_funnel():
    try:
        status = get_recorder().start()
        return jsonify(status), 202
    except RecorderError as exc:
        return _json_error(exc.status, exc.code, exc.message)


@app.get("/api/demo/record_funnel/status")
def api_record_funnel_status():
    return jsonify(get_recorder().status())


@app.get("/api/showcase/topologies")
def api_showcase_topologies():
    return jsonify(get_capture_service().topologies())


@app.get("/api/showcase/datasets")
def api_showcase_datasets():
    signature = request.args.get("signature") or None
    return jsonify({
        "ok": True,
        "signature": signature,
        "datasets": get_capture_service().datasets(signature=signature),
    })


@app.get("/api/metrics/history")
@app.get("/api/p3/metrics/history")
def api_metrics_history():
    raw = request.args.get("limit", "60")
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        return _json_error(400, "invalid_parameter", "limit 必须是整数")
    return _p3_response(p3_client.metrics_history, limit)


@app.get("/api/metrics/current")
@app.get("/api/p3/metrics/current")
def api_metrics_current():
    return _p3_response(p3_client.metrics_current)


@app.get("/api/experiments/scenarios")
@app.get("/api/p3/experiments/scenarios")
def api_experiment_scenarios():
    return _p3_response(p3_client.scenarios)


@app.get("/api/experiments/scenarios/<scenario_id>")
@app.get("/api/p3/experiments/scenarios/<scenario_id>")
def api_experiment_scenario(scenario_id):
    return _p3_response(p3_client.scenario, scenario_id)


# ------------------------------------------------------------------ Ryu 代理
@app.get("/stats/<path:sub>")
def ryu_stats_get(sub):
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/stats/" + sub)


@app.post("/stats/<path:sub>")
@app.delete("/stats/<path:sub>")
def ryu_stats_write(sub):
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/stats/" + sub)


@app.get("/topology")
def ryu_topology():
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/topology")


@app.get("/links")
def ryu_links():
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/links")


@app.get("/hosts")
def ryu_hosts():
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/hosts")


@app.get("/check")
def ryu_check():
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/check")


@app.get("/v1.0/topology/<path:sub>")
def ryu_topology_v1(sub):
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/v1.0/topology/" + sub)


@app.post("/paths/<path:sub>")
def ryu_paths(sub):
    return _proxy(config.RYU_BASE, config.RYU_TIMEOUT, "/paths/" + sub)


# ------------------------------------------------------------------ agent 兜底
# 注意：Flask 的静态路由优先于这个动态规则，因此 /api/health、后续的
# /api/topology、/api/ai/* 不会被误转发到 agent。
@app.route("/api/<path:sub>", methods=["GET", "POST", "DELETE", "PUT"])
def agent_proxy(sub):
    # 文件库路由必须由本服务处理，绝不能落到 agent 兜底代理。
    if sub == "specs" or sub.startswith("specs/"):
        return _json_error(404, "not_found", "接口不存在：%s" % request.path)
    return _proxy(config.AGENT_BASE, config.AGENT_TIMEOUT, "/" + sub)


@app.errorhandler(404)
def _not_found(err):
    if request.path.startswith("/api/"):
        return _json_error(404, "not_found", "接口不存在：%s" % request.path)
    return err


def main():
    parser = argparse.ArgumentParser(description="sdn-viz Flask 服务")
    parser.add_argument("--host", default=config.HOST)
    parser.add_argument("--port", type=int, default=config.PORT)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    lan_ip = config.detect_lan_ip()
    if args.host in ("0.0.0.0", "::"):
        print("sdn-viz 页面: http://%s:%d/" % (lan_ip or "127.0.0.1", args.port),
              flush=True)
        print("  监听 %s：局域网可访问（/api/* 也会暴露，只在隔离网络里用；"
              "--host 127.0.0.1 可收回）" % args.host, flush=True)
    else:
        print("sdn-viz 页面: http://%s:%d/" % (args.host, args.port), flush=True)
        print("  监听 %s：仅本机可访问" % args.host, flush=True)
    print("  Ryu   = %s" % config.RYU_BASE, flush=True)
    print("  agent = %s" % config.AGENT_BASE, flush=True)
    print("  " + config.ai_summary(), flush=True)
    app.run(host=args.host, port=args.port, debug=args.debug, threaded=True)


if __name__ == "__main__":
    main()
