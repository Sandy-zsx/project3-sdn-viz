#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeepSeek 自然语言生成拓扑。

只接 DeepSeek 官方 API；key 只从环境变量 DEEPSEEK_API_KEY 读取，
绝不出现在返回体、日志或异常信息里。没有 key 时明确报错，不做本地兜底。

生成结果一律经过 topology_spec.normalize_spec 校验；校验失败时带着错误信息
让模型修正一次，仍失败返回 422。
"""
import json
import re

import requests

import config
from topology_spec import SpecError, normalize_spec

SYSTEM_PROMPT = """你是 SDN 实验拓扑生成器。根据用户的中文描述，输出**一个 JSON 对象**，
不要输出解释、Markdown 或代码围栏。

JSON 结构（version 固定为 1）：
{
  "version": 1,
  "name": "简短的英文/数字名称",
  "switches": [{"name": "s1", "dpid": 1, "x": 100, "y": 100}],
  "hosts": [{"name": "h1", "ip": "10.0.0.1/24", "mac": "00:00:00:00:00:01",
             "x": 40, "y": 40}],
  "links": [{"a": "s1", "b": "h1", "port_a": 1, "port_b": 1,
             "bw": 100, "delay_ms": 2.0, "loss": 0.0}]
}

硬性约束：
- 节点总数（交换机 + 主机）不超过 64，链路不超过 256；至少 1 台交换机、1 台主机。
- name 以字母开头，只能包含字母、数字、下划线，最长 32 字符；所有节点名唯一。
- 交换机 dpid 是 1 以上的整数且唯一；主机 IP 用 CIDR（如 10.0.0.1/24）且唯一；
  MAC 形如 00:00:00:00:00:01 且唯一。
- links 是所有物理链路：既包括交换机↔交换机，也包括主机↔交换机。
  主机之间不能直连，不能有自环或重复链路；**每台主机必须且只能有一条链路**。
- 拓扑必须连通（从任意节点都能到达其它所有节点）。
- port_a / port_b 是各自节点上的端口号（1..65535），同一节点内不能重复；
  不确定时可以省略，服务端会自动分配。
- bw 单位 Mbps（1..1000），delay_ms 单位毫秒（0..1000），
  loss 是 0..1 的小数（0.01 表示 1%）。
- x / y 是画布坐标（数字，建议 0..1200），尽量让拓扑舒展、不要重叠。

示例（3 台交换机环形，每台接 1 台主机）：
{"version":1,"name":"ring3","switches":[{"name":"s1","dpid":1,"x":300,"y":100},
{"name":"s2","dpid":2,"x":500,"y":350},{"name":"s3","dpid":3,"x":100,"y":350}],
"hosts":[{"name":"h1","ip":"10.0.0.1/24","mac":"00:00:00:00:00:01","x":300,"y":20},
{"name":"h2","ip":"10.0.0.2/24","mac":"00:00:00:00:00:02","x":620,"y":400},
{"name":"h3","ip":"10.0.0.3/24","mac":"00:00:00:00:00:03","x":20,"y":400}],
"links":[{"a":"s1","b":"s2","port_a":1,"port_b":1,"bw":100,"delay_ms":2,"loss":0},
{"a":"s2","b":"s3","port_a":2,"port_b":1,"bw":100,"delay_ms":2,"loss":0},
{"a":"s3","b":"s1","port_a":2,"port_b":2,"bw":100,"delay_ms":2,"loss":0},
{"a":"h1","b":"s1","port_a":1,"port_b":3,"bw":100,"delay_ms":2,"loss":0},
{"a":"h2","b":"s2","port_a":1,"port_b":3,"bw":100,"delay_ms":2,"loss":0},
{"a":"h3","b":"s3","port_a":1,"port_b":3,"bw":100,"delay_ms":2,"loss":0}]}
"""

FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)


class AiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def status():
    """不返回 key；只告诉前端是否可用、用哪个模型。"""
    return {
        "configured": bool(config.DEEPSEEK_API_KEY),
        "model": config.DEEPSEEK_MODEL,
        "base": config.DEEPSEEK_BASE,
    }


def _extract_json(text):
    """去掉 ```json 围栏，取出 JSON 对象文本。"""
    if not isinstance(text, str):
        raise ValueError("模型响应不是文本")
    match = FENCE_RE.match(text)
    body = match.group(1) if match else text.strip()
    start = body.find("{")
    end = body.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型响应里没有 JSON 对象")
    return body[start:end + 1]


def _chat(messages):
    """调用 DeepSeek chat/completions；返回 (content, usage)。"""
    key = config.DEEPSEEK_API_KEY
    if not key:
        raise AiError(
            503,
            "deepseek_not_configured",
            "未配置 DeepSeek：设置 DEEPSEEK_API_KEY 后重启 app.py",
        )
    url = config.DEEPSEEK_BASE + "/chat/completions"
    payload = {
        "model": config.DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(
            url, json=payload, headers=headers,
            timeout=config.DEEPSEEK_TIMEOUT,
        )
    except requests.Timeout:
        raise AiError(504, "deepseek_timeout",
                      "DeepSeek 请求超时（%ss）" % config.DEEPSEEK_TIMEOUT)
    except (requests.ConnectionError, OSError) as exc:
        # 不把 key / 请求头带进错误信息
        raise AiError(502, "deepseek_unreachable",
                      "无法连接 DeepSeek：%s" % type(exc).__name__)
    if resp.status_code != 200:
        detail = ""
        try:
            body = resp.json()
            detail = (body.get("error") or {}).get("message") or ""
        except ValueError:
            detail = (resp.text or "")[:200]
        raise AiError(
            502,
            "deepseek_http_%d" % resp.status_code,
            "DeepSeek 返回 HTTP %d%s" % (
                resp.status_code, ("：" + detail) if detail else ""
            ),
        )
    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise AiError(502, "deepseek_bad_response",
                      "DeepSeek 返回结构不完整")
    return content, data.get("usage") or {}


def _validate(text):
    raw = json.loads(_extract_json(text))
    return normalize_spec(raw)


def generate(prompt, name=None):
    """把自然语言变成规范化 spec；失败抛 AiError。"""
    if not config.DEEPSEEK_API_KEY:
        raise AiError(
            503,
            "deepseek_not_configured",
            "未配置 DeepSeek：设置 DEEPSEEK_API_KEY 后重启 app.py",
        )
    user = prompt.strip()
    if name:
        user += "\n\n拓扑名称请使用：%s" % name
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
    content, usage = _chat(messages)
    repaired = False
    try:
        spec = _validate(content)
    except (ValueError, SpecError) as first_error:
        repaired = True
        messages = messages + [
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": (
                    "上面的 JSON 无法通过校验：%s\n"
                    "请只输出修正后的 JSON 对象，不要输出任何解释。"
                    % first_error
                ),
            },
        ]
        content2, usage2 = _chat(messages)
        try:
            spec = _validate(content2)
        except (ValueError, SpecError) as second_error:
            raise AiError(
                422,
                "ai_invalid_topology",
                "模型两次输出的拓扑都不合法：%s" % second_error,
            )
        usage = usage2
    return {
        "ok": True,
        "source": "deepseek",
        "model": config.DEEPSEEK_MODEL,
        "repaired": repaired,
        "spec": spec,
        "usage": usage,
    }
