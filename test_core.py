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

if __name__ == "__main__":
    unittest.main()
