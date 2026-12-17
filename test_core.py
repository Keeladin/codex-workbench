"""Offline tests; no live Codex login, tool calls, network or model usage."""
import json
import os
from pathlib import Path
import queue
import tempfile
import unittest
from backend import Rpc
from catalog import parse_help

class CoreTests(unittest.TestCase):
    def test_parse_help(self):
        entries, children = parse_help(
            "Commands:\n  resume  Continue session\n  exec    Run task\n"
            "Options:\n  -m, --model <MODEL>  Select model\n  --help  Print help\n", "codex")
        self.assertEqual(children, ["resume", "exec"])
        self.assertTrue(any(x[0] == "codex --model <MODEL>" for x in entries))
        self.assertEqual(len(entries), 4)

    def test_rpc_transport(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-codex"
            fake.write_text("""#!/usr/bin/env python3
import json,sys
for line in sys.stdin:
    x=json.loads(line)
    if 'id' in x:
        print(json.dumps({'id':x['id'],'result':{'method':x['method']}}),flush=True)
""")
            fake.chmod(0o700)
            messages=queue.Queue()
            rpc=Rpc(str(fake),messages.put,lambda: None,directory)
            try:
                ident=rpc.request("initialize", {"clientInfo":{"name":"test","version":"0.1"}})
                self.assertEqual(messages.get(timeout=3),{"id":ident,"result":{"method":"initialize"}})
                rpc.notify("initialized")
                ident=rpc.request("thread/list", {"limit":5})
                self.assertEqual(messages.get(timeout=3)["id"],ident)
            finally:
                rpc.close()
                rpc.proc.stdin.close()
                rpc.proc.stdout.close()

class ModelCatalogTests(unittest.TestCase):
    def test_catalog_and_effort_validation(self):
        from model_catalog import normalize_models,preferred_model,selected_options
        entries=[
            {"model":"alpha","displayName":"Alpha","isDefault":True,
             "defaultReasoningEffort":"medium",
             "supportedReasoningEfforts":[
                 {"reasoningEffort":"medium","description":"balanced"},
                 {"reasoningEffort":"high","description":"deep"},
             ]},
            {"model":"beta","supportedReasoningEfforts":[{"reasoningEffort":"low"}],
             "defaultReasoningEffort":"not-valid"},
            {"model":"hidden","hidden":True},
            {"model":"alpha"},
        ]
        options=normalize_models(entries)
        self.assertEqual([m["id"] for m in options],["alpha","beta"])
        self.assertEqual(preferred_model(options),"alpha")
        self.assertEqual(options[0]["default_effort"],"medium")
        self.assertIsNone(options[1]["default_effort"])
        self.assertEqual(selected_options(options[0],"high"),{"model":"alpha","effort":"high"})
        self.assertEqual(selected_options(options[1],"high"),{"model":"beta"})
        self.assertEqual(selected_options(None,"high"),{})

class PermissionPolicyTests(unittest.TestCase):
    def test_sandbox_defaults_and_workspace_write(self):
        from permission_policy import turn_permissions
        self.assertEqual(turn_permissions("read-only","never","/tmp/project"),
                         {"approvalPolicy":"never","sandboxPolicy":{"type":"readOnly","networkAccess":False}})
        p=turn_permissions("workspace-write","on-request","/tmp/project")
        self.assertEqual(p["approvalPolicy"],"on-request")
        self.assertEqual(p["sandboxPolicy"]["type"],"workspaceWrite")
        self.assertEqual(p["sandboxPolicy"]["writableRoots"],["/tmp/project"])
        self.assertFalse(p["sandboxPolicy"]["networkAccess"])
        with self.assertRaises(ValueError):
            turn_permissions("danger-full-access","never","/tmp/project")

    def test_review_exact_operation_and_fail_closed(self):
        from permission_policy import approval_preview,COMMAND_APPROVAL,FILE_APPROVAL
        p={"threadId":"t","turnId":"u","itemId":"i","command":"printf test","cwd":"/tmp/project"}
        _,text,allow,_=approval_preview(COMMAND_APPROVAL,p,None)
        self.assertTrue(allow)
        self.assertIn("printf test",text)
        self.assertFalse(approval_preview(COMMAND_APPROVAL,{**p,"kind":"stdin"},None)[2])
        self.assertFalse(approval_preview(COMMAND_APPROVAL,{**p,"availableDecisions":["cancel"]},None)[2])
        self.assertFalse(approval_preview(COMMAND_APPROVAL,{**p,"command":None},None)[2])
        changes={"changes":[{"path":"/tmp/project/f","kind":{"type":"add"},"diff":"+hello"}]}
        self.assertTrue(approval_preview(FILE_APPROVAL,p,changes)[2])
        self.assertFalse(approval_preview(FILE_APPROVAL,{**p,"grantRoot":"/home"},changes)[2])
        self.assertFalse(approval_preview(FILE_APPROVAL,p,None)[2])

class WorkspaceTests(unittest.TestCase):
    def test_file_tree_and_previews(self):
        from workspace_data import directory_entries,preview_file
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"sub").mkdir()
            (root/".git").mkdir()
            (root/".hidden").write_text("hidden")
            (root/"text.txt").write_text("hello")
            (root/"binary").write_bytes(b"a\0b")
            (root/"link").symlink_to("/etc/passwd")
            entries,limited=directory_entries(root,root)
            self.assertFalse(limited)
            self.assertEqual(entries[0].path.name,"sub")
            self.assertEqual({e.path.name:e.kind for e in entries},
                             {"sub":"directory","text.txt":"file","binary":"file","link":"link"})
            self.assertIn(".hidden",[e.path.name for e in directory_entries(root,root,True)[0]])
            self.assertNotIn(".git",[e.path.name for e in directory_entries(root,root,True)[0]])
            self.assertEqual(preview_file(root,root/"text.txt"),("hello",False))
            self.assertEqual(preview_file(root,root/"text.txt",3),("hel",True))
            self.assertIn("Binary file",preview_file(root,root/"binary")[0])
            self.assertIn("not followed",preview_file(root,root/"link")[0])

    def test_git_staged_working_untracked_diff(self):
        import subprocess
        from workspace_data import git_status,git_diff
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            def git(*args):
                subprocess.run(["git","-C",directory,"-c","user.name=Test","-c","user.email=test@example.invalid",*args],
                               check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            git("init")
            tracked=root/"file.txt";tracked.write_text("original\n")
            git("add","file.txt");git("commit","-m","fixture")
            tracked.write_text("staged\n");git("add","file.txt")
            tracked.write_text("working\n");(root/"new.txt").write_text("new file\n")
            repo,branch,entries,limited=git_status(root)
            self.assertEqual(repo,root);self.assertTrue(branch);self.assertFalse(limited)
            items={e.path:e for e in entries}
            self.assertEqual(items["file.txt"].status,"MM")
            self.assertIn("+staged",git_diff(repo,items["file.txt"],True)[0])
            self.assertIn("+working",git_diff(repo,items["file.txt"])[0])
            self.assertIn("+new file",git_diff(repo,items["new.txt"])[0])
            self.assertEqual(git_status(root)[2],entries)

class MarkdownTests(unittest.TestCase):
    def test_native_runs(self):
        from chat_markdown import markdown_runs,PARSER
        if PARSER is None:self.skipTest("markdown-it-py not installed")
        runs=markdown_runs("# Title\n\n**Bold** *italic* `code`\n\n- item\n\n```py\nprint(1)\n```\n\n[docs](https://example.org)\n\n<script>no</script>")
        self.assertIn(("Title",("md_h1",)),runs)
        self.assertIn(("Bold",("md_bold",)),runs)
        self.assertIn(("italic",("md_italic",)),runs)
        self.assertIn(("code",("md_code",)),runs)
        self.assertIn(("print(1)\n",("md_block",)),runs)
        plain="".join(text for text,_ in runs)
        self.assertIn("• item",plain)
        self.assertIn("https://example.org",plain)
        self.assertIn("<script>no</script>",plain)
        self.assertNotIn("**Bold**",plain)

class GitActionTests(unittest.TestCase):
    def test_stage_unstage_commit_and_local_push(self):
        import subprocess
        from git_actions import stage,unstage,commit_plan,commit,push_plan,push
        from workspace_data import git_status
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/"repo";root.mkdir()
            remote=Path(directory)/"remote.git"
            def git(*args,cwd=root):
                return subprocess.run(["git","-C",str(cwd),*args],check=True,capture_output=True).stdout
            git("init","-b","main")
            git("config","user.name","Fixture");git("config","user.email","fixture@example.invalid")
            f=root/"file.txt";f.write_text("first\n")
            e=git_status(root)[2][0]
            stage(root,e);self.assertEqual(git_status(root)[2][0].status,"A ")
            unstage(root,git_status(root)[2][0]);self.assertEqual(git_status(root)[2][0].status,"??")
            self.assertEqual(f.read_text(),"first\n")
            stage(root,git_status(root)[2][0])
            fp,names=commit_plan(root);self.assertEqual(names,["file.txt"])
            f.write_text("second\n");stage(root,git_status(root)[2][0])
            with self.assertRaises(RuntimeError):commit(root,"stale",fp)
            fp,_=commit_plan(root);commit(root,"fixture commit",fp)
            self.assertEqual(git_status(root)[2],[])
            git("init","--bare",str(remote),cwd=Path(directory))
            git("remote","add","fixture",str(remote))
            branch,head,remotes=push_plan(root)
            self.assertEqual((branch,remotes),("main",["fixture"]))
            push(root,"fixture",branch,head)
            self.assertEqual(git("rev-parse","refs/heads/main",cwd=remote).decode().strip(),head)

class HighlightTests(unittest.TestCase):
    def test_preserves_code_and_colours_tokens(self):
        from chat_markdown import syntax_runs,get_lexer_by_name
        if not get_lexer_by_name:self.skipTest("Pygments unavailable")
        code="def hello():\n    return 42 # comment\n"
        runs=list(syntax_runs(code,"python"))
        self.assertEqual("".join(t for t,_ in runs),code)
        self.assertTrue(any("syntax_keyword" in tags for _,tags in runs))
        self.assertTrue(any("syntax_number" in tags for _,tags in runs))
        self.assertEqual(list(syntax_runs(code,"unknown-language")),[(code,())])

if __name__ == "__main__":
    unittest.main()
