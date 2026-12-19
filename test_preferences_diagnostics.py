"""Offline preferences and sanitized diagnostics regression tests."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from preferences_model import PreferencesStore,defaults,validate,resolve_model,SHORTCUTS
from model_catalog import normalize_models
from transport_health import TransportHealth
from diagnostics_model import (Proc,parse_proc_stat,proc_sample,process_usage,sample_resources,
                               summarize_resources,workspace_check,token_usage,support_report)

class PreferencesTests(unittest.TestCase):
    def test_accessibility_preference_migration_and_validation(self):
        legacy={"version":1,"theme":"dark","shortcuts":{"reference":"<Control>k"}}
        p=validate(legacy)
        self.assertEqual(p["theme"],"dark");self.assertEqual(p["text_scale"],100)
        self.assertEqual(p["terminal_scale"],100);self.assertTrue(p["follow_responses"])
        self.assertFalse(p["reduce_motion"]);self.assertFalse(p["strong_focus"])
        self.assertEqual(p["shortcuts"]["palette"],"<Control><Shift>p")
        for key,value in (("text_scale",99),("terminal_scale",True),("follow_responses","yes"),("reduce_motion",1),("strong_focus",None)):
            with self.assertRaises(ValueError):validate({**legacy,key:value})
    def test_concurrent_agent_limit_migration_bounds_and_reload(self):
        legacy = {"version": 1, "theme": "dark"}
        self.assertEqual(validate(legacy)["agent_limit"], 4)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "preferences.json"
            path.write_text(json.dumps(legacy))
            store = PreferencesStore(path)
            prefs = store.load()
            for limit in (1, 5, 12, 100):
                store.save(dict(prefs, agent_limit=limit))
                saved = PreferencesStore(path).load()
                self.assertEqual(saved, dict(prefs, agent_limit=limit))
            for invalid in (True, False, 0, -1, 101, None, 4.0, "8"):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    store.save(dict(prefs, agent_limit=invalid))
            self.assertEqual(PreferencesStore(path).load(), saved)
            self.assertEqual(store.save(defaults())["agent_limit"], 4)

    def test_private_atomic_and_conflicting_writes(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"preferences.json";a=PreferencesStore(path);b=PreferencesStore(path)
            self.assertEqual(a.load(),defaults());b.load()
            p=defaults();p["theme"]="dark";p["auto_connect"]=False
            self.assertEqual(a.save(p),p)
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            with self.assertRaises(ValueError):b.save(defaults())
            self.assertEqual(PreferencesStore(path).load(),p)
    def test_corrupt_preserved_until_explicit_reset(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"preferences.json";path.write_text("{broken")
            a=PreferencesStore(path)
            with self.assertRaises(ValueError):a.load()
            self.assertEqual(path.read_text(),"{broken")
            a.save(defaults());self.assertEqual(a.load(),defaults())
    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"target";target.write_text("untouched")
            path=Path(d)/"preferences.json";path.symlink_to(target)
            a=PreferencesStore(path)
            with self.assertRaises(OSError):a.load()
            with self.assertRaises(OSError):a.save(defaults())
            self.assertEqual(target.read_text(),"untouched")
    def test_no_permission_or_secret_fields(self):
        p=validate({**defaults(),"sandbox":"danger-full-access","approval":"never","token":"fixture-secret"})
        self.assertEqual(p,defaults())
        for change in ({"theme":"invalid"},{"scrollback":2},{"auto_connect":"yes"},
                       {"effort_mode":"specific","effort_id":"high"},{"shortcuts":{"reference":"<Control>Return"}}):
            with self.assertRaises(ValueError):validate({**defaults(),**change})
        all_keys=[x for _,choices in SHORTCUTS.values() for x in choices]
        self.assertEqual(len(all_keys),len(set(all_keys)))
    def test_catalog_default_and_fallback(self):
        m=normalize_models([{"model":"m","isDefault":True,"defaultReasoningEffort":"medium",
                            "supportedReasoningEfforts":[{"reasoningEffort":"medium"},{"reasoningEffort":"high"}]}])
        self.assertEqual(resolve_model(defaults(),m),("m","medium",""))
        specific=validate({**defaults(),"model_mode":"specific","model_id":"m","effort_mode":"specific","effort_id":"high"})
        self.assertEqual(resolve_model(specific,m),("m","high",""))
        self.assertEqual(resolve_model({**specific,"effort_id":"gone"},m)[:2],("m","medium"))
        self.assertEqual(resolve_model({**specific,"model_id":"gone"},m)[:2],("m","medium"))
        self.assertEqual(resolve_model(specific,[])[:2],(None,None))
        self.assertEqual(resolve_model({**defaults(),"model_mode":"inherit"},m)[:2],(None,None))

class DiagnosticsTests(unittest.TestCase):
    def test_transport_metrics(self):
        now=[0.0];h=TransportHealth(lambda:now[0])
        h.request(1);now[0]=.125;h.response(1);h.request(2);h.response(2,True)
        h.request(3);h.delivery_failed(3);h.request(4);h.timeout(4);h.response(4)
        s=h.snapshot()
        self.assertEqual([s[k] for k in ("sent","ok","errors","delivery_errors","timeouts","late","pending")],[4,1,1,1,1,1,0])
        self.assertEqual(s["last_latency_ms"],0)
    def test_proc_identity_and_cpu(self):
        fields=["0"]*23;fields[0]="S";fields[11]="10";fields[12]="20";fields[19]="123";fields[21]="4"
        self.assertEqual(parse_proc_stat("9 (weird ) name) "+" ".join(fields),4096),Proc(9,123,30,16384))
        old={9:Proc(9,123,30,16384)};new={9:Proc(9,123,80,24576)}
        self.assertEqual(process_usage(old,new,2,100),dict(rss=24576,cpu=25.0,count=1,partial=False))
        reused=process_usage(old,{9:Proc(9,456,800,4096)},2,100)
        self.assertIsNone(reused["cpu"]);self.assertTrue(reused["partial"])
        self.assertIsNotNone(proc_sample(os.getpid()))
    def test_live_local_resource_sample(self):
        with tempfile.TemporaryDirectory() as d:
            sample=sample_resources(os.getpid(),None,d,d)
            r=summarize_resources(None,sample)
            self.assertGreater(r["ui"]["rss"],0);self.assertGreater(r["total"],0);self.assertGreater(r["data_free"],0)
            self.assertEqual(r["rpc"]["count"],0)
    def test_workspace_no_writes(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);subprocess.run(["git","init","-q",d],check=True)
            (p/"fixture").write_text("untouched")
            before={str(f.relative_to(p)):f.stat().st_mtime_ns for f in p.rglob("*") if f.is_file()}
            info=workspace_check(d)
            after={str(f.relative_to(p)):f.stat().st_mtime_ns for f in p.rglob("*") if f.is_file()}
            self.assertEqual(before,after);self.assertEqual(info["git"],"Repository root")
            self.assertEqual(info["dirty"],1)
    def test_tokens_and_report_allowlist(self):
        usage=token_usage({"tokenUsage":{"total":{"totalTokens":42,"inputTokens":32,"outputTokens":10,"secret":"fixture-secret"},"modelContextWindow":100}})
        self.assertEqual(usage,dict(totalTokens=42,inputTokens=32,outputTokens=10,contextWindow=100))
        self.assertIsNone(token_usage({"tokenUsage":{"total":{"totalTokens":True}}}))
        report=support_report("0.7.0",{"Python":"3.12.0","GTK":"fixture-secret"},
             {"Codex CLI":"1.2.3","auth":"fixture-secret","account":"fixture-secret"},
             {"selected":True,"git":"Repository root","branch":"fixture-secret","path":"/fixture-secret","dirty":2},
             {"state":"Connected","phase":"idle","pending":1,"active_agents":0,"stats":{"sent":4,"id":"fixture-secret"}},
             {"ui":{"rss":1000,"cpu":1.2,"pid":"fixture-secret"}},usage)
        self.assertNotIn("fixture-secret",report);self.assertIn("42",report);self.assertIn("Connected",report)

if __name__=="__main__":unittest.main()
