# -*- coding: utf-8 -*-
"""M5：端口统计差分、EWMA、链路映射、reserved、快照与历史 API。"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

import config
from ryu_app.stats import PortStatsCollector
from tests.fakes import (FakeDatapath, FakeReq, load_grid, make_app,
                         make_rest, resp_json)


class FakeClock(object):
    def __init__(self, start=100.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)


def reply(dpid, stats, clock=None):
    msg = SimpleNamespace(
        datapath=SimpleNamespace(id=dpid),
        body=[SimpleNamespace(port_no=port_no, rx_bytes=rx, tx_bytes=tx)
              for port_no, rx, tx in stats])
    return msg


class TestPortRates(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.stats = PortStatsCollector(
            clock=self.clock, wall_clock=lambda: 1763000000.0)

    def test_first_reply_is_baseline_zero(self):
        self.stats.handle_reply(reply(1, [(1, 1000, 2000)], self.clock))
        self.assertEqual(self.stats.rates, {})

    def test_second_reply_uses_delta_and_ewma(self):
        self.stats.handle_reply(reply(1, [(1, 1000, 2000)]))
        self.clock.advance(2.0)
        # Δrx=2000B, Δtx=3000B over 2s -> 8000/12000 bps；EWMA 从 0 起步
        self.stats.handle_reply(reply(1, [(1, 3000, 5000)]))
        rate = self.stats.rates[(1, 1)]
        self.assertAlmostEqual(rate["rx_bps"], 8000 * config.EWMA_ALPHA)
        self.assertAlmostEqual(rate["tx_bps"], 12000 * config.EWMA_ALPHA)

    def test_cumulative_growth_with_constant_rate_does_not_explode(self):
        self.stats.handle_reply(reply(1, [(1, 0, 0)]))
        for step in range(1, 6):
            self.clock.advance(2.0)
            self.stats.handle_reply(
                reply(1, [(1, step * 2000, step * 2000)]))
        rate = self.stats.rates[(1, 1)]
        self.assertLess(rate["rx_bps"], 9000)
        self.assertGreater(rate["rx_bps"], 7000)

    def test_ewma_decays_after_traffic_stops(self):
        self.stats.handle_reply(reply(1, [(1, 0, 0)]))
        self.clock.advance(2.0)
        self.stats.handle_reply(reply(1, [(1, 100000, 100000)]))
        first = self.stats.rates[(1, 1)]["rx_bps"]
        for _ in range(8):
            self.clock.advance(2.0)
            self.stats.handle_reply(reply(1, [(1, 100000, 100000)]))
        later = self.stats.rates[(1, 1)]["rx_bps"]
        self.assertGreater(first, 0)
        self.assertLess(later, first * 0.05)

    def test_counter_reset_is_clamped_to_zero(self):
        self.stats.handle_reply(reply(1, [(1, 100000, 100000)]))
        self.clock.advance(2.0)
        self.stats.handle_reply(reply(1, [(1, 500, 500)]))
        self.assertEqual(self.stats.rates[(1, 1)]["rx_bps"], 0.0)

    def test_request_stats_uses_async_port_stats_request(self):
        datapaths = {dpid: FakeDatapath(dpid) for dpid in (1, 2)}
        self.assertEqual(self.stats.request_stats(datapaths), 2)
        for datapath in datapaths.values():
            self.assertEqual(len(datapath.msgs), 1)
            msg = datapath.msgs[0]
            self.assertEqual(msg.kind, "port_stats_request")
            self.assertEqual(msg.port_no, 0xffffffff)


class TestLinkMapping(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.app.stats = PortStatsCollector(clock=FakeClock())
        self.app.stats.apply_graph(self.app.net_graph, self.app._stats_port)

    def _feed(self, dpid_port_bytes, advance=2.0):
        clock = self.app.stats.clock
        # 首轮基线
        self.app.stats.handle_reply(reply(
            1, [(port, 0, 0) for port, _rx, _tx in dpid_port_bytes]))
        clock.advance(advance)
        self.app.stats.handle_reply(reply(1, dpid_port_bytes))
        self.app.stats.apply_graph(self.app.net_graph, self.app._stats_port)

    def test_all_24_switch_links_and_4_host_links_mapped(self):
        self.assertEqual(len(self.app.stats.link_state), 28)
        self.assertEqual(len(self.app.stats.directed_bps), 56)
        self.assertIn(frozenset((1, 2)), self.app.stats.link_state)
        self.assertIn(frozenset(("h1", 1)), self.app.stats.link_state)

    def test_switch_tx_rate_becomes_forward_measured(self):
        port = self.app.link_port[(1, 2)]
        # 2s 内 +2,000,000 bytes = 8 Mbps；EWMA α=0.5 -> 4 Mbps
        self._feed([(port, 0, 2000000)])
        self.assertAlmostEqual(
            self.app.net_graph.link(1, 2).measured_mbps(1, 2), 4.0)
        self.assertAlmostEqual(
            self.app.stats.link_state[frozenset((1, 2))]["utilization"], 40.0)

    def test_host_link_uses_switch_rx_for_host_to_switch(self):
        port = self.app._port_for(1, "h1")
        self._feed([(port, 2000000, 0)])
        self.assertAlmostEqual(
            self.app.stats.directed_bps[("h1", 1)] / 1e6, 4.0)
        self.assertAlmostEqual(
            self.app.net_graph.link("h1", 1).measured_mbps("h1", 1), 4.0)

    def test_controller_reply_handler_updates_graph(self):
        port = self.app.link_port[(1, 2)]
        self.app.port_stats_reply_handler(
            SimpleNamespace(msg=reply(1, [(port, 0, 0)])))
        self.app.stats.clock.advance(2.0)
        self.app.port_stats_reply_handler(
            SimpleNamespace(msg=reply(1, [(port, 0, 2000000)])))
        self.assertAlmostEqual(
            self.app.net_graph.link(1, 2).measured_mbps(1, 2), 4.0)

    def test_unknown_port_is_skipped_without_crash(self):
        self.app.stats.handle_reply(reply(1, [(9999, 1000, 1000)]))
        self.app.stats.apply_graph(self.app.net_graph, self.app._stats_port)
        self.assertEqual(
            self.app.stats.directed_bps[(1, 2)], 0.0)

    def test_snapshot_contains_utilization_and_host_links(self):
        port = self.app.link_port[(1, 2)]
        self._feed([(port, 0, 2000000)])
        snap = self.app.snapshot_api()
        self.assertEqual(len(snap["links"]), 28)
        switch_links = [l for l in snap["links"] if l["type"] == "switch"]
        host_links = [l for l in snap["links"] if l["type"] == "host"]
        self.assertEqual(len(switch_links), 24)
        self.assertEqual(len(host_links), 4)
        for link in snap["links"]:
            self.assertIn("utilization", link)
            self.assertIn("rx_bps", link)
            self.assertIn("tx_bps", link)
            self.assertIn("capacity_mbps", link)
        self.assertGreater(snap["meta"]["max_utilization"], 0.0)
        self.assertGreater(snap["meta"]["avg_utilization"], 0.0)

    def test_compat_snapshot_also_exposes_utilization(self):
        port = self.app.link_port[(1, 2)]
        self._feed([(port, 0, 2000000)])
        snap = self.app.snapshot_compat()
        self.assertTrue(all("utilization" in link for link in snap["links"]))
        self.assertTrue(all("utilization" in link
                            for link in snap["host_links"]))
        self.assertEqual(len(snap["host_links"]), 4)


class TestReservedBandwidth(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.graph = self.app.net_graph

    def test_effective_is_max_of_measured_and_reserved(self):
        self.graph.add_reserved("h1", 1, 5.0)
        self.assertEqual(self.graph.effective_mbps("h1", 1), 5.0)
        self.graph.set_measured("h1", 1, 2.0)
        self.assertEqual(self.graph.effective_mbps("h1", 1), 5.0)
        self.graph.set_measured("h1", 1, 8.0)
        self.assertEqual(self.graph.effective_mbps("h1", 1), 8.0)
        self.graph.release_reserved("h1", 1, 5.0)
        self.assertEqual(self.graph.effective_mbps("h1", 1), 8.0)
        self.graph.set_measured("h1", 1, 0.0)
        self.assertEqual(self.graph.effective_mbps("h1", 1), 0.0)


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.stats = PortStatsCollector(
            clock=lambda: 0.0, wall_clock=lambda: 1763000000.0)
        self.stats.link_state = {
            frozenset((1, 2)): {"utilization": 40.0},
            frozenset((1, 5)): {"utilization": 20.0},
        }
        for index in range(3):
            self.stats.record("spf", index, ts=1763000000.0 + index * 2)

    def test_record_aliases(self):
        point = self.stats.history[-1]
        self.assertEqual(point["max_util"], 40.0)
        self.assertEqual(point["max_utilization"], 40.0)
        self.assertEqual(point["avg_util"], 30.0)
        self.assertEqual(point["avg_utilization"], 30.0)
        self.assertEqual(point["strategy"], "spf")
        self.assertEqual(point["active_flows"], 2)

    def test_history_limit_is_clamped(self):
        payload = self.stats.history_payload(2)
        self.assertEqual(payload["count"], 2)
        self.assertEqual(len(payload["samples"]), 2)
        self.assertEqual(self.stats.history_payload(0)["count"], 0)
        self.assertEqual(self.stats.history_payload(99999)["count"], 3)
        self.assertEqual(payload["interval_s"], config.STATS_INTERVAL_S)

    def test_current_payload(self):
        payload = self.stats.current_payload("custom", 7)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["strategy"], "custom")
        self.assertEqual(payload["active_flows"], 7)
        self.assertEqual(payload["max_utilization"], 40.0)


class TestMetricsAPI(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)
        self.app.stats.record("spf", 0, ts=1763000000.0)
        self.app.stats.record("spf", 1, ts=1763000002.0)

    def test_history_endpoint(self):
        status, body = resp_json(self.ctl.get_metrics_history(
            FakeReq(query="limit=1")))
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 1)
        self.assertIn("samples", body)
        self.assertIn("max_util", body["samples"][0])
        self.assertIn("strategy", body["samples"][0])

    def test_history_limit_zero_and_large(self):
        status, body = resp_json(self.ctl.get_metrics_history(
            FakeReq(query="limit=0")))
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 0)
        status, body = resp_json(self.ctl.get_metrics_history(
            FakeReq(query="limit=99999")))
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 2)

    def test_history_invalid_limit_400(self):
        status, body = resp_json(self.ctl.get_metrics_history(
            FakeReq(query="limit=abc")))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "invalid_parameter")

    def test_current_endpoint(self):
        status, body = resp_json(self.ctl.get_metrics_current(FakeReq()))
        self.assertEqual(status, 200)
        self.assertEqual(body["strategy"], "spf")
        self.assertEqual(body["active_flows"], 0)
        self.assertEqual(body["reserved_mbps_total"], 0.0)
        self.assertEqual(body["reserved_links"], 0)


if __name__ == "__main__":
    unittest.main()
