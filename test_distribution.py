"""Package tests use disposable roots and no live application data."""
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import unittest.mock
from release_info import VERSION,APP_ID,ICON_NAME
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("workbench_packager",ROOT/"packaging/build_release.py")
builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)

class FindingsRegisterTests(unittest.TestCase):
    def setUp(self):
        self.scratch=tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root=Path(self.scratch.name)
        (self.root/"packaging").mkdir()
        self.script=self.root/"packaging/findings.py"
        shutil.copy(ROOT/"packaging/findings.py",self.script)
        shutil.copy(ROOT/"private_state.py",self.root)
        shutil.copy(ROOT/".gitignore",self.root)
        self.book=self.root/"FINDINGS_REGISTER.md"
        self.book.write_text("# Test register\n")
        self.folder=self.root/".workbench-findings"
        self.call("init")

    def call(self,*args,data=None,code=0):
        import json
        result=subprocess.run([sys.executable,"-IB",str(self.script),*args],
                              input=json.dumps(data),text=True,capture_output=True,cwd=self.root)
        self.assertEqual(result.returncode,code,result.stdout+result.stderr)
        return result.stdout

    def finding(self,title="Example",severity="high",source="exploratory"):
        return dict(role="reviewer",state="reproduced",build="1111111",title=title,severity=severity,
                    rule="G01",source=source,repro="Fixture",expected="Locked",actual="Released",
                    control="Held",evidence="Fixture control",next="Developer investigates")

    def update(self,state,role="reviewer",build="2222222",code=0,**extra):
        data=dict(role=role,build=build,state=state,evidence="Fixture result",next="Next action",**extra)
        return self.call("update","D09",data=data,code=code)

    def test_block_until_independent_verification_and_exact_closure(self):
        import json
        self.call("add",data=self.finding())
        self.call("add",data=self.finding(),code=2)
        self.call("check",code=1)
        self.update("investigated","developer")
        self.update("fixed","developer")
        self.call("check",code=1)
        self.update("verified","developer",code=2)
        self.update("closed",code=2)
        self.update("verified")
        self.update("closed",build="3333333",code=2)
        self.call("check",code=1)
        self.update("closed")
        self.call("check")
        self.update("reopened")
        self.assertIn("D09",self.call("check",code=1))
        rows=json.loads(self.call("show","D09"))
        self.assertEqual([e["state"] for e in rows],["reproduced","investigated","fixed","verified","closed","reopened"])

    def test_exploration_and_required_failures_are_distinct(self):
        for severity in ("medium","low","improvement"):
            self.call("add",data=self.finding(severity,severity))
        self.call("check")
        self.update("reclassified",severity="critical",source="exploratory")
        self.update("note","developer")
        self.call("check",code=1)
        self.update("dismissed","developer",code=2)
        self.update("dismissed")
        self.call("check")
        self.call("add",data=self.finding("Gate","medium","acceptance"))
        self.assertIn("D12",self.call("check",code=1))
        self.book.write_text("| D09 | fixture |\n| D13 | missing |\n")
        self.call("check",code=2)
        self.assertIn("D14",self.call("add",data=self.finding("New","low")))
        self.call("check",code=2)

    def test_private_register_integrity_and_git_isolation(self):
        subprocess.run(["git","init","-q"],cwd=self.root,check=True)
        self.call("add",data=self.finding())
        record=self.folder/"D09.json"
        self.assertEqual(record.stat().st_mode&0o777,0o600)
        self.assertEqual(self.folder.stat().st_mode&0o777,0o700)
        subprocess.run(["git","check-ignore","-q",str(record)],cwd=self.root,check=True)
        self.call("init")
        self.assertIn("D09",self.call("list"))
        record.write_text("invalid")
        self.call("check",code=2)
        self.call("add",data=self.finding("New"),code=2)
        self.assertEqual(record.read_text(),"invalid")
        record.unlink()
        record.symlink_to(self.script)
        self.call("check",code=2)
        record.unlink()
        self.folder.rmdir()
        self.call("check",code=2)
        self.assertFalse(self.folder.exists())


class RecoveryCoverageTests(unittest.TestCase):
    def test_approval_cases_require_both_supervisors_and_click_evidence(self):
        spec=importlib.util.spec_from_file_location("approval_checks",ROOT/"packaging/check_approvals.py")
        runner=importlib.util.module_from_spec(spec)
        with unittest.mock.patch.object(sys,"path",list(sys.path)):
            spec.loader.exec_module(runner)
        self.assertEqual({k:len(v) for k,v in runner.REQUIRED.items()},{"D10":40,"D13":36})
        cases={}
        for key,names in runner.REQUIRED.items():
            for name in names:
                seen=dict(initial=True,eligible=False,replaced=True,stale_sent=False,accepted=False,replies=0)
                if key=="D10":seen["blocked"]=True
                cases[name]=dict(passed=True,observed=seen)
        self.assertTrue(runner.report(VERSION,cases)["passed"])
        key="D13 agents unlinked repeat directory"
        cases[key]["passed"]=False
        self.assertFalse(runner.report(VERSION,cases)["passed"])
        del cases[key]["observed"]["stale_sent"]
        with self.assertRaises(ValueError):runner.report(VERSION,cases)
        cases["substitution"]=cases.pop(key)
        with self.assertRaises(ValueError):runner.report(VERSION,cases)

    def test_independent_recovery_cases_preserve_exact_boundaries(self):
        spec=importlib.util.spec_from_file_location("extra_comparison",ROOT/"packaging/check_recovery.py")
        runner=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        cases={name:dict(passed=True,observed={"control":True})
               for names in runner.REQUIRED.values() for name in names}
        result=runner.report(VERSION,cases)
        self.assertEqual(result["total"],38)
        self.assertEqual({key:row["total"] for key,row in result["groups"].items()},
                         {"D09":20,"D10":12,"D11":3,"D12":3})
        self.assertTrue(result["passed"] and result["complete"])
        cases["D11 13 newer"]["passed"]=False
        self.assertFalse(runner.report(VERSION,cases)["passed"])
        cases["replacement"]=cases.pop("D11 13 newer")
        with self.assertRaises(ValueError):runner.report(VERSION,cases)

    def test_recovery_register_and_required_comparison_cases(self):
        spec=importlib.util.spec_from_file_location("recovery_comparison",ROOT/"packaging/compare_releases.py")
        runner=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        register=(ROOT/"RECOVERY_GUARANTEES.md").read_text()
        rules,rest=register.split("## Defect register",1)
        defects,matrix=rest.split("## Verification matrix",1)
        cases={}
        for key,(_,names) in runner.GUARANTEES.items():
            self.assertIn(f"| {key} |",rules)
            self.assertIn(f"| {key} |",defects)
            self.assertIn(f"| {key} | {len(names)} |",matrix)
            for name in names:
                cases[name]=dict(baseline_passed=False,candidate_passed=True)
        report=runner.verification_matrix(cases)
        self.assertGreaterEqual(len(report),7)
        self.assertGreaterEqual(len(cases),48)
        self.assertEqual(sum(row["candidate"] for row in report.values()),len(cases))
        case=cases.pop("Foreground Stop 2049 unlinked lost reply")
        with self.assertRaises(ValueError):runner.verification_matrix(cases)
        cases["Foreground Stop replacement"]=case
        with self.assertRaises(ValueError):runner.verification_matrix(cases)


@unittest.skipUnless(shutil.which("dpkg-deb"),"dpkg-deb unavailable")
class DistributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix="workbench-distribution-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root=Path(cls.temp.name)
        cls.first=builder.build(cls.root/"first");cls.second=builder.build(cls.root/"second")
        cls.deb=cls.first/f"codex-workbench_{VERSION}_all.deb"
        cls.source=cls.first/f"codex-workbench-{VERSION}.tar.gz"
        cls.extracted=cls.root/"extracted";cls.control=cls.root/"control"
        subprocess.run(["dpkg-deb","-x",str(cls.deb),str(cls.extracted)],check=True)
        subprocess.run(["dpkg-deb","-e",str(cls.deb),str(cls.control)],check=True)
    def test_reproducible_assets(self):
        for name in (self.deb.name,self.source.name,"SHA256SUMS"):
            self.assertEqual((self.first/name).read_bytes(),(self.second/name).read_bytes(),name)
        lines=(self.first/"SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(lines),2)
        for line in lines:
            expected,name=line.split("  ")
            self.assertEqual(hashlib.sha256((self.first/name).read_bytes()).hexdigest(),expected)
    def test_package_payload(self):
        info=(self.control/"control").read_text()
        self.assertIn("Version: "+VERSION,info);self.assertIn("Architecture: all",info)
        for dep in ("python3-gi","gir1.2-gtk-4.0","gir1.2-adw-1","gir1.2-vte-3.91","python3-markdown-it","python3-pygments","git"):
            self.assertIn(dep,info)
        self.assertEqual({p.name for p in self.control.iterdir()},{"control","md5sums"})
        installed=self.extracted/"usr/lib/codex-workbench"
        self.assertEqual({p.name for p in installed.glob("*.py")},set(builder.MODULES))
        for relative in ("usr/share/applications/"+APP_ID+".desktop","usr/share/metainfo/"+APP_ID+".metainfo.xml","usr/share/icons/hicolor/scalable/apps/codex-workbench.svg","usr/share/doc/codex-workbench/LICENSE"):
            self.assertTrue((self.extracted/relative).is_file())
        self.assertEqual((self.extracted/"usr/share/doc/codex-workbench/ROADMAP.md").read_bytes(),(ROOT/"ROADMAP.md").read_bytes())
        self.assertEqual((self.extracted/"usr/share/doc/codex-workbench/EVENT_REPLAY.md").read_bytes(),(ROOT/"EVENT_REPLAY.md").read_bytes())
        self.assertTrue({"event_replay.py","event_trace.py","live_events.py","replay_policy.py"}<=set(builder.MODULES))
        self.assertFalse(any(self.extracted.rglob("workbench-events-*.json")))
        self.assertFalse((self.extracted/"home").exists())
        self.assertFalse(any(p.name.startswith(".") for p in self.extracted.rglob("*")))
    def test_debian_changelog_matches_current_release(self):
        import gzip
        content=gzip.decompress((self.extracted/"usr/share/doc/codex-workbench/changelog.gz").read_bytes()).decode()
        self.assertTrue(content.startswith(f"codex-workbench ({VERSION})"))
        import re
        changes=(ROOT/"CHANGELOG.md").read_text().split("## "+VERSION+" — ",1)[1].split("\n## ",1)[0]
        bullets=[line[2:] for line in changes.splitlines() if line.startswith("- ")]
        normalized=re.sub(r"\s+"," ",content)
        self.assertTrue(bullets)
        for bullet in bullets:self.assertIn(bullet,normalized)
        if VERSION!="1.0.0":self.assertNotIn("First native package release",content)

    def test_source_allowlist(self):
        with tarfile.open(self.source,"r:gz") as archive:
            members=archive.getmembers()
            self.assertTrue(all(m.isfile() and m.uid==0 and m.gid==0 for m in members))
            names={m.name.split("/",1)[1] for m in members};self.assertEqual(names,set(builder.SOURCE))
            self.assertTrue({"AGENTS.md","FINDINGS_REGISTER.md","packaging/findings.py",
                             "RECOVERY_GUARANTEES.md","test_launch_boundaries.py","test_evidence_retention.py","test_file_revisions.py",
                             "packaging/compare_releases.py",
                             "packaging/compare_agent_recovery.py","packaging/check_recovery.py","packaging/check_approvals.py"}<=names)
            self.assertFalse(any(".workbench-findings" in name or name.startswith("reviews/") for name in names))
            self.assertTrue(all("__pycache__" not in name and not name.endswith(".key") and ".git/" not in name for name in names))
    def test_launcher_without_display_or_state(self):
        home=self.root/"fresh-home";home.mkdir()
        env={**os.environ,"HOME":str(home),"XDG_DATA_HOME":str(home/"data"),"DISPLAY":"","WAYLAND_DISPLAY":"","PYTHONPATH":str(self.root/"not-trusted")}
        launcher=self.extracted/"usr/bin/codex-workbench"
        result=subprocess.run([str(launcher),"--version"],env=env,check=True,text=True,capture_output=True)
        self.assertEqual(result.stdout.strip(),"Codex Workbench "+VERSION);self.assertEqual(list(home.iterdir()),[])
        bad=subprocess.run([str(launcher),"--unknown"],env=env,text=True,capture_output=True)
        self.assertEqual(bad.returncode,2);self.assertEqual(list(home.iterdir()),[])
    def test_rebuild_from_source_archive(self):
        destination=self.root/"source-tree";destination.mkdir()
        with tarfile.open(self.source,"r:gz") as archive:
            archive.extractall(destination,filter="data")
        source=destination/("codex-workbench-"+VERSION)
        output=self.root/"source-rebuild"
        subprocess.run([sys.executable,str(source/"packaging/build_release.py"),"--output",str(output)],check=True,capture_output=True)
        for name in (self.deb.name,self.source.name,"SHA256SUMS"):
            self.assertEqual((output/name).read_bytes(),(self.first/name).read_bytes())
    @unittest.skipUnless(shutil.which("dpkg"),"dpkg unavailable")
    def test_isolated_dpkg_reinstall_remove(self):
        root=self.root/"dpkg-root";root.mkdir()
        database=root/"var/lib/dpkg";database.mkdir(parents=True);(database/"status").touch()
        data=root/"home/fixture/.local/share/codex-workbench";data.mkdir(parents=True)
        (data/"sentinel").write_text("preserve")
        command=["dpkg","--force-not-root","--root="+str(root),"--admindir="+str(database),"--log="+str(self.root/"dpkg.log")]
        for _ in range(2):
            subprocess.run(command+["--unpack",str(self.deb)],check=True,capture_output=True,timeout=15)
            self.assertTrue((root/"usr/bin/codex-workbench").is_file())
            self.assertEqual((data/"sentinel").read_text(),"preserve")
        subprocess.run(command+["--remove","codex-workbench"],check=True,capture_output=True,timeout=15)
        self.assertFalse((root/"usr/bin/codex-workbench").exists())
        self.assertEqual((data/"sentinel").read_text(),"preserve")
    @unittest.skipUnless(shutil.which("gtk-update-icon-cache") or shutil.which("gtk4-update-icon-cache"),"GTK icon cache tool unavailable")
    def test_source_icon_cache_migration_and_repair(self):
        # A stale cache can report a missing icon as present and shadow the
        # system package even after the user-local SVG has been deleted.
        home=self.root/"icon-migration"
        data=home/"data"
        theme=data/"icons/hicolor"
        icon=theme/"scalable/apps"/(ICON_NAME+".svg")
        cache=theme/"icon-theme.cache"
        other=icon.with_name("other-app.svg")
        other.parent.mkdir(parents=True)
        other.write_bytes((ROOT/"assets"/icon.name).read_bytes())
        env={**os.environ,"HOME":str(home),"XDG_DATA_HOME":str(data)}
        def launcher(*args):
            subprocess.run([sys.executable,str(ROOT/"install_launcher.py"),*args],env=env,check=True,capture_output=True)
        for already_removed in (False,True):
            with self.subTest(already_removed=already_removed):
                launcher()
                self.assertIn(ICON_NAME.encode(),cache.read_bytes())
                if already_removed:
                    icon.unlink()
                    (data/"applications"/(APP_ID+".desktop")).unlink()
                launcher("--remove")
                self.assertFalse(icon.exists())
                self.assertNotIn(ICON_NAME.encode(),cache.read_bytes())
                self.assertIn(b"other-app",cache.read_bytes())
                self.assertTrue(other.is_file())
        share=self.extracted/"usr/share"
        desktop=share/"applications"/(APP_ID+".desktop")
        self.assertIn("Icon="+ICON_NAME,desktop.read_text().splitlines())
        packaged=share/"icons/hicolor/scalable/apps"/icon.name
        self.assertEqual(packaged.read_bytes(),(ROOT/"assets"/icon.name).read_bytes())

    def test_source_launcher_migration(self):
        home=self.root/"migration-home";home.mkdir()
        data=home/"data";state=data/"codex-workbench";state.mkdir(parents=True)
        (state/"sentinel").write_text("preserve")
        env={**os.environ,"HOME":str(home),"XDG_DATA_HOME":str(data)}
        command=[sys.executable,str(ROOT/"install_launcher.py")]
        subprocess.run(command,env=env,check=True,capture_output=True)
        entry=data/"applications"/(APP_ID+".desktop")
        self.assertIn(str(ROOT/"workbench.py"),entry.read_text())
        subprocess.run(command+["--remove"],env=env,check=True,capture_output=True)
        self.assertFalse(entry.exists());self.assertEqual((state/"sentinel").read_text(),"preserve")
        entry.write_text("[Desktop Entry]\nExec=/usr/bin/other\n")
        refused=subprocess.run(command+["--remove"],env=env,capture_output=True)
        self.assertNotEqual(refused.returncode,0);self.assertTrue(entry.exists())

if __name__=="__main__":unittest.main()
