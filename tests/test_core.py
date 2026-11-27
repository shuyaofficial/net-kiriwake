"""標準ライブラリの unittest だけ。python3 -m unittest discover -s tests"""
import json
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kiriwake import engine, judge, loader, model  # noqa: E402
from kiriwake.cli import DEMO_SYMPTOM, SAMPLE  # noqa: E402


class Core(unittest.TestCase):
    def test_reads_all_formats(self):
        kinds = loader.summary(loader.load_folder(str(SAMPLE)))
        for k in ("csv", "xlsx", "markdown", "config"):
            self.assertIn(k, kinds)

    def test_norm_if(self):
        self.assertEqual(model.norm_if("E0/3 (eth3)"), "e0/3")
        self.assertEqual(model.norm_if("eth5 (E1/1)"), "e1/1")
        self.assertEqual(model.norm_if("GigabitEthernet1/0/3"), "gi1/0/3")
        self.assertEqual(model.norm_if("VLAN10 SVI"), "vlan10")

    def test_demo_finds_planted_fault_first(self):
        res = engine.analyze(str(SAMPLE), DEMO_SYMPTOM, judge="off")
        top = res["candidates"][0]
        self.assertEqual((top["device"], top["ifname"], top["layer"]), ("srv-sw01", "gi1/0/3", 2))

    def test_api_mode_refuses_without_consent(self):
        res = engine.analyze(str(SAMPLE), DEMO_SYMPTOM, judge="jev", allow_send=False)
        self.assertFalse(res["judge"]["used"])
        self.assertFalse(res["judge"]["privacy"]["sends_out"])

    def test_masking_hides_names_and_ips(self):
        res = engine.analyze(str(SAMPLE), DEMO_SYMPTOM, judge="off")
        names = res["inventory"]["mask_names"]
        state, qs, _ = judge.build_state(res, names, mask=True)
        blob = json.dumps([state, qs], ensure_ascii=False)
        for secret in ("srv-sw01", "pc-101", "10.30.20.10", "fs01", "core-sw01", "営業部"):
            self.assertNotIn(secret, blob)

    def test_privacy_local_is_not_sending(self):
        self.assertFalse(judge.privacy_info("local")["sends_out"])
        self.assertTrue(judge.privacy_info("jev")["sends_out"])

    def test_local_mode_refuses_remote_ollama(self):
        old = judge.OLLAMA
        try:
            judge.OLLAMA = "http://192.0.2.1:11434"
            res = engine.analyze(str(SAMPLE), DEMO_SYMPTOM, judge="local")
            self.assertFalse(res["judge"]["used"])
            self.assertFalse(res["judge"]["privacy"]["sends_out"])
            with self.assertRaises(ValueError):
                judge.call("local", {}, {})
        finally:
            judge.OLLAMA = old

    def _copy_sample(self, with_configs=True):
        d = Path(tempfile.mkdtemp())
        shutil.copytree(SAMPLE, d / "s", ignore=None if with_configs else shutil.ignore_patterns("configs"))
        return d / "s"

    def test_group_failure_checks_common_upstream_first(self):
        folder = self._copy_sample(with_configs=False)
        res = engine.analyze(str(folder), "営業部の pc-101 と pc-102 が、どこにもつながらない。GW 10.30.10.254 にも ping が通らない。", judge="off")
        self.assertEqual(res["group"], ["pc-101", "pc-102"])
        top2 = [(c["device"], c["ifname"]) for c in res["candidates"][:2]]
        self.assertNotIn(("floor-sw01", "gi1/0/5"), top2)
        self.assertNotIn(("floor-sw01", "gi1/0/6"), top2)
        self.assertTrue(any("共通" in c["title"] or "GW" in c["title"] for c in res["candidates"][:1]))
        self.assertFalse(any("同じ VLAN のほかの端末" in q["text"] for q in res["questions"]))

    def test_from_to_is_not_a_group(self):
        folder = self._copy_sample(with_configs=False)
        res = engine.analyze(str(folder), "pc-101 から pc-102 に ping が通らない。", judge="off")
        self.assertEqual(res["group"], [])

    def test_svi_shutdown_is_layer3_with_svi_commands(self):
        folder = self._copy_sample()
        cfg = folder / "configs" / "core-sw01.txt"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace(" ip address 10.30.20.254 255.255.255.0\n", " ip address 10.30.20.254 255.255.255.0\n shutdown\n"), encoding="utf-8")
        res = engine.analyze(str(folder), "pc-101 から fs01 (10.30.20.10) に届かない。pc-101 から GW 10.30.10.254 には ping が通る。", judge="off")
        svi = [c for c in res["candidates"] if c["ifname"] == "vlan20" and c["kind"] == "fact"]
        self.assertTrue(svi)
        self.assertEqual(svi[0]["layer"], 3)
        self.assertIn("show interfaces vlan 20", svi[0]["commands"])
        self.assertIn("show ip interface brief | include Vlan20", svi[0]["commands"])
        self.assertFalse(any("status" in c for c in svi[0]["commands"]))

    EXT = ROOT / "eval" / "external" / "outside-1"

    def test_mode_from_vlan_cell_makes_design_fact(self):
        # 表にモードの列が無く、VLAN の欄が "10" / "trunk(10・99)" の形（外からの試し T1）
        res = engine.analyze(str(self.EXT / "T1"), "総務のプリンタ prn-01 に印刷できない。同じフロアの総務の PC は普通に使えている。", judge="off")
        top = res["candidates"][0]
        self.assertEqual((top["device"], top["ifname"], top["basis"]), ("tky-ac-01", "gi0/4", "事実"))

    def test_config_mismatch_ranks_first_without_scope(self):
        # 症状から範囲を決められなくても、トランクの両端の食い違いを1位に出す（T2）
        res = engine.analyze(str(self.EXT / "T2"), "2階の開発部の PC が全部つながらない。1階の総務は平気。", judge="off")
        top = res["candidates"][0]
        self.assertEqual((top["device"], top["ifname"], top["kind"]), ("tky-l3-01", "gi0/2", "fact"))

    def test_gw_ip_anchors_vlan_path(self):
        # 症状の GW の IP → その SVI → VLAN を通す機器、とたどる（T3）
        res = engine.analyze(str(self.EXT / "T3"), "1階の総務の PC が全部、GW 10.8.10.254 にも ping が通らない。", judge="off")
        self.assertIn("tky-ac-01", res["path"])
        self.assertEqual((res["candidates"][0]["device"], res["candidates"][0]["ifname"]), ("tky-ac-01", "gi0/24"))

    def test_missing_default_route_uses_design_sentence(self):
        res = engine.analyze(str(self.EXT / "T5"), "社内どうしは通るが、全員インターネットに出られない。", judge="off")
        top = res["candidates"][0]
        self.assertEqual((top["device"], top["layer"]), ("tky-l3-01", 3))
        self.assertIn("fw-01", top["why"])
        self.assertTrue(any(e.startswith("アドレス一覧.md") for e in top["evidence"]))

    def test_never_returns_empty(self):
        folder = self._copy_sample()
        res = engine.analyze(str(folder), "なんか調子が悪い", judge="off")
        self.assertTrue(res["candidates"])
        self.assertIn(res["candidates"][0]["basis"], ("推測", "質問", "事実"))

    EXT2 = ROOT / "eval" / "external" / "outside-2"

    def test_column_roles_from_synonyms(self):
        from kiriwake import columns
        roles, kind, _ = columns.infer(["スイッチ", "インターフェース", "つなぐ相手", "種別", "VLAN"],
                                       [["osk-acc-a", "Fa0/1", "eigyo-pc-01", "アクセス", "110"]], set())
        self.assertEqual(kind, "port")
        self.assertEqual({r: i for r, i in roles.items() if r in ("device", "ifname", "peer", "mode", "vlan")},
                         {"device": 0, "ifname": 1, "peer": 2, "mode": 3, "vlan": 4})
        roles, kind, _ = columns.infer(["名前", "VLAN ID", "ネットワーク", "デフォルトGW"], [["経理", "120", "172.20.120.0/24", "172.20.120.1"]], set())
        self.assertEqual(kind, "segment")

    def test_reading_report_and_warning(self):
        res = engine.analyze(str(self.EXT2 / "U4"), "keiri-pc-03 だけつながらない。", judge="off")
        kinds = {t["kind"] for t in res["reading"]["tables"] if t["read"]}
        self.assertTrue({"port", "segment", "host"} <= kinds)
        self.assertEqual(res["reading"]["warning"], "")
        d = Path(tempfile.mkdtemp())
        (d / "t.md").write_text("| 列A | 列B |\n|---|---|\n| あ | い |\n", encoding="utf-8")
        res = engine.analyze(str(d), "pc-a1 がつながらない", judge="off")
        self.assertIn("読めませんでした", res["reading"]["warning"])

    def test_negated_clause_is_not_in_scope(self):
        res = engine.analyze(str(self.EXT2 / "U4"), "eigyo-pc-01 と eigyo-pc-02 がどちらも、GW にも届かない。経理は平気。", judge="off")
        self.assertNotIn(120, res["symptom"]["vlans"])
        self.assertEqual(res["group"], ["eigyo-pc-01", "eigyo-pc-02"])

    def test_description_gives_host_location_without_design(self):
        res = engine.analyze(str(self.EXT2 / "U3"), "keiri-pc-03 だけつながらない。keiri-pc-04 は平気。", judge="off")
        top = res["candidates"][0]
        self.assertEqual((top["device"], top["ifname"], top["basis"]), ("osk-acc-b", "fa0/3", "事実"))

    def test_missing_route_to_destination(self):
        sym = "eigyo-pc-01 から会計サーバ 172.20.200.10 に届かない。GW 172.20.110.1 には ping が通る。"
        bad = engine.analyze(str(self.EXT2 / "U5"), sym, judge="off")["candidates"][0]
        self.assertEqual((bad["device"], bad["basis"]), ("osk-dist-01", "事実"))
        self.assertTrue(any(e.startswith("設計メモ.md") for e in bad["evidence"]))
        ok = engine.analyze(str(self.EXT2 / "base"), sym, judge="off")["candidates"][0]
        self.assertEqual(ok["basis"], "推測")   # 経路がある資料では「経路が無い」を事実にしない

    def test_role_override_is_remembered(self):
        d = Path(tempfile.mkdtemp())
        (d / "t.md").write_text("| 列A | 列B | 列C |\n|---|---|---|\n| sw-01 | 01 | pc-a1 |\n| sw-01 | 02 | pc-a2 |\n", encoding="utf-8")
        old = engine.ROLES_DIR
        try:
            engine.ROLES_DIR = d / "cache"
            engine.save_role_override(str(d), "t.md:1", {"device": "列A", "ifname": "列B", "peer": "列C"})
            res = engine.analyze(str(d), "pc-a1 がつながらない", judge="off")
            self.assertIn("pc-a1", res["inventory"]["hosts"])
        finally:
            engine.ROLES_DIR = old

    def test_mcp_roundtrip(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "triage_network_issue",
                 "arguments": {"symptom": DEMO_SYMPTOM, "docs_folder": str(SAMPLE)}}}]
        out = subprocess.run([sys.executable, "-m", "kiriwake.cli", "mcp"], input="\n".join(json.dumps(m) for m in msgs),
                             capture_output=True, text=True, cwd=str(ROOT), timeout=60).stdout.strip().splitlines()
        replies = [json.loads(x) for x in out]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertIn("srv-sw01", replies[2]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
