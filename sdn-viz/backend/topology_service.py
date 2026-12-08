#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把拓扑 spec、Ryu 发现态与控制代理主机信息合并成统一模型。"""
import datetime
import hashlib
import json
import os
import re
import stat as statmod
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import config
from backend import agent_client, p3_client, ryu_client
from topology_spec import (SpecError, host_switch_map, normalize_spec,
                           p3_static_check, topology_signature)

MAX_SPEC_BYTES = 1024 * 1024
SPEC_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.json$")


class TopologyError(Exception):
    def __init__(self, message, status=503, code="topology_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _rel_path(path):
    """仓库内文件返回相对路径，仓库外返回绝对路径。"""
    absolute = os.path.realpath(path)
    try:
        rel = os.path.relpath(absolute, str(config.ROOT))
    except ValueError:
        return absolute
    if rel.startswith(".." + os.sep) or rel == "..":
        return absolute
    return rel


def _slug(text, fallback="topology"):
    """把任意名称压成 ASCII 文件名片段；中文等字符丢弃后回退到默认值。"""
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or ""))
    value = value.strip("-._")[:40]
    return value or fallback


def _canonical_spec(spec):
    """规范化并排序，用于判断两份 spec 是否语义等价。非法返回 None。"""
    try:
        spec = normalize_spec(spec)
    except SpecError:
        return None
    switches = sorted(spec["switches"], key=lambda item: item["name"])
    hosts = sorted(spec["hosts"], key=lambda item: item["name"])
    links = []
    for link in spec["links"]:
        a, b = link["a"], link["b"]
        port_a, port_b = link["port_a"], link["port_b"]
        if a > b:
            a, b, port_a, port_b = b, a, port_b, port_a
        links.append({
            "a": a, "b": b, "port_a": port_a, "port_b": port_b,
            "bw": link["bw"], "delay_ms": link["delay_ms"],
            "loss": link["loss"],
        })
    links.sort(key=lambda item: (item["a"], item["b"]))
    return json.dumps({
        "version": spec["version"],
        "name": spec["name"],
        "switches": switches,
        "hosts": hosts,
        "links": links,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def specs_equivalent(left, right):
    canonical_left = _canonical_spec(left)
    canonical_right = _canonical_spec(right)
    return canonical_left is not None and canonical_left == canonical_right


class TopologyService:
    def __init__(self, spec_path=None, spec_dir=None, baseline_path=None):
        initial = spec_path or config.DEFAULT_SPEC_PATH
        self.spec_dir = os.path.realpath(str(spec_dir or config.SPEC_DIR))
        self.baseline_path = os.path.realpath(
            str(baseline_path or initial))
        self._active_path = self.baseline_path
        self._lock = threading.RLock()
        self._cache = None
        self._cache_key = None

    # -------------------------------------------------------------- spec
    @property
    def active_path(self):
        return self._active_path

    @property
    def spec_path(self):
        """兼容旧代码：返回当前生效（active）文件路径。"""
        return self._active_path

    @spec_path.setter
    def spec_path(self, value):
        self._active_path = os.path.realpath(str(value))

    def _stat_key(self, path):
        real = os.path.realpath(path)
        stat = os.stat(real)
        return (real, stat.st_mtime_ns, stat.st_size, stat.st_ino)

    def get_spec(self):
        path = self._active_path
        try:
            key = self._stat_key(path)
        except OSError:
            raise TopologyError("找不到拓扑配置：%s" % path, 500, "spec_missing")
        with self._lock:
            if self._cache_key == key and self._cache is not None:
                return self._cache
        try:
            data = self._read_bytes_no_follow(path)
            raw = json.loads(data.decode("utf-8"))
        except (OSError, ValueError) as exc:
            raise TopologyError("读取拓扑配置失败：%s" % exc, 500, "spec_invalid")
        except TopologyError as exc:
            raise TopologyError("读取拓扑配置失败：%s" % exc.message,
                                exc.status, exc.code)
        try:
            spec = normalize_spec(raw)
        except SpecError as exc:
            raise TopologyError("拓扑配置不合法：%s" % exc, 500, "spec_invalid")
        with self._lock:
            self._cache = spec
            self._cache_key = key
        return spec

    def save_spec(self, spec):
        """覆盖写当前生效文件。

        已废弃：T9C 起 apply 流程不再调用它（要保证文件库里的已有文件不被改写）。
        保留给显式需要覆盖的场景。
        """
        path = self._active_path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(spec, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
        with self._lock:
            self._cache = spec
            self._cache_key = None
        return spec

    def invalidate(self):
        with self._lock:
            self._cache_key = None

    # ------------------------------------------------------------ 文件库
    def _in_library(self, path):
        try:
            return os.path.commonpath(
                [os.path.realpath(path), self.spec_dir]) == self.spec_dir
        except ValueError:
            return False

    def _bad_name(self, message):
        return TopologyError(message, 400, "bad_spec_name")

    def _resolve_library_file(self, file):
        """把文件名解析成库内绝对路径；拒绝穿越、隐藏文件与符号链接。"""
        if not isinstance(file, str):
            raise self._bad_name("文件名必须是字符串")
        name = file.strip()
        if not name or len(name) > 128:
            raise self._bad_name("文件名不合法")
        if name != os.path.basename(name) or name in (".", ".."):
            raise self._bad_name("文件名不能包含路径：%s" % file)
        if "\x00" in name or name.startswith("."):
            raise self._bad_name("文件名不合法：%s" % file)
        if not SPEC_FILENAME_RE.match(name) or not name.lower().endswith(".json"):
            raise self._bad_name("只接受库目录下以 .json 结尾的 ASCII 文件名：%s" % file)
        path = os.path.join(self.spec_dir, name)
        if not self._in_library(path):
            raise self._bad_name("文件名越界：%s" % file)
        if os.path.islink(path):
            raise TopologyError("拒绝读取符号链接：%s" % name,
                                400, "spec_file_unsafe")
        if not os.path.exists(path):
            raise TopologyError("拓扑文件不存在：%s" % name, 404, "spec_not_found")
        if not os.path.isfile(path):
            raise TopologyError("目标不是普通文件：%s" % name,
                                400, "spec_file_unsafe")
        return os.path.realpath(path)

    def _read_bytes_no_follow(self, path):
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            raise TopologyError("拓扑文件不存在：%s" % path, 404, "spec_not_found")
        except OSError as exc:
            if getattr(exc, "errno", None) == getattr(os, "ELOOP", 40):
                raise TopologyError("拒绝读取符号链接：%s" % path,
                                    400, "spec_file_unsafe")
            raise TopologyError("读取拓扑文件失败：%s" % exc, 500,
                                "spec_read_failed")
        try:
            info = os.fstat(fd)
            if not statmod.S_ISREG(info.st_mode):
                raise TopologyError("目标不是普通文件：%s" % path,
                                    400, "spec_file_unsafe")
            if info.st_size > MAX_SPEC_BYTES:
                raise TopologyError("文件超过 %d 字节上限：%s"
                                    % (MAX_SPEC_BYTES, path),
                                    413, "spec_too_large")
            chunks = []
            remaining = MAX_SPEC_BYTES + 1
            while remaining > 0:
                chunk = os.read(fd, min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            return b"".join(chunks)
        finally:
            os.close(fd)

    def _describe_path(self, path):
        absolute = os.path.realpath(str(path))
        info = {
            "file": os.path.basename(absolute),
            "name": None,
            "rel_path": _rel_path(absolute),
            "abs_path": absolute,
            "in_library": self._in_library(absolute),
            "exists": False,
            "valid": False,
            "error": None,
            "size": None,
            "mtime": None,
            "mtime_iso": None,
            "sha256": None,
            "summary": None,
            "active": False,
            "baseline": False,
            "deletable": False,
            "delete_block_reason": None,
            "p3_capable": False,
            "p3_reason": None,
            "signature": None,
        }
        try:
            stat = os.stat(absolute)
        except OSError:
            info["error"] = "文件不存在：%s" % absolute
            return info
        info["exists"] = True
        info["size"] = stat.st_size
        info["mtime"] = stat.st_mtime
        try:
            info["mtime_iso"] = datetime.datetime.fromtimestamp(
                stat.st_mtime).astimezone().isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            info["mtime_iso"] = None
        if stat.st_size > MAX_SPEC_BYTES:
            info["error"] = "文件超过 %d 字节上限" % MAX_SPEC_BYTES
            return info
        try:
            data = self._read_bytes_no_follow(absolute)
        except TopologyError as exc:
            info["error"] = exc.message
            return info
        info["sha256"] = hashlib.sha256(data).hexdigest()
        try:
            raw = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            info["error"] = "JSON 解析失败：%s" % exc
            return info
        try:
            spec = normalize_spec(raw)
        except SpecError as exc:
            info["error"] = "拓扑不合法：%s" % exc
            return info
        p3 = p3_static_check(spec)
        info.update({
            "name": spec["name"],
            "valid": True,
            "summary": {
                "n_switches": len(spec["switches"]),
                "n_hosts": len(spec["hosts"]),
                "n_links": len(spec["links"]),
            },
            "p3_capable": bool(p3["capable"]),
            "p3_reason": p3["reason"],
            "signature": topology_signature(spec),
        })
        return info

    @staticmethod
    def _same_path(left, right):
        return os.path.realpath(str(left)) == os.path.realpath(str(right))

    def _with_access(self, info):
        is_active = self._same_path(info["abs_path"], self._active_path)
        is_baseline = self._same_path(info["abs_path"], self.baseline_path)
        info["active"] = is_active
        info["baseline"] = is_baseline
        info["deletable"] = bool(
            info["exists"] and info["in_library"]
            and not is_active and not is_baseline)
        if not info["exists"]:
            info["delete_block_reason"] = "文件不存在"
        elif not info["in_library"]:
            info["delete_block_reason"] = "文件不在拓扑文件库内"
        elif is_active and is_baseline:
            info["delete_block_reason"] = "当前生效文件与启动基线均不可删除"
        elif is_active:
            info["delete_block_reason"] = "当前生效文件不可删除"
        elif is_baseline:
            info["delete_block_reason"] = "启动基线文件不可删除"
        return info

    def active_info(self):
        return self._with_access(self._describe_path(self._active_path))

    def baseline_info(self):
        return self._with_access(self._describe_path(self.baseline_path))

    def spec_info(self, file):
        info = self._with_access(
            self._describe_path(self._resolve_library_file(file)))
        return {"ok": True, "info": info}

    def list_specs(self):
        directory = self.spec_dir
        dir_exists = os.path.isdir(directory)
        files = []
        if dir_exists:
            try:
                entries = list(os.scandir(directory))
            except OSError as exc:
                raise TopologyError("读取拓扑文件库失败：%s" % exc, 500,
                                    "spec_dir_unreadable")
            for entry in entries:
                name = entry.name
                if name.startswith(".") or not name.lower().endswith(".json"):
                    continue
                if not SPEC_FILENAME_RE.match(name):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                info = self._with_access(self._describe_path(entry.path))
                info["file"] = name
                files.append(info)
        files.sort(key=lambda item: (
            not item["active"], not item["baseline"], item["file"].lower()))
        return {
            "ok": True,
            "dir": directory,
            "dir_exists": dir_exists,
            "active": self.active_info(),
            "baseline": self.baseline_info(),
            "files": files,
        }

    def read_spec_file(self, file):
        path = self._resolve_library_file(file)
        info = self._with_access(self._describe_path(path))
        if not info["valid"]:
            status = 413 if info.get("size") and info["size"] > MAX_SPEC_BYTES else 422
            raise TopologyError(info["error"] or "拓扑文件不合法",
                                status, "spec_invalid")
        data = self._read_bytes_no_follow(path)
        try:
            raw = json.loads(data.decode("utf-8"))
            spec = normalize_spec(raw)
        except (UnicodeDecodeError, ValueError, SpecError) as exc:
            raise TopologyError("拓扑文件不合法：%s" % exc, 422, "spec_invalid")
        info["file"] = os.path.basename(path)
        return {"ok": True, "file": info["file"], "info": info, "spec": spec}

    def save_spec_copy(self, spec, name=None, source_file=None):
        """把 spec 另存为库内新文件；绝不覆盖已有文件。"""
        try:
            spec = normalize_spec(spec)
        except SpecError as exc:
            raise TopologyError("拓扑不合法：%s" % exc, 422, "spec_invalid")
        payload = (json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(payload) > MAX_SPEC_BYTES:
            raise TopologyError("序列化后的拓扑超过 %d 字节上限" % MAX_SPEC_BYTES,
                                413, "spec_too_large")
        try:
            os.makedirs(self.spec_dir, exist_ok=True)
        except OSError as exc:
            raise TopologyError("无法创建拓扑文件库：%s" % exc, 500,
                                "spec_dir_unwritable")
        slug = _slug(name or spec.get("name") or
                     (source_file or "").rsplit(".", 1)[0] or "topology")
        stamp = time.strftime("%Y%m%d-%H%M%S") + "-%06d" % (
            int(time.time() * 1000000) % 1000000)
        base = "custom_%s-%s" % (slug, stamp)
        flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0))
        target = None
        fd = None
        for attempt in range(1, 51):
            filename = base + ("" if attempt == 1 else "-%d" % attempt) + ".json"
            candidate = os.path.join(self.spec_dir, filename)
            try:
                fd = os.open(candidate, flags, 0o644)
                target = candidate
                break
            except FileExistsError:
                continue
            except OSError as exc:
                raise TopologyError("创建拓扑文件失败：%s" % exc, 500,
                                    "spec_write_failed")
        if fd is None or target is None:
            raise TopologyError("无法生成不重复的拓扑文件名", 500,
                                "spec_write_failed")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
        except OSError as exc:
            try:
                os.unlink(target)
            except OSError:
                pass
            raise TopologyError("写入拓扑文件失败：%s" % exc, 500,
                                "spec_write_failed")
        info = self._with_access(self._describe_path(target))
        info["reused"] = False
        return {
            "ok": True,
            "file": os.path.basename(target),
            "rel_path": info["rel_path"],
            "abs_path": info["abs_path"],
            "sha256": info["sha256"],
            "size": info["size"],
            "mtime": info["mtime"],
            "mtime_iso": info["mtime_iso"],
            "info": info,
        }

    def copy_spec_file(self, file, name=None):
        source = self.read_spec_file(file)
        base_name = name or source["spec"].get("name") or file.rsplit(".", 1)[0]
        return self.save_spec_copy(source["spec"],
                                   name="%s-copy" % base_name,
                                   source_file=file)

    def delete_spec_file(self, file):
        path = self._resolve_library_file(file)
        info = self._with_access(self._describe_path(path))
        name = os.path.basename(path)
        if info["active"] and info["baseline"]:
            raise TopologyError("该文件同时是当前生效文件和启动基线，禁止删除：%s"
                                % name, 409, "spec_active")
        if info["active"]:
            raise TopologyError("当前生效文件不可删除：%s" % name,
                                409, "spec_active")
        if info["baseline"]:
            raise TopologyError("启动基线文件不可删除：%s" % name,
                                409, "spec_baseline")
        try:
            os.unlink(path)
        except OSError as exc:
            raise TopologyError("删除拓扑文件失败：%s" % exc, 500,
                                "spec_delete_failed")
        self.invalidate()
        return {"ok": True, "deleted": name}

    def activate_spec(self, file):
        path = self._resolve_library_file(file)
        info = self._describe_path(path)
        if not info["valid"]:
            raise TopologyError(info["error"] or "拓扑文件不合法",
                                422, "spec_invalid")
        with self._lock:
            self._active_path = path
            self._cache_key = None
        return self.active_info()

    def activate_baseline(self):
        path = os.path.realpath(self.baseline_path)
        info = self._describe_path(path)
        if not info["valid"]:
            raise TopologyError("启动基线不可用：%s" % (info["error"] or path),
                                422, "baseline_invalid")
        with self._lock:
            self._active_path = path
            self._cache_key = None
        return self.active_info()

    # ------------------------------------------------------------ snapshot
    def _fetch_live(self):
        spec = self.get_spec()
        with ThreadPoolExecutor(max_workers=3) as pool:
            topo_future = pool.submit(ryu_client.get_topology)
            hosts_future = pool.submit(self._safe_agent_hosts)
            p3_future = pool.submit(self._safe_p3_topology)
            try:
                topo = topo_future.result()
            except ryu_client.RyuError as exc:
                raise TopologyError(
                    "无法读取 Ryu 拓扑：%s" % exc.message,
                    exc.status if exc.status in (502, 504) else 503,
                    exc.code,
                )
            agent_hosts, agent_error = hosts_future.result()
            p3_topo, p3_error = p3_future.result()
        return spec, topo, agent_hosts, agent_error, p3_topo, p3_error

    @staticmethod
    def _safe_p3_topology():
        try:
            return p3_client.topology(), None
        except p3_client.P3Error as exc:
            return None, exc.message

    @staticmethod
    def _safe_agent_hosts():
        try:
            return agent_client.get_hosts(), None
        except agent_client.AgentError as exc:
            return [], exc.message

    def snapshot(self):
        (spec, topo, agent_hosts, agent_error,
         p3_topo, p3_error) = self._fetch_live()
        return self.build_model(spec, topo, agent_hosts, agent_error,
                                p3_topo, p3_error)

    # ---------------------------------------------------------------- model
    def build_model(self, spec, topo, agent_hosts=None, agent_error=None,
                    p3_topo=None, p3_error=None):
        warnings = []
        switches_spec = {item["name"]: item for item in spec["switches"]}
        hosts_spec = {item["name"]: item for item in spec["hosts"]}
        dpid_to_name = {item["dpid"]: item["name"] for item in spec["switches"]}
        name_to_dpid = {item["name"]: item["dpid"] for item in spec["switches"]}

        live_switches = []
        for entry in topo.get("switches") or []:
            try:
                live_switches.append(int(entry.get("dpid")))
            except (TypeError, ValueError):
                continue
        live_switch_set = set(live_switches)

        # 发现态里的链路：按 dpid 对分组
        discovered_links = {}
        for entry in topo.get("links") or []:
            try:
                a_dpid = int(entry.get("src_dpid"))
                b_dpid = int(entry.get("dst_dpid"))
                a_port = int(entry.get("src_port"))
                b_port = int(entry.get("dst_port"))
            except (TypeError, ValueError):
                continue
            if a_dpid == b_dpid:
                continue
            key = (min(a_dpid, b_dpid), max(a_dpid, b_dpid))
            discovered_links.setdefault(key, []).append(
                (a_dpid, a_port, b_dpid, b_port))

        # 发现态里的主机：MAC -> (dpid, port)
        discovered_hosts = {}
        for entry in topo.get("hosts") or []:
            mac = str(entry.get("mac") or "").lower()
            try:
                dpid = int(entry.get("dpid"))
                port = int(entry.get("port"))
            except (TypeError, ValueError):
                continue
            if mac:
                discovered_hosts[mac] = (dpid, port)

        # 控制代理知道所有已建主机，按名字对上 spec
        agent_by_name = {}
        for entry in agent_hosts or []:
            name = entry.get("name")
            if name:
                agent_by_name[name] = entry

        # P3 /api/topology 的链路统计：按无向端点对匹配，方向由发现顺序决定
        p3_links = {}
        for entry in (p3_topo or {}).get("links") or []:
            a, b = entry.get("src"), entry.get("dst")
            if not a or not b:
                continue
            p3_links[tuple(sorted((str(a), str(b))))] = entry

        host_edges = host_switch_map(spec)
        attached_hosts = {name: [] for name in switches_spec}
        neighbors = {name: set() for name in switches_spec}
        host_names = set(hosts_spec)

        for link in spec["links"]:
            a, b = link["a"], link["b"]
            if a in switches_spec and b in switches_spec:
                neighbors[a].add(b)
                neighbors[b].add(a)

        link_models = []
        discovered_link_count = 0
        for link in spec["links"]:
            a, b = link["a"], link["b"]
            a_spec = switches_spec.get(a)
            b_spec = switches_spec.get(b)
            model = {
                "id": "l:%s-%s" % tuple(sorted((a, b))),
                "a": a,
                "b": b,
                "port_a": link["port_a"],
                "port_b": link["port_b"],
                "a_role": "host" if a in host_names else "switch",
                "b_role": "host" if b in host_names else "switch",
                "bw": link["bw"],
                "delay_ms": link["delay_ms"],
                "loss": link["loss"],
                "discovered": False,
                "ports_source": "spec",
                # P3 实时统计（字段缺失时为 None，不自行估算）
                "weight": None,
                "mst": None,
                "failed": False,
                "utilization": None,
                "capacity_mbps": None,
                "tx_bps": None,
                "rx_bps": None,
                "status": None,
                "p3_discovered": False,
            }

            p3_entry = p3_links.get(tuple(sorted((a, b))))
            if p3_entry:
                model.update({
                    "p3_discovered": True,
                    "weight": p3_entry.get("weight"),
                    "utilization": p3_entry.get("utilization"),
                    "capacity_mbps": p3_entry.get("capacity_mbps"),
                    "tx_bps": p3_entry.get("tx_bps"),
                    "rx_bps": p3_entry.get("rx_bps"),
                    "status": p3_entry.get("status"),
                    "failed": p3_entry.get("status") == "down",
                })

            if a in switches_spec and b in switches_spec:
                dpid_a = a_spec["dpid"]
                dpid_b = b_spec["dpid"]
                # 未发现的链路沿用 spec 端口，避免 port_a 未赋值
                port_a, port_b = link["port_a"], link["port_b"]
                found = discovered_links.get(
                    (min(dpid_a, dpid_b), max(dpid_a, dpid_b)))
                if found:
                    src_dpid, src_port, dst_dpid, dst_port = found[0]
                    if src_dpid == dpid_a:
                        port_a, port_b = src_port, dst_port
                    else:
                        port_a, port_b = dst_port, src_port
                    model["discovered"] = True
                    discovered_link_count += 1
                    if (port_a, port_b) != (model["port_a"], model["port_b"]):
                        warnings.append(
                            "链路 %s-%s 的端口与配置不一致（配置 %d/%d，实际 %d/%d），"
                            "已按 Ryu 发现结果显示"
                            % (a, b, model["port_a"], model["port_b"], port_a, port_b))
                        model["port_a"], model["port_b"] = port_a, port_b
                        model["ports_source"] = "discovery"
                else:
                    warnings.append("链路 %s-%s 尚未被 Ryu 发现" % (a, b))
            else:
                switch_name = a if b in host_names else b
                host_name = b if switch_name == a else a
                port_a = link["port_a"]
                port_b = link["port_b"]
                switch_port = port_a if switch_name == a else port_b
                host_port = port_b if switch_name == a else port_a
                host_info = hosts_spec.get(host_name) or {}
                actual = discovered_hosts.get(str(host_info.get("mac", "")).lower())
                if actual:
                    dpid, actual_port = actual
                    actual_switch = dpid_to_name.get(dpid)
                    if actual_switch != switch_name:
                        warnings.append(
                            "主机 %s 实际接在 %s，配置写的是 %s"
                            % (host_name, actual_switch or ("dpid %d" % dpid),
                               switch_name))
                    elif actual_port != switch_port:
                        warnings.append(
                            "主机 %s 在 %s 上的端口与配置不一致"
                            "（配置 %d，实际 %d），已按 Ryu 发现结果显示"
                            % (host_name, switch_name, switch_port, actual_port))
                        if switch_name == a:
                            port_a = actual_port
                        else:
                            port_b = actual_port
                        model["ports_source"] = "discovery"
                    model["discovered"] = True
                    discovered_link_count += 1
                else:
                    warnings.append("主机 %s 尚未被 Ryu 发现（尚未产生 ARP）"
                                    % host_name)
            model["port_a"] = port_a
            model["port_b"] = port_b
            link_models.append(model)

        # 交换机模型
        switch_models = []
        missing_switches = []
        for name, item in switches_spec.items():
            dpid = item["dpid"]
            live = dpid in live_switch_set
            if not live:
                missing_switches.append(name)
            switch_models.append({
                "id": name,
                "name": name,
                "label": name,
                "group": "switch",
                "dpid": dpid,
                "x": item.get("x"),
                "y": item.get("y"),
                "degree": len(neighbors[name]),
                "neighbors": sorted(neighbors[name]),
                "hosts": [],
                "discovered": live,
                "ports": sorted(
                    {l["port_a"] if l["a"] == name else l["port_b"]
                     for l in link_models if l["a"] == name or l["b"] == name}),
            })
        switch_by_name = {item["name"]: item for item in switch_models}

        # 主机模型
        host_models = []
        discovered_host_count = 0
        for name, item in hosts_spec.items():
            mac = str(item.get("mac") or "").lower()
            switch_name, switch_port, host_port = host_edges.get(
                name, (None, None, None))
            actual = discovered_hosts.get(mac)
            discovered = actual is not None
            actual_switch = None
            actual_port = None
            if actual:
                actual_switch = dpid_to_name.get(actual[0])
                actual_port = actual[1]
                discovered_host_count += 1
            agent_info = agent_by_name.get(name)
            host_models.append({
                "id": name,
                "name": name,
                "label": name,
                "group": "host",
                "ip": item.get("ip"),
                "mac": item.get("mac"),
                "x": item.get("x"),
                "y": item.get("y"),
                "switch": switch_name,
                "switch_port": switch_port,
                "host_port": host_port,
                "discovered": discovered,
                "discovered_switch": actual_switch,
                "discovered_port": actual_port,
                "agent_seen": agent_info is not None,
                "agent_ip": (agent_info or {}).get("ip"),
            })
            if switch_name and switch_name in switch_by_name:
                switch_by_name[switch_name]["hosts"].append(name)

        if missing_switches:
            warnings.append("以下交换机尚未被 Ryu 发现：%s"
                            % ", ".join(missing_switches))
        if agent_error:
            warnings.append("控制代理不可达：%s" % agent_error)

        unknown_macs = [mac for mac in discovered_hosts
                        if mac not in {str(h.get("mac", "")).lower()
                                       for h in spec["hosts"]}]
        if unknown_macs:
            warnings.append("发现未登记主机 MAC：%s" % ", ".join(unknown_macs))

        half_links = topo.get("half_links") or []
        if half_links:
            warnings.append("Ryu 拓扑尚未收敛：%d 条半链路" % len(half_links))
        if topo.get("topo_settled") is False:
            warnings.append("Ryu 报告拓扑尚未稳定")

        if missing_switches:
            ready = False
        elif half_links:
            ready = False
        elif bool(topo.get("topo_settled")) is False:
            ready = False
        else:
            ready = True

        return {
            "ok": True,
            "version": 1,
            "name": spec.get("name"),
            "source": "live",
            "ready": ready,
            "switches": switch_models,
            "hosts": host_models,
            "links": link_models,
            "host_switch": {
                name: {"switch": sw, "switch_port": sp, "host_port": hp}
                for name, (sw, sp, hp) in host_edges.items()
            },
            "mst_edges": (p3_topo or {}).get("mst_edges") or [],
            "p3": {
                "online": p3_topo is not None,
                "error": p3_error,
                "strategy": ((p3_topo or {}).get("meta") or {}).get("strategy"),
                "max_utilization": ((p3_topo or {}).get("meta") or {}).get(
                    "max_utilization"),
                "avg_utilization": ((p3_topo or {}).get("meta") or {}).get(
                    "avg_utilization"),
                "mst_ready": ((p3_topo or {}).get("meta") or {}).get(
                    "mst_ready"),
            },
            "summary": {
                "n_switches": len(spec["switches"]),
                "n_hosts": len(spec["hosts"]),
                "n_links": len(spec["links"]),
                "n_discovered_switches": len(live_switch_set),
                "n_discovered_hosts": discovered_host_count,
                "n_discovered_links": discovered_link_count,
            },
            "ryu": {
                "online": True,
                "topo_settled": bool(topo.get("topo_settled")),
                "half_links": len(half_links),
            },
            "warnings": warnings,
        }

    # ---------------------------------------------------------------- 路径
    def compute_path(self, src, dst):
        spec = self.get_spec()
        host_names = {host["name"] for host in spec["hosts"]}
        if src not in host_names:
            raise TopologyError("未知源主机：%s" % src, 400, "unknown_host")
        if dst not in host_names:
            raise TopologyError("未知目的主机：%s" % dst, 400, "unknown_host")
        if src == dst:
            raise TopologyError("源和目的不能是同一台主机", 400, "same_host")

        adjacency = {node: [] for node in
                     [s["name"] for s in spec["switches"]] + list(host_names)}
        for link in spec["links"]:
            adjacency[link["a"]].append(link["b"])
            adjacency[link["b"]].append(link["a"])

        prev = {src: None}
        queue = deque([src])
        while queue:
            node = queue.popleft()
            if node == dst:
                break
            for neighbor in adjacency[node]:
                if neighbor not in prev:
                    prev[neighbor] = node
                    queue.append(neighbor)
        if dst not in prev:
            raise TopologyError("源与目的之间没有路径", 404, "no_path")

        path = []
        node = dst
        while node is not None:
            path.append(node)
            node = prev[node]
        path.reverse()

        dpid_by_name = {s["name"]: s["dpid"] for s in spec["switches"]}
        sw_path = [dpid_by_name[name] for name in path if name in dpid_by_name]
        return {
            "ok": True,
            "src": src,
            "dst": dst,
            "path": path,
            "sw_path": sw_path,
            "hops": len(path) - 1,
            "switch_hops": max(0, len(sw_path) - 1),
            "source": "spec_bfs",
        }


_service = None
_service_lock = threading.Lock()


def get_service():
    global _service
    with _service_lock:
        if _service is None:
            _service = TopologyService()
        return _service
