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

class ItemHistoryTests(unittest.TestCase):
    params={"threadId":"thread","limit":12,"sortDirection":"desc","itemsView":"full"}
    header={"id":"turn","status":"completed","itemsView":"notLoaded","items":[]}
    row={"turnId":"turn","item":{"id":"item","type":"agentMessage","text":"saved"}}

    def test_large_page_preserves_all_intermediate_messages_without_large_frames(self):
        from session_history import request_turn_page,page_messages,ITEM_PAGE_SIZE
        from rpc_protocol import MAX_FRAME,encode_frame,parse_frame
        headers=[dict(self.header,id=str(i)) for i in range(12)]
        data="x"*(MAX_FRAME//10)
        pages=[];calls=[]
        def request(method,params,done,failed):
            calls.append(method)
            if method=="thread/turns/list":
                self.assertEqual(params["itemsView"],"notLoaded")
                result={"data":headers,"nextCursor":"older"}
            else:
                self.assertEqual(method,"thread/items/list")
                self.assertTrue(1<=params["limit"]<=ITEM_PAGE_SIZE)
                turn=params["turnId"]
                def entry(item):return {"turnId":turn,"item":item}
                if "cursor" in params:
                    self.assertEqual(params["cursor"],"next-"+turn)
                    result={"data":[entry({"id":"b","type":"agentMessage","text":"end "+turn})]}
                else:
                    result={"data":[entry({"id":"a","type":"agentMessage","text":"start "+turn}),
                                    entry({"id":"cmd","type":"commandExecution","aggregatedOutput":data})],
                            "nextCursor":"next-"+turn}
            raw=encode_frame({"id":len(calls),"result":result})
            done(parse_frame(raw)["result"])
        self.assertGreater(len(data)*12,MAX_FRAME)
        request_turn_page(request,self.params,lambda:True,pages.append,self.fail,transcript=True)
        self.assertEqual(len(calls),25)
        self.assertEqual(pages[0]["nextCursor"],"older")
        turns=pages[0]["data"]
        self.assertEqual([text for _,_,text in page_messages(turns)],
                         [f"{part} {i}" for i in reversed(range(12)) for part in ("start","end")])
        self.assertEqual(len(turns[0]["items"]),3)
        self.assertTrue(all(len(t["items"])==2 for t in turns[1:]))

    def test_adapt_and_retry_the_same_cursor_without_losing_scope(self):
        from session_history import request_turn_page,HistoryLimits
        calls=[];pages=[];limits=HistoryLimits()
        def request(method,p,done,failed):
            if method=="thread/turns/list":
                done({"data":[self.header]});return
            self.assertTrue(p["deferImages"] and all(p["deferOutput"].values()))
            calls.append((p.get("cursor"),p["limit"]))
            if not p.get("cursor"):
                done({"data":[self.row],"nextCursor":"exact"})
            elif p["limit"]>2:failed("oversized")
            else:done({"data":[dict(self.row,item=dict(self.row["item"],id="next"))]})
        request_turn_page(request,self.params,lambda:True,pages.append,self.fail,transcript=True,limits=limits)
        self.assertEqual(calls,[(None,8),("exact",8),("exact",4),("exact",2)])
        self.assertEqual(limits.limit("thread","turn"),2)
        self.assertEqual(len(pages[0]["data"][0]["items"]),2)

    def test_huge_single_item_does_not_authorize_or_poison_other_turns(self):
        from session_history import request_turn_page,HistoryLimits,ITEM_PAGE_SIZE
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"state"/"limits.json"
            limits=HistoryLimits(path)
            calls=[];pages=[];errors=[]
            def request(method,p,done,failed):
                if method=="thread/turns/list":
                    done({"data":[self.header,dict(self.header,id="other")]});return
                calls.append(p["turnId"])
                if p["turnId"]=="turn":failed("oversized")
                else:done({"data":[dict(self.row,turnId="other")]})
            request_turn_page(request,self.params,lambda:True,pages.append,self.fail,transcript=True,limits=limits)
            self.assertEqual(pages[0]["omitted"],["turn"])
            self.assertEqual(pages[0]["data"][0]["items"],[])
            self.assertEqual(len(pages[0]["data"][1]["items"]),1)
            self.assertNotIn("turn",path.read_text())
            restored=HistoryLimits(path);calls.clear()
            self.assertEqual(restored.limit("other-thread","turn"),ITEM_PAGE_SIZE)
            request_turn_page(request,self.params,lambda:True,pages.append,self.fail,transcript=True,limits=restored)
            self.assertEqual(calls,["other"])
            request_turn_page(request,self.params,lambda:True,self.fail,errors.append,limits=restored)
            self.assertEqual(errors,["oversized"])

    def test_reject_ambiguous_or_wrong_item_pages_atomically(self):
        from session_history import request_turn_page,ITEM_PAGE_SIZE
        for bad in ({"data":[dict(self.row,turnId="wrong")]},{"data":[self.row],"threadId":"foreign"},
                    {"data":[self.row,self.row]},{"data":[dict(self.row,item={})]},
                    {"data":[],"nextCursor":"loop"},{"data":[self.row],"nextCursor":"loop"},
                    {"data":[self.row]*(ITEM_PAGE_SIZE+1)},{"data":[self.row],"nextCursor":42}):
            with self.subTest(keys=list(bad)):
                errors=[]
                def request(method,params,done,failed):
                    if method=="thread/turns/list":done({"data":[self.header]})
                    else:done(bad)
                request_turn_page(request,self.params,lambda:True,self.fail,errors.append,transcript=True)
                self.assertEqual(errors,["history"])

    def test_inline_and_paged_activity_share_identity_checks(self):
        from execution_evidence import complete_activity,validate_turns
        from session_history import request_turn_page
        good=dict(self.row["item"],threadId="thread",turnId="turn")
        full=dict(self.header,itemsView="full",items=[good])
        self.assertTrue(complete_activity(full,"thread"))
        self.assertTrue(complete_activity(dict(full,items=[]),"thread"))
        for missing in (self.header,dict(id="turn",status="completed"),
                        dict(id="turn",status="completed",itemsView="full")):
            self.assertFalse(complete_activity(missing,"thread"))
        invalid=([good,good],[dict(good,turnId="foreign")],[dict(good,threadId="foreign")],
                 [dict(good,id="")],[dict(good,type="")],[dict(good,id="bad\n")],
                 [None],[dict(good,id=42)],[dict(good,type=None)])
        for items in invalid:
            row=dict(full,items=items)
            self.assertFalse(complete_activity(row,"thread"))
            with self.assertRaises(ValueError):validate_turns([row],"thread")
            for paged in (True,False):
                with self.subTest(items=items,paged=paged):
                    responses=iter([{"data":[self.header]},{"data":[dict(turnId="turn",item=item) for item in items]}]
                                   if paged else [{"data":[row]}])
                    errors=[]
                    request_turn_page(lambda m,p,done,fail:done(next(responses)),self.params,
                                      lambda:True,self.fail,errors.append)
                    self.assertEqual(errors,["history"])

    def test_checkpoint_read_verifies_ownership_before_and_after_items(self):
        from session_history import request_turn_page
        initial=dict(data=[self.header])
        newer=dict(self.header,id="newer")
        for first in (dict(data=[newer,self.header]),dict(data=[newer]),
                      dict(data=[self.header],nextCursor="old"),
                      dict(data=[dict(self.header,status="failed")])):
            calls=[];errors=[]
            def serve(method,params,done,fail):
                calls.append(method)
                self.assertEqual(method,"thread/turns/list")
                done(first)
            request_turn_page(serve,self.params,lambda:True,self.fail,errors.append,checkpoint=("turn","completed"))
            self.assertEqual(calls,["thread/turns/list"])
            self.assertEqual(len(errors),1)
        # New work between the item read and the confirming head prevents publication.
        responses=iter([initial,{"data":[self.row]},{"data":[newer,self.header]}])
        errors=[]
        request_turn_page(lambda m,p,done,fail:done(next(responses)),self.params,lambda:True,
                          self.fail,errors.append,checkpoint=("turn","completed"))
        self.assertEqual(errors,["ownership"])
        with self.assertRaises(ValueError):
            request_turn_page(self.fail,self.params,lambda:True,self.fail,self.fail,
                              checkpoint=("turn","completed"),transcript=True)

    def test_disputed_execution_or_revision_during_read_cannot_restore_controls(self):
        from session_history import request_turn_page
        head={"data":[self.header],"itemsRevision":"original"}
        for changed in (dict(head,itemsRevision="changed"),dict(head,nextCursor="new"),
                        dict(head,data=[dict(self.header,status="inProgress")]),dict(head,data=[])):
            replies=iter((head,{"data":[self.row]},changed))
            errors=[]
            request_turn_page(lambda method,p,done,fail:done(next(replies)),self.params,lambda:True,self.fail,errors.append)
            self.assertEqual(errors,["history"])

    def walk_transcript(self,counts,padding=""):
        """Model asynchronous replies and server-owned opaque cursor boundaries."""
        from session_history import request_turn_page,page_messages,MAX_ITEM_PAGES
        headers=[dict(self.header,id=str(i)) for i in range(len(counts))]
        positions={None:0,**{f"after-{i}":i for i in range(1,len(counts))}}
        seen=set();sizes=[];omitted=[];messages=[]
        params=self.params.copy()
        while True:
            cursor=params.get("cursor")
            self.assertNotIn(cursor,seen)
            seen.add(cursor)
            pending=[];pages=[];reads=set()
            def request(method,p,done,failed):
                self.assertEqual(p["threadId"],"thread")
                pending.append((method,p,done))
            request_turn_page(request,params,lambda:True,pages.append,self.fail,transcript=True)
            while pending:
                method,p,done=pending.pop()
                if method=="thread/turns/list":
                    self.assertEqual(p.get("cursor"),cursor)
                    start=positions[cursor];end=start+p["limit"]
                    after=f"after-{end}" if end<len(headers) else None
                    done({"data":headers[start:end],"nextCursor":after})
                else:
                    turn=p["turnId"];start=int(p.get("cursor",0))
                    self.assertNotIn((turn,start),reads)
                    reads.add((turn,start))
                    self.assertLessEqual(len(reads),MAX_ITEM_PAGES)
                    total=counts[int(turn)];end=min(total,start+p["limit"])
                    rows=[{"turnId":turn,"item":{"id":str(i),"type":"agentMessage",
                           "text":f"{turn}.{i} "+padding}} for i in range(start,end)]
                    done({"data":rows,"nextCursor":str(end) if end<total else None})
            self.assertEqual(len(pages),1)
            page=pages[0];sizes.append(len(page["data"]))
            omitted.extend(page["omitted"])
            messages[:0]=[text.partition(" ")[0] for _,_,text in page_messages(page["data"])]
            if not page.get("nextCursor"):break
            params["cursor"]=page["nextCursor"]
        self.assertEqual(messages,[f"{t}.{i}" for t in reversed(range(len(counts)))
                                   if str(t) not in omitted for i in range(counts[t])])
        return sizes,omitted

    def test_2288_messages_cross_the_request_budget_in_order(self):
        self.assertEqual(self.walk_transcript([176]*13),([6,7],[]))

    def test_transcript_byte_budget_preserves_whole_turns_and_older_cursor(self):
        self.assertEqual(self.walk_transcript([1]*12,"x"*2250000),([6,6],[]))

    def test_individual_turn_budget_omits_partial_items_and_keeps_neighbors(self):
        for huge,padding in ((2049,""),(56,"x"*450000)):
            with self.subTest(count=huge):
                self.assertEqual(self.walk_transcript([1,huge,1],padding),([1,1,1],["1"]))

    def test_smaller_page_requires_a_matching_scope_revision_and_cursor(self):
        from session_history import request_turn_page
        from unittest.mock import patch
        first={"data":[self.header,dict(self.header,id="other")],"nextCursor":"past","itemsRevision":"r"}
        prefix=dict(first,data=[self.header],nextCursor="boundary")
        for bad in (dict(prefix,threadId="foreign"),dict(prefix,data=[dict(self.header,id="different")]),
                    dict(prefix,itemsRevision="s"),dict(prefix,data=[dict(self.header,status="failed")]),
                    dict(prefix,nextCursor=None),dict(prefix,nextCursor="past"),dict(prefix,nextCursor="start")):
            replies=iter((first,{"data":[self.row]},bad))
            errors=[]
            with patch("session_history.MAX_ITEM_PAGES",1):
                request_turn_page(lambda method,p,done,fail:done(next(replies)),dict(self.params,cursor="start"),
                                  lambda:True,self.fail,errors.append,transcript=True)
            self.assertEqual(errors,["history"])

    def test_history_item_limits_preserve_atomic_delivery(self):
        from session_history import request_turn_page
        from unittest.mock import patch
        for limit in ("MAX_ITEM_PAGES","MAX_RETAINED_BYTES"):
            errors=[]
            replies=iter(({"data":[self.header]},{"data":[self.row],"nextCursor":"more"}))
            with patch("session_history."+limit,1):
                request_turn_page(lambda method,p,done,fail:done(next(replies)),self.params,lambda:True,self.fail,errors.append)
            self.assertEqual(errors,["limit"])


class ReferenceAndHistoryTests(unittest.TestCase):
    def test_multiline_clap_help(self):
        from catalog import parse_help,merge_reference
        help_text="""Commands:
  list
  resume  Resume a session
          with a wrapped description
  help    Print help

Options:
  -m, --model <MODEL>
          Model to use
      --image <FILE>...
          Optional attachments
      --sandbox <MODE>
          Sandbox policy

          [possible values: read-only, workspace-write]
      --flag[=<VALUE>]  Optional value
  -q  Quiet
  -h, --help
          Print help
"""
        entries,children=parse_help(help_text,"codex")
        data={x[0]:x[2] for x in entries}
        self.assertEqual(children,["list","resume"])
        self.assertIn("wrapped description",data["codex resume"])
        self.assertIn("Short alias: -m.",data["codex --model <MODEL>"])
        self.assertIn("workspace-write",data["codex --sandbox <MODE>"])
        self.assertIn("codex --image <FILE>...",data)
        self.assertIn("codex --flag[=<VALUE>]",data)
        self.assertIn("codex -q",data)
        self.assertTrue(data["codex list"])
        merged={entry[0] for entry in merge_reference(entries)}
        self.assertNotIn("--model",merged)
        self.assertIn("/status",merged)

    def test_help_discovery_uses_only_help_and_descends_nested_commands(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from catalog import discover
        outputs={
            ("codex","--help"):"Commands:\n  mcp  MCP commands\nOptions:\n  --version  Version\n",
            ("codex","mcp","--help"):"Commands:\n  list\n  auth  Authentication\n",
            ("codex","mcp","list","--help"):"Options:\n  --json\n          JSON output\n",
            ("codex","mcp","auth","--help"):"Commands:\n  status  Auth status\n",
            ("codex","mcp","auth","status","--help"):"Options:\n  --verbose\n          Detailed status\n",
        }
        calls=[]
        def execute(args,**kwargs):
            calls.append(tuple(args));return SimpleNamespace(returncode=0,stdout=outputs[tuple(args)],stderr="")
        with patch("catalog.subprocess.run",side_effect=execute):
            entries=discover("codex")
        self.assertTrue(all(c[-1]=="--help" for c in calls))
        self.assertIn("codex mcp list --json",{x[0] for x in entries})
        self.assertIn("codex mcp auth status --verbose",{x[0] for x in entries})

    def test_history_cursors_retry_and_context_isolation(self):
        from session_history import HistoryPager
        pager=HistoryPager();a=("/tmp/a","a");b=("/tmp/b","b")
        pager.prepare(a,"anchor")
        first=pager.begin(a)
        self.assertEqual(first.mode,"initial");self.assertEqual(first.cursor,"anchor")
        self.assertIsNone(pager.begin(a))
        self.assertTrue(pager.accept(first,a,{"data":[{"id":"t3"},{"id":"t2"}],"nextCursor":"older"}))
        self.assertEqual(len(pager.loaded),2)
        old=pager.begin(a);self.assertEqual(old.mode,"older")
        self.assertTrue(pager.fail(old,a,"offline"));self.assertEqual(pager.cursor,"older")
        retry=pager.begin(a);self.assertEqual(retry.cursor,"older")
        self.assertFalse(pager.accept(old,a,{"data":[],"nextCursor":None}))
        self.assertTrue(pager.accept(retry,a,{"data":[{"id":"t2"},{"id":"t1"}],"nextCursor":None}))
        self.assertEqual(len(pager.loaded),3);self.assertFalse(pager.available)
        pager.prepare(a,None,catchup=True);caught=pager.begin(a)
        self.assertEqual(caught.mode,"catchup");self.assertEqual(len(pager.loaded),3)
        pager.prepare(b)
        self.assertFalse(pager.accept(caught,b,{"data":[{"id":"t4"}],"nextCursor":None}))
        page=pager.begin(b)
        pager.accept(page,b,{"data":[],"nextCursor":"next"})
        cycle=pager.begin(b);pager.accept(cycle,b,{"data":[],"nextCursor":"next"})
        self.assertFalse(pager.available);self.assertIn("Repeated",pager.error)

    def test_omission_retries_follow_identity_across_reconnect_and_switch(self):
        from session_history import HistoryPager
        pager=HistoryPager()
        a=("/fixture","a");b=("/fixture","b")
        first,second=({"id":name,"status":"completed"} for name in ("one","two"))
        pager.prepare(a)
        pager.accept(pager.begin(a),a,{"data":[first,second],"omitted":["one","two"]})
        self.assertFalse(pager.available)
        old=pager.retry_details(a)
        self.assertEqual(old.detail,("one","completed"))
        pager.cancel()
        pager.prepare(a,catchup=True)
        pager.accept(pager.begin(a),a,{"data":[{"id":"new"}],"nextCursor":"newer-boundary"})
        self.assertFalse(pager.accept(old,a,{"data":[first]}))
        token=pager.retry_details(a)
        with self.assertRaises(ValueError):pager.accept(token,a,{"data":[second]})
        pager.fail(token,a,"offline")
        retry=pager.retry_details(a)
        self.assertEqual(retry.detail,("two","completed"))
        pager.accept(retry,a,{"data":[second]})
        self.assertEqual(pager.cursor,"newer-boundary")
        self.assertEqual(set(pager.omitted),{"one"})
        last=pager.retry_details(a)
        pager.prepare(b,catchup=True)
        self.assertFalse(pager.accept(last,b,{"data":[first]}))
        self.assertFalse(pager.omitted)
        self.assertIsNone(pager.retry_details(b))

    def test_saved_history_message_order_and_incomplete_stream(self):
        from session_history import page_messages
        turns=[
            {"id":"new","status":"inProgress","items":[
                {"id":"u","type":"userMessage","content":[{"type":"text","text":"new prompt"}]},
                {"id":"a","type":"agentMessage","text":"partial"},
                {"id":"done","type":"agentMessage","text":"completed commentary","completedAtMs":1}]},
            {"id":"old","status":"completed","items":[
                {"id":"u","type":"userMessage","content":[{"type":"text","text":"old prompt"}]},
                {"id":"a","type":"agentMessage","text":"old reply"},
                {"id":"tool","type":"commandExecution","aggregatedOutput":"not chat"}]}
        ]
        self.assertEqual([message for _,_,message in page_messages(turns)],
                         ["old prompt","old reply","new prompt","completed commentary"])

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


    def test_live_item_scope_checked_before_dispatch(self):
        from execution_evidence import valid_live_item
        scope=dict(threadId="thread",turnId="turn",itemId="op")
        for method in ("item/started","item/completed"):
            for kind in ("agentMessage","commandExecution","fileChange"):
                item=dict(id="op",type=kind)
                self.assertTrue(valid_live_item(method,dict(scope,item=item)))
                item.update(threadId="thread",turnId="turn")
                self.assertTrue(valid_live_item(method,dict(scope,item=item)))
                for foreign in (None,{},dict(item,threadId="other"),dict(item,turnId="other"),
                                dict(item,id="other"),dict(item,id=1),dict(item,threadId=None)):
                    with self.subTest(method=method,kind=kind,foreign=foreign):
                        self.assertFalse(valid_live_item(method,dict(scope,item=foreign)))
                self.assertFalse(valid_live_item(method,dict(item=item,threadId="thread")))
        self.assertTrue(valid_live_item("item/agentMessage/delta",dict(scope,delta="ok")))
        self.assertFalse(valid_live_item("item/agentMessage/delta",dict(scope,item=dict(item,turnId="other"))))

    def test_conflicting_item_cannot_reenable_a_cached_review(self):
        from permission_policy import FilePreviews,FILE_APPROVAL,COMMAND_APPROVAL
        scope=dict(threadId="thread",turnId="turn",itemId="op")
        other=dict(scope,turnId="other")
        changes=[dict(path="real.txt",diff="+real")]
        file=dict(id="op",type="fileChange",changes=changes,status="inProgress")
        command=dict(id="op",type="commandExecution",command="pwd",cwd="/tmp",status="inProgress")
        for method,item in ((FILE_APPROVAL,file),(COMMAND_APPROVAL,command)):
            with self.subTest(method=method):
                cache=FilePreviews()
                cache.observe("item/started",dict(scope,item=item))
                cache.observe("item/started",dict(other,item=item))
                self.assertTrue(cache.review(method,scope,item)[2])
                foreign=dict(item,turnId="other")
                cache.observe("item/completed",dict(scope,item=foreign))
                done=dict(id="turn",status="completed")
                self.assertTrue(cache.needs_capture("thread",done))
                self.assertFalse(cache.needs_capture("thread",dict(done,id="other")))
                self.assertFalse(cache.needs_capture("thread",dict(done,items=[item])))
                self.assertFalse(cache.review(method,scope,item)[2])
                self.assertTrue(cache.review(method,other,item)[2])
                cache.observe("item/started",dict(scope,item=item))
                self.assertFalse(cache.review(method,scope,item)[2])
                live=dict(id="turn",status="inProgress")
                for bad in (live,dict(live,items=[]),dict(live,items=[foreign]),
                            dict(live,items=[item,item]),dict(live,items=[dict(item,status="completed")])):
                    cache.reconcile("thread",bad)
                    self.assertFalse(cache.review(method,scope,item)[2])
                recovered=cache.reconcile("thread",dict(live,items=[item]))
                self.assertTrue(cache.review(method,scope,recovered.get(cache.key(scope)))[2])
                self.assertFalse(cache.blocked(scope))

    def test_command_review_binds_supplied_and_item_derived_details(self):
        from permission_policy import FilePreviews,COMMAND_APPROVAL
        scope=dict(threadId="chat",turnId="turn",itemId="item")
        op=dict(type="commandExecution",id="item",command="pwd",cwd="/tmp",status="inProgress")
        for params in (scope,dict(scope,command="pwd"),dict(scope,command="pwd",cwd="/tmp")):
            with self.subTest(params=params):
                ledger=FilePreviews()
                ledger.observe("item/started",dict(scope,item=op))
                shown=ledger.review(COMMAND_APPROVAL,params,op)
                self.assertTrue(shown[2])
                token=object()
                self.assertTrue(ledger.can_accept(COMMAND_APPROVAL,params,op,shown,token,token))
                for stale in (None,object()):
                    self.assertFalse(ledger.can_accept(COMMAND_APPROVAL,params,op,shown,stale,token))
                # Change only the backing data, bypassing the refresh handler.
                for changed in (dict(op,command="other"),dict(op,cwd="/elsewhere"),dict(op,command=""),
                                dict(op,type="fileChange"),{}):
                    self.assertFalse(ledger.can_accept(COMMAND_APPROVAL,params,changed,shown,token,token))
                ledger.observe("item/started",dict(scope,item=dict(op,command="changed")))
                ledger.observe("item/started",dict(scope,item=op))
                self.assertFalse(ledger.can_accept(COMMAND_APPROVAL,params,op,shown,token,token))
                ledger.reconcile("chat",dict(id="turn",status="inProgress",items=[op]))
                self.assertTrue(ledger.review(COMMAND_APPROVAL,params,op)[2])

    def test_dispute_requires_fresh_full_operation_evidence(self):
        from permission_policy import FilePreviews,COMMAND_APPROVAL,FILE_APPROVAL
        scope=dict(threadId="chat",turnId="turn",itemId="item")
        command=dict(id="item",type="commandExecution",command="pwd",cwd="/tmp",status="inProgress")
        file=dict(id="item",type="fileChange",status="inProgress",changes=[dict(path="demo",diff="+fixture")])
        for method,correct,wrong in ((COMMAND_APPROVAL,command,file),(FILE_APPROVAL,file,command)):
            with self.subTest(method=method):
                params=dict(scope,command="pwd",cwd="/tmp") if method==COMMAND_APPROVAL else scope
                ledger=FilePreviews()
                ledger.observe("item/started",dict(scope,item=correct))
                self.assertTrue(ledger.review(method,params)[2])
                ledger.invalidate(scope)
                active=dict(id="turn",status="inProgress",items=[correct])
                before=ledger.start_check()
                ledger.invalidate(scope)
                ledger.reconcile("chat",active,started=before)
                self.assertFalse(ledger.review(method,params)[2])
                for bad in (dict(active,items=[]),dict(active,status="interrupted"),dict(active,items=[wrong]),
                            dict(active,itemsView="summary"),dict(active,items=[dict(correct,status="completed")]),
                            dict(active,items=[dict(correct,type="agentMessage")])):
                    ledger.reconcile("chat",bad)
                    self.assertTrue(ledger.blocked(scope))
                    self.assertFalse(ledger.review(method,params)[2])
                ledger.reconcile("chat",active)
                self.assertTrue(ledger.review(method,params)[2])

    def test_command_recheck_cannot_assume_missing_details(self):
        from permission_policy import FilePreviews,COMMAND_APPROVAL
        params=dict(threadId="chat",turnId="turn",itemId="cmd",command="pwd",cwd="/tmp")
        op=dict(type="commandExecution",id="cmd",command="pwd",cwd="/tmp",status="inProgress")
        ledger=FilePreviews()
        ledger.review(COMMAND_APPROVAL,params)
        ledger.invalidate(params)
        for field in ("command","cwd","status"):
            item=op.copy()
            del item[field]
            ledger.reconcile("chat",dict(id="turn",status="inProgress",items=[item]))
            self.assertFalse(ledger.review(COMMAND_APPROVAL,params)[2])
        ledger.reconcile("chat",dict(id="turn",status="inProgress",items=[op]))
        self.assertTrue(ledger.review(COMMAND_APPROVAL,params)[2])

    def test_command_review_retirement_and_long_turns(self):
        from permission_policy import FilePreviews,COMMAND_APPROVAL
        ledger=FilePreviews()
        params=dict(threadId="chat",turnId="turn",itemId="cmd",command="pwd",cwd="/tmp")
        op=dict(type="commandExecution",id="cmd",command="pwd",cwd="/tmp",status="inProgress")
        ledger.review(COMMAND_APPROVAL,params)
        ledger.observe("item/started",dict(params,item=dict(op,cwd="/tmp/other")))
        for index in range(600):
            item=dict(op,id="cmd-"+str(index))
            p=dict(params,itemId=item["id"])
            ledger.observe("item/started",dict(p,item=item))
            self.assertTrue(ledger.review(COMMAND_APPROVAL,p)[2])
            ledger.retire(p,[])
            ledger.observe("item/completed",dict(p,item=dict(item,status="completed")))
        self.assertLessEqual(len(ledger.observed),512)
        self.assertEqual(set(ledger.expected),{ledger.key(params)})
        self.assertEqual(set(ledger.conflicts),{ledger.key(params)})
        self.assertFalse(ledger.review(COMMAND_APPROVAL,params)[2])

    def test_file_preview_scope_freshness_and_completion(self):
        from permission_policy import FilePreviews
        cache=FilePreviews()
        p={"threadId":"thread","turnId":"turn","itemId":"patch"}
        def file_item(diff):
            return {"type":"fileChange","id":"patch","status":"inProgress","changes":[{"path":"f","diff":diff}]}
        def reconcile(*items):
            cache.reconcile("thread",{"id":"turn","status":"inProgress","items":list(items)})
        original=file_item("+original")
        revised=file_item("+revised")
        cache.observe("item/started",{**p,"item":original})
        original["changes"][0]["diff"]="+mutated"
        self.assertEqual(cache.item(p)["changes"][0]["diff"],"+original")
        for key in p:
            other={**p,key:"elsewhere"}
            self.assertFalse(cache.available(other))
            cache.observe("item/fileChange/patchUpdated",{**other,"changes":[]})
            self.assertTrue(cache.available(p))
        cache.observe("item/fileChange/patchUpdated",{**p,"changes":revised["changes"]},checking=True)
        self.assertIsNone(cache.item(p))
        for items in ((),(original,),(revised,revised),({**revised,"id":"other"},),
                      ({**revised,"type":"commandExecution"},),({**revised,"status":"completed"},)):
            reconcile(*items)
            self.assertIsNone(cache.item(p))
        # D18. The exact revision ended. Neither active history nor a late
        # start can restore it, even without a pending approval request.
        reconcile(revised)
        cache.observe("item/started",{**p,"item":original})
        self.assertIsNone(cache.item(p))
        cache.clear()
        # A completion for an older revision cannot retire the new patch.
        cache.observe("item/fileChange/patchUpdated",{**p,"changes":revised["changes"]},checking=True)
        reconcile({**original,"status":"completed"})
        self.assertIsNone(cache.item(p))
        reconcile(revised)
        cache.observe("item/started",{**p,"item":original})
        self.assertEqual(cache.item(p)["changes"],revised["changes"])
        cache.observe("item/completed",{**p,"item":revised})
        reconcile(revised)
        self.assertIsNone(cache.item(p))
        cache.clear()
        reconcile(revised)
        self.assertTrue(cache.available(p))

    def test_invalid_update_never_falls_back_to_cached_file(self):
        from permission_policy import FilePreviews,FILE_APPROVAL,approval_preview
        cache=FilePreviews()
        p={"threadId":"thread","turnId":"turn","itemId":"patch"}
        valid=[{"path":"demo.txt","diff":"+original"}]
        for invalid in (None,[],[{}],[{"diff":"+data","path":" "}],[{"path":"x","diff":""}],
                        [{"path":"demo.txt","diff":"a"*120001}],valid*101):
            cache.observe("item/fileChange/patchUpdated",{**p,"changes":valid})
            self.assertTrue(cache.available(p))
            cache.observe("item/fileChange/patchUpdated",{**p,"changes":invalid})
            self.assertFalse(approval_preview(FILE_APPROVAL,p,cache.item(p))[2])
            cache.reconcile("thread",{"id":"turn","items":[{"id":"patch","type":"fileChange","changes":valid}]})
            self.assertIsNone(cache.item(p))

    def test_exact_workspace_policy_on_resume(self):
        from permission_policy import verified_resume_policy,turn_permissions
        cwd="/tmp/project"
        policy=turn_permissions("workspace-write","on-request",cwd)["sandboxPolicy"]
        def verified(**changes):
            return verified_resume_policy({"sandbox":{**policy,**changes},"approvalPolicy":"on-request","approvalsReviewer":"user"},cwd)
        self.assertEqual(verified(),("workspace-write","on-request"))
        for changes in ({"writableRoots":[cwd+"/sub"]},{"writableRoots":[cwd,"/tmp"]},{"excludeSlashTmp":True},
                        {"excludeTmpdirEnvVar":True},{"networkAccess":True}):
            self.assertEqual(verified(**changes),("unknown","never"))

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

class RepositoryLifecycleTests(unittest.TestCase):
    def test_local_repository_remote_branches_sync_history(self):
        import subprocess
        import git_repository as g
        from git_actions import stage,commit_plan,commit
        from workspace_data import git_status
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);repo=root/"project";repo.mkdir()
            g.init_repo(repo)
            def git(*args,cwd=repo):
                return subprocess.run(["git","-C",str(cwd),*args],check=True,capture_output=True).stdout.decode().strip()
            def identify(path):
                git("config","user.name","Fixture",cwd=path);git("config","user.email","fixture@example.invalid",cwd=path)
            def add_commit(path,file,content,message):
                (path/file).write_text(content)
                entry=next(e for e in git_status(path)[2] if e.path==file)
                stage(path,entry);commit(path,message,commit_plan(path)[0])
            identify(repo);add_commit(repo,"base.txt","base","initial")
            branch,head,branches=g.branch_plan(repo)
            self.assertEqual(branches,[(branch,head)])
            g.create_branch(repo,"fixture-feature",branch,head,True)
            add_commit(repo,"feature.txt","feature","feature")
            feature,feature_tip=g.current_tip(repo)
            g.switch_branch(repo,branch,head,feature,feature_tip)
            add_commit(repo,"main.txt","main","main change")
            main,main_head=g.current_tip(repo)
            g.merge_branch(repo,feature,feature_tip,main,main_head)
            self.assertTrue((repo/"feature.txt").exists())
            self.assertEqual(len(git("rev-list","--parents","-n","1","HEAD").split()),3)
            bare=root/"remote.git";other=root/"other.git"
            git("init","--bare",str(bare),cwd=root);git("init","--bare",str(other),cwd=root)
            g.add_remote(repo,"origin",str(bare));target=g.remote_state(repo,"origin")
            g.edit_remote(repo,"origin",str(other),target["fingerprint"])
            with self.assertRaises(RuntimeError):g.remote_state(repo,"origin",target["fingerprint"])
            g.edit_remote(repo,"origin",str(bare),g.remote_state(repo,"origin")["fingerprint"])
            branch,head=g.current_tip(repo)
            g.push_reviewed(repo,"origin",branch,head,g.remote_state(repo,"origin")["fingerprint"],True)
            self.assertEqual(g.sync_plan(repo)[3:],("origin",branch))
            git("symbolic-ref","HEAD","refs/heads/"+branch,cwd=bare)
            cloned=g.clone_repo(root,"clone",str(bare))
            identify(cloned);self.assertEqual(git("rev-parse","HEAD",cwd=cloned),head)
            add_commit(cloned,"remote.txt","remote change","from clone")
            cb,ct=g.current_tip(cloned)
            g.push_reviewed(cloned,"origin",cb,ct,g.remote_state(cloned,"origin")["fingerprint"])
            g.fetch(repo,"origin",g.remote_state(repo,"origin")["fingerprint"])
            self.assertFalse((repo/"remote.txt").exists())
            g.pull(repo,"origin",branch,branch,head,g.remote_state(repo,"origin")["fingerprint"])
            self.assertEqual((repo/"remote.txt").read_text(),"remote change")
            history=g.history(repo);self.assertGreaterEqual(len(history),5)
            self.assertIn("remote.txt",g.commit_detail(repo,history[0][0]))
            self.assertEqual(history[0][0],ct)
            g.remove_remote(repo,"origin",g.remote_state(repo,"origin")["fingerprint"])
            self.assertEqual(g.remotes(repo),[]);self.assertTrue(bare.is_dir())

    def test_discard_only_reviewed_file_and_preserve_index(self):
        import subprocess
        import git_repository as g
        from git_actions import stage,commit_plan,commit
        from workspace_data import git_status
        with tempfile.TemporaryDirectory() as directory:
            repo=Path(directory);g.init_repo(repo)
            for k,v in (("user.name","Fixture"),("user.email","fixture@example.invalid")):
                subprocess.run(["git","-C",directory,"config",k,v],check=True)
            f=repo/"tracked";f.write_text("base")
            stage(repo,git_status(repo)[2][0]);commit(repo,"base",commit_plan(repo)[0])
            f.write_text("staged");stage(repo,git_status(repo)[2][0]);f.write_text("working")
            ent=git_status(repo)[2][0];fp=g.discard_plan(repo,ent)
            f.write_text("changed")
            with self.assertRaises(RuntimeError):g.discard(repo,ent,fp)
            g.discard(repo,ent,g.discard_plan(repo,ent))
            self.assertEqual(f.read_text(),"staged");self.assertEqual(git_status(repo)[2][0].status,"M ")
            (repo/"remove.txt").write_text("selected");(repo/"keep.txt").write_text("safe")
            ent=next(e for e in git_status(repo)[2] if e.path=="remove.txt")
            g.discard(repo,ent,g.discard_plan(repo,ent))
            self.assertFalse((repo/"remove.txt").exists());self.assertTrue((repo/"keep.txt").is_file())

    def test_github_create_mock_and_remote_validation(self):
        from unittest.mock import patch
        import git_repository as g
        with patch.object(g,"gh_command",return_value="") as gh:
            self.assertEqual(g.github_create(Path("/tmp"),"fixture/example","private"),"https://github.com/fixture/example.git")
            gh.assert_called_once_with(Path("/tmp"),["repo","create","fixture/example","--private"],timeout=90)
        for url in ("https://user:secret@example.org/repo","https://token@example.org/repo","ext::danger","https://example.org/repo?token=secret"):
            with self.assertRaises(ValueError):g.remote_url(url)
        self.assertEqual(g.remote_url("git@example.org:owner/repo.git"),"git@example.org:owner/repo.git")
        self.assertEqual(g.remote_url("https://example.org/repo.git"),"https://example.org/repo.git")

    def test_publish_orchestration_mock_github_local_remote(self):
        import subprocess
        from unittest.mock import patch
        import git_repository as g
        from git_actions import stage,commit,commit_plan
        from workspace_data import git_status
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);repo=root/"project";repo.mkdir();bare=root/"github-fixture.git"
            g.init_repo(repo)
            for k,v in (("user.name","Fixture"),("user.email","fixture@example.invalid")):
                subprocess.run(["git","-C",str(repo),"config",k,v],check=True)
            (repo/"file.txt").write_text("fixture")
            stage(repo,git_status(repo)[2][0]);commit(repo,"fixture",commit_plan(repo)[0])
            subprocess.run(["git","-C",directory,"init","--bare",str(bare)],check=True,capture_output=True)
            branch,head=g.current_tip(repo)
            nested=repo/"nested";nested.mkdir()
            with patch.object(g,"github_create",return_value=str(bare)) as create:
                with self.assertRaisesRegex(ValueError,"repository root"):
                    g.github_publish(repo,"fixture/project","private","origin",branch,head,workspace=nested)
                with self.assertRaisesRegex(ValueError,"repository root"):
                    g.github_publish(nested,"fixture/project","private","origin",branch,head,workspace=nested)
                create.assert_not_called()
                self.assertEqual(g.publication_plan(repo,repo),(branch,head,["file.txt"]))
                result=g.github_publish(repo,"fixture/project","private","origin",branch,head,workspace=repo)
                create.assert_called_once_with(repo,"fixture/project","private")
                self.assertEqual(result,str(bare))
            self.assertEqual(g.sync_plan(repo)[3:],("origin",branch))
            tip=subprocess.run(["git","-C",str(bare),"rev-parse","refs/heads/"+branch],check=True,capture_output=True,text=True).stdout.strip()
            self.assertEqual(tip,head)

    def test_merge_conflict_and_abort(self):
        import subprocess
        import git_repository as g
        from git_actions import stage,commit_plan,commit
        from workspace_data import git_status
        with tempfile.TemporaryDirectory() as directory:
            repo=Path(directory);g.init_repo(repo)
            for k,v in (("user.name","Fixture"),("user.email","fixture@example.invalid")):
                subprocess.run(["git","-C",directory,"config",k,v],check=True)
            f=repo/"conflict"
            def save(content,msg):
                f.write_text(content);stage(repo,git_status(repo)[2][0]);commit(repo,msg,commit_plan(repo)[0])
            save("base\n","base");main,head=g.current_tip(repo)
            g.create_branch(repo,"feature",main,head,True)
            save("feature\n","feature");feature,feature_tip=g.current_tip(repo)
            g.switch_branch(repo,main,head,feature,feature_tip)
            save("main\n","main");main,main_tip=g.current_tip(repo)
            with self.assertRaises(RuntimeError):g.merge_branch(repo,feature,feature_tip,main,main_tip)
            self.assertTrue(g.merge_in_progress(repo))
            g.abort_merge(repo)
            self.assertFalse(g.merge_in_progress(repo));self.assertEqual(f.read_text(),"main\n")
            self.assertEqual(g.current_tip(repo),(main,main_tip))

class GitHubAuthStatusTests(unittest.TestCase):
    def test_status_does_not_report_credentials_or_confuse_network_with_logout(self):
        from unittest.mock import patch
        from subprocess import CompletedProcess,TimeoutExpired
        from git_repository import github_auth_status
        with patch("git_repository.shutil.which",return_value="/usr/bin/gh"),patch("git_repository.subprocess.run") as run:
            run.return_value=CompletedProcess([],0,"fixture-user\n","")
            self.assertEqual(github_auth_status(),("authenticated","fixture-user"))
            self.assertEqual(run.call_args.args[0],["/usr/bin/gh","api","user","--jq",".login"])
            run.return_value=CompletedProcess([],4,"","Please run gh auth login")
            self.assertEqual(github_auth_status(),("signed_out",None))
            run.return_value=CompletedProcess([],1,"","could not connect to GitHub")
            self.assertEqual(github_auth_status(),("unverified",None))
            run.return_value=CompletedProcess([],1,"","HTTP 401")
            self.assertEqual(github_auth_status(),("signed_out",None))
            run.side_effect=TimeoutExpired("gh",12)
            self.assertEqual(github_auth_status(),("unverified",None))
        with patch("git_repository.shutil.which",return_value=None):
            self.assertEqual(github_auth_status(),("missing",None))


class SessionControllerTests(unittest.TestCase):
    def test_recovered_authority_depends_on_exact_active_activity(self):
        from session_controller import SessionController
        session=SessionController()
        live={"id":"A","status":"inProgress"}
        other={"id":"old","status":"completed","items":[]}
        for fields,available in (({},False),({"itemsView":"full"},False),
                ({"itemsView":"notLoaded","items":[]},False),({"itemsView":"summary","items":[]},False),
                ({"items":[]},True),({"itemsView":"full","items":[]},True),({},False)):
            with self.subTest(fields=fields):
                session.hydrate({"id":"thread","status":{"type":"active"},"turns":[other,dict(live,**fields)]})
                self.assertEqual(session.turn_id,"A")
                self.assertTrue(session.busy and session.execution.can_stop)
                self.assertEqual(session.execution.can_interact,available)
        session.hydrate({"id":"thread","status":{"type":"idle"},"turns":[other]})
        self.assertFalse(session.busy or session.activity_incomplete)

    def test_acknowledged_policy_survives_disconnect_without_queued_decisions(self):
        from session_controller import SessionController
        controller=SessionController();controller.select("thread")
        live={"id":"active","status":"inProgress","items":[]}
        policy=("read-only","on-request")
        generation=controller.begin_submission()
        self.assertTrue(controller.acknowledge_submission(generation,live,policy=policy))
        controller.observe_started(live)
        for effective in (("workspace-write","on-request"),("read-only","untrusted"),("unknown","never"),policy):
            controller.disconnected()
            controller.hydrate({"id":"thread","turns":[live],"status":{"type":"active"}})
            controller.verify_policy(effective)
            self.assertTrue(controller.execution.can_stop)
            self.assertEqual(controller.bound_policy,("active",policy))
            self.assertEqual(controller.execution.can_interact,effective==policy)

    def test_interrupt_bound_to_single_attempt_and_transport(self):
        from execution_evidence import ExecutionEvidence
        e=ExecutionEvidence("thread")
        old=e.begin_interrupt("a",4)
        self.assertFalse(e.finish_interrupt(old,5))
        self.assertFalse(e.defer_completion({"id":"b","status":"failed"}))
        with self.assertRaises(ValueError):
            e.defer_completion({"id":"a","threadId":"other","status":"completed"})
        self.assertIsNone(old.completion)
        self.assertTrue(e.finish_interrupt(old,4))
        new=e.begin_interrupt("a",4)
        self.assertFalse(e.finish_interrupt(old,4))
        self.assertFalse(e.record("a","inProgress",verified=True,assigned=True).can_stop)
        for status in ("failed","failed","completed"):
            self.assertTrue(e.defer_completion({"id":"a","status":status}))
        self.assertTrue(new.conflict)
        self.assertEqual(new.completion["status"],"failed")
        self.assertTrue(e.finish_interrupt(new,4))
        self.assertFalse(e.record("a","failed",verified=True,assigned=True).can_checkpoint)

    def test_interrupted_completion_survives_disconnect_without_authority(self):
        from session_controller import SessionController
        c=SessionController();c.select("thread");c.begin_turn()
        self.assertTrue(c.observe_started({"id":"a","status":"inProgress"}))
        ticket=c.evidence.begin_interrupt("a",7)
        end={"id":"a","status":"interrupted"}
        self.assertFalse(c.observe_completed(end))
        self.assertTrue(c.busy)
        c.disconnected()
        self.assertFalse(c.evidence.finish_interrupt(ticket,7))
        self.assertTrue(c.busy and c.verification_required)
        self.assertEqual(c.terminal_outcomes["a"],"interrupted")
        self.assertFalse(c.can_checkpoint(end,assigned=True) or c.execution.can_stop)

    def test_launch_candidates_across_pages_and_late_requests(self):
        from session_controller import SessionController
        from agent_pool_model import RecheckHistory
        c=SessionController();c.select("thread");c.begin_submission()
        history=RecheckHistory("thread")
        live={"id":"current","status":"inProgress"}
        history.append({"data":[live],"nextCursor":"older"})
        def approval(ident,thread="thread"):
            return {"id":9,"method":"item/commandExecution/requestApproval",
                    "params":{"threadId":thread,"turnId":ident}}
        events=[approval("stale"),approval("other","foreign")]
        self.assertEqual(c.classify_launch(live,events,history),("scan",None))
        history.append({"data":[{"id":"stale","status":"interrupted"}]})
        self.assertEqual(c.classify_launch(live,events,history),("verified",live))
        events.append(approval("newer"))
        self.assertEqual(c.classify_launch(live,events,history),("incomplete",None))
        self.assertTrue(c.busy and c.awaiting_launch and not c.execution.can_interact)

    def test_confirmed_assignment_survives_unfamiliar_identity_until_proven_mixed(self):
        from session_controller import SessionController
        from agent_pool_model import RecheckHistory
        for request in (False,True):
            c=SessionController();c.select("t")
            current={"id":"live","status":"inProgress"}
            self.assertTrue(c.acknowledge_submission(c.begin_submission(),current))
            self.assertTrue(c.observe_started(current))
            if request:self.assertTrue(c.observe_identity("other",request=True))
            else:self.assertFalse(c.observe_started({"id":"other","status":"inProgress"}))
            self.assertEqual(c.provisional_turn,"live")
            self.assertFalse(c.execution.can_interact or c.execution.can_stop)
            self.assertTrue(c.busy and not c.excluded_turns)
            c.disconnected()
            c.hydrate({"id":"t","status":{"type":"idle"}})
            self.assertTrue(c.busy and c.verification_required)
            scan=RecheckHistory("t");scan.append({"data":[current],"nextCursor":"older"})
            self.assertEqual(c.assignment_status(c.provisional_turn,scan,c.pending_turns),"scan")
            scan.append({"data":[{"id":"other","status":"interrupted"}]})
            self.assertEqual(c.assignment_status(c.provisional_turn,scan,c.pending_turns),"verified")
            c.observe_runtime("idle");c.observe_runtime("active")
            self.assertTrue(c.unbound_activity and not c.provisional_turn)
            self.assertIn("live",c.excluded_turns)

    def test_provisional_launch_permutations(self):
        from agent_pool_model import RecheckHistory
        from itertools import permutations
        from session_controller import SessionController
        old={"id":"old","status":"inProgress"}
        live={"id":"current","status":"inProgress"}
        for order in permutations(("old-start","old-complete","new-start","request","active")):
            with self.subTest(order=order):
                c=SessionController();c.select("thread");generation=c.begin_submission()
                batch=[]
                for event in order:
                    if event in ("old-start","new-start"):
                        batch.append({"method":"turn/started","params":{"threadId":"thread","turn":old if event=="old-start" else live}})
                    elif event=="old-complete":
                        batch.append({"method":"turn/completed","params":{"threadId":"thread","turn":dict(old,status="interrupted")}})
                    elif event=="request":
                        batch.append({"id":25,"method":"item/fileChange/requestApproval","params":{"threadId":"thread","turnId":"old"}})
                    if event=="old-start":self.assertFalse(c.observe_started(old))
                    if event=="old-complete":self.assertFalse(c.observe_completed(dict(old,status="interrupted")))
                    if event=="new-start":self.assertFalse(c.observe_started(live))
                    if event=="request":self.assertFalse(c.observe_identity("old",request=True))
                    if event=="active":c.observe_runtime("active")
                    self.assertTrue(c.busy and c.awaiting_launch)
                    self.assertFalse(c.turn_id or c.execution.can_stop or c.execution.can_interact)
                    self.assertFalse(c.can_checkpoint(dict(old,status="interrupted"),assigned=True))
                self.assertFalse(c.acknowledge_submission(generation-1,old))
                history=RecheckHistory("thread")
                history.append({"data":[live,dict(old,status="interrupted")]})
                self.assertEqual(c.classify_launch(live,batch,history),("verified",live))
                c.evidence.history("thread",history.turns[1:])
                self.assertTrue(c.acknowledge_submission(generation,live,batch))
                self.assertIn("old",c.finished)
                self.assertFalse(c.acknowledge_submission(generation,old))
                self.assertTrue(c.observe_started(live) and c.execution.can_interact)
                self.assertFalse(c.observe_completed(dict(old,status="interrupted")))
                self.assertTrue(c.busy and c.turn_id=="current")

    def test_another_start_outlives_completed_launch(self):
        from session_controller import SessionController
        for method in ("turn/started","item/commandExecution/requestApproval"):
            c=SessionController();c.select("t");generation=c.begin_submission()
            live={"id":"b","status":"inProgress"}
            ended={"method":"turn/completed","params":{"threadId":"t","turn":dict(live,status="completed")}}
            other={"method":method,"params":{"threadId":"t","turn":{"id":"c","status":"inProgress"}}}
            if method!="turn/started":other.update(id=17,params={"threadId":"t","turnId":"c"})
            self.assertFalse(c.acknowledge_submission(generation,live,[ended,other]))
            self.assertTrue(c.busy and c.verification_required and c.unbound_activity)
            self.assertIn("c",c.pending_turns)
            self.assertFalse(c.execution.can_stop or c.execution.can_interact)
            self.assertFalse(c.can_checkpoint(ended["params"]["turn"],assigned=True))

    def test_submission_timeout_and_disconnect_require_fresh_identity(self):
        from session_controller import SessionController
        live={"id":"actual","status":"inProgress"}
        for disconnected in (False,True):
            c=SessionController();c.select("t");generation=c.begin_submission()
            if disconnected:c.disconnected()
            else:c.start_failed(generation,False)
            self.assertFalse(c.acknowledge_submission(generation,live))
            self.assertFalse(c.observe_started(live))
            self.assertTrue(c.busy and c.verification_required and c.lost_launch)
            self.assertFalse(c.execution.can_stop or c.execution.can_interact)
            c.confirm_runtime([live])
            c.hydrate({"id":"t","status":{"type":"active"},"turns":[live]})
            self.assertTrue(c.execution.can_stop)
            self.assertFalse(c.execution.can_interact)
            self.assertTrue(c.observe_completed(dict(live,status="completed")))
            self.assertFalse(c.can_checkpoint(dict(live,status="completed"),assigned=True))

    def test_acknowledgement_scope_and_retired_id(self):
        from session_controller import SessionController
        c=SessionController();c.select("t")
        c.remember_page("t",[{"id":"old","status":"failed"}])
        generation=c.begin_submission()
        for bad in ({"id":"old","status":"inProgress"},{"id":"new","threadId":"another","status":"inProgress"},
                    {"id":"","status":"completed"},{"id":"new","status":"unknown"}):
            with self.assertRaises(ValueError):c.acknowledge_submission(generation,bad)
            self.assertTrue(c.busy and c.awaiting_launch and not c.execution.can_stop)
        c.start_failed(generation,True)
        self.assertFalse(c.busy)
        self.assertFalse(c.acknowledge_submission(generation,{"id":"late","status":"inProgress"}))

    def test_retained_identity_is_not_execution_authority(self):
        from session_controller import SessionController
        active={"id":"a","status":"inProgress"}
        ended=dict(active,status="interrupted")
        for cause in ("disconnect","rejected-stop","history-error"):
            c=SessionController();c.select("thread");c.begin_turn();c.observe_started(active)
            if cause=="disconnect":c.disconnected()
            else:c.suspend_execution()
            self.assertEqual(c.turn_id,"a")
            self.assertFalse(c.execution.can_stop or c.execution.can_interact)
            self.assertFalse(c.observe_started(active))
            self.assertFalse(c.observe_completed(ended))
            self.assertFalse(c.can_checkpoint(ended,assigned=True))
            self.assertTrue(c.busy and c.verification_required and "a" in c.awaiting_history)
            self.assertEqual(c.terminal_outcomes["a"],"interrupted")
            with self.assertRaises(RuntimeError):c.begin_submission()
            c.disconnected()
            self.assertTrue(c.busy and not c.execution.can_stop)

    def test_inline_and_paginated_identities_are_equivalent(self):
        from session_controller import SessionController,TERMINAL
        for outcome in TERMINAL:
            old={"id":"old","status":outcome}
            for inline in (True,False):
                with self.subTest(outcome=outcome,inline=inline):
                    c=SessionController()
                    c.hydrate({"id":"thread","status":{"type":"idle"},"turns":[old] if inline else []})
                    if not inline:self.assertTrue(c.remember_page("thread",[old]))
                    c.begin_turn()
                    self.assertFalse(c.observe_completed(old))
                    self.assertFalse(c.observe_identity("old",request=True))
                    self.assertFalse(c.observe_started(dict(old,status="inProgress")))
                    self.assertTrue(c.busy and not c.execution.can_stop)
                    self.assertFalse(c.can_checkpoint(old))
                    c.observe_started({"id":"current","status":"inProgress"})
                    self.assertTrue(c.execution.can_interact)
                    self.assertFalse(c.observe_completed(old))
                    self.assertEqual(c.turn_id,"current")
                    self.assertTrue(c.observe_completed({"id":"current","status":"completed"}))
                    c.select("elsewhere");self.assertNotIn("old",c.finished)

    def test_history_page_is_atomic_scoped_and_passive(self):
        from session_controller import SessionController
        from execution_evidence import validated_page
        c=SessionController();c.select("a")
        old={"id":"old","status":"completed"}
        self.assertFalse(c.remember_page("b",[old]))
        for invalid in (dict(old,threadId="b"),dict(old,status="unknown"),dict(old,id=""),
                        {"id":"bad","status":[]},dict(old)):
            with self.assertRaises(ValueError):c.remember_page("a",[old,invalid])
            self.assertNotIn("old",c.finished)
        for result in ({"data":[old],"threadId":"b"},{"data":[old],"nextCursor":7},
                       {"data":[old]*13},{"data":[old],"nextCursor":""}):
            with self.assertRaises(ValueError):validated_page(result,"a",12)
        c.begin_turn();c.observe_started({"id":"live","status":"inProgress"})
        c.remember_page("a",[old,{"id":"live","status":"completed"},{"id":"phantom","status":"inProgress"}])
        self.assertEqual(set(c.finished),{"old"})
        self.assertTrue(c.execution.can_interact and c.turn_id=="live")
        self.assertTrue(c.observe_completed({"id":"live","status":"interrupted"}))

    def test_anonymous_completion_never_establishes_submission_identity(self):
        from session_controller import SessionController
        c=SessionController();c.select("t");c.begin_turn()
        self.assertFalse(c.observe_completed({"id":"different","status":"completed"}))
        self.assertTrue(c.busy and not c.execution.can_stop)
        self.assertTrue(c.observe_started({"id":"actual","status":"inProgress"}))
        self.assertTrue(c.execution.can_interact)
        c.require_recheck("next")
        self.assertFalse(c.execution.can_stop)
        self.assertFalse(c.can_checkpoint({"id":"different","status":"completed"},assigned=True))

    def test_request_evidence_survives_disconnect_without_ownership(self):
        from session_controller import SessionController
        from execution_evidence import unresolved_events
        c=SessionController();c.select("t")
        request={"id":81,"method":"item/tool/requestUserInput","params":{"threadId":"t","turnId":"a"}}
        resolved={"method":"serverRequest/resolved","params":{"threadId":"t","turnId":"a","requestId":81}}
        self.assertEqual(list(unresolved_events([request,resolved])),[resolved])
        c.defer_requests([request,{**request,"params":{"threadId":"other","turnId":"b"}}])
        c.disconnected()
        self.assertTrue(c.busy and not c.execution.can_stop)
        self.assertEqual(c.evidence.requests,{"a"})
        c.select("elsewhere")
        self.assertFalse(c.busy)

    def test_active_turn_and_stale_events(self):
        from session_controller import SessionController
        c=SessionController();c.select("thread");g=c.begin_turn()
        self.assertTrue(c.busy)
        self.assertTrue(c.observe_started({"id":"one","status":"inProgress"}))
        c.start_failed(g,True)
        self.assertTrue(c.busy);self.assertEqual(c.turn_id,"one")
        self.assertFalse(c.observe_completed({"id":"other","status":"completed"}))
        self.assertTrue(c.observe_completed({"id":"one","status":"completed"}))
        self.assertFalse(c.busy)
        g2=c.begin_turn();self.assertNotEqual(g,g2)
        self.assertFalse(c.observe_started({"id":"one","status":"inProgress"}))
        c.start_failed(g,True);self.assertTrue(c.busy)
        self.assertTrue(c.observe_started({"id":"two","status":"inProgress"}))
        self.assertFalse(c.observe_completed({"id":"one","status":"completed"}))
        self.assertEqual(c.turn_id,"two")

    def test_interleaved_foreground_evidence_never_exposes_workspace(self):
        from itertools import permutations
        from session_controller import SessionController,execution_identity
        from interaction import QUESTION_METHOD
        from permission_policy import COMMAND_APPROVAL,FILE_APPROVAL,PERMISSION_APPROVAL
        for method in (COMMAND_APPROVAL,FILE_APPROVAL,PERMISSION_APPROVAL,QUESTION_METHOD):
            for order in permutations(("start","request","completion","disconnect")):
                if order.index("completion")<min(order.index("start"),order.index("request")):continue
                with self.subTest(method=method,order=order):
                    c=SessionController();c.select("thread");c.begin_turn()
                    c.observe_started({"id":"A","status":"inProgress"})
                    seen=False
                    for event in order:
                        if event=="start":
                            c.observe_started({"id":"B","status":"inProgress"});seen=True
                        elif event=="request":
                            request={"id":1,"method":method,"params":{"threadId":"thread","turnId":"B"}}
                            self.assertTrue(c.observe_identity(execution_identity(request),request=True))
                            seen=True
                        elif event=="completion":
                            self.assertFalse(c.observe_completed({"id":"A","status":"interrupted"}))
                        else:c.disconnected()
                        self.assertTrue(c.busy)
                        if seen:
                            self.assertIsNone(c.turn_id)
                            self.assertIn("B",c.pending_turns)
                            with self.assertRaises(RuntimeError):c.begin_turn()
                    self.assertEqual(c.pending_turns,{"B"})
                    self.assertEqual(c.excluded_turns,{"A","B"})

    def test_expected_request_and_finished_identity_leave_current_turn_intact(self):
        from session_controller import SessionController,execution_identity
        c=SessionController();c.select("thread");c.begin_turn()
        self.assertFalse(c.observe_identity("A",request=True))
        self.assertTrue(c.observe_started({"id":"A","status":"inProgress"}))
        self.assertTrue(c.observe_completed({"id":"A","status":"completed"}))
        c.begin_turn();c.observe_started({"id":"B","status":"inProgress"})
        for ident in ("A","B",None):
            self.assertFalse(c.observe_identity(ident,request=True))
            self.assertEqual(c.turn_id,"B")
        for event in ({"method":"thread/tokenUsage/updated","params":{"turnId":"C"}},
                      {"id":5,"result":{"turnId":"C"}}):
            self.assertIsNone(execution_identity(event))

    def test_retained_foreground_status_is_scoped_to_one_selection(self):
        from session_controller import SessionController,TERMINAL
        for outcome in TERMINAL:
            c=SessionController();c.select("thread");c.begin_turn()
            c.observe_started({"id":"A","status":"inProgress"})
            c.begin_operation("reconcile","thread");c.retain_terminal("A",outcome)
            for _ in range(3):
                c.disconnected();c.hydrate({"id":"thread","status":{"type":"idle"}})
                self.assertTrue(c.busy)
                self.assertEqual(c.terminal_outcomes,{"A":outcome})
                self.assertFalse(c.can_checkpoint({"id":"A","status":outcome},assigned=True))
                self.assertFalse(c.observe_started({"id":"A","status":"inProgress"}))
            c.retain_terminal("A","failed" if outcome!="failed" else "completed")
            self.assertEqual(c.terminal_outcomes["A"],outcome)
            self.assertIn("A",c.excluded_turns)
            c.select("elsewhere")
            self.assertFalse(c.terminal_outcomes or c.awaiting_history or c.busy)

    def test_new_foreground_execution_outlives_late_completion(self):
        from session_controller import SessionController
        for before_id in (False,True):
            with self.subTest(before_id=before_id):
                c=SessionController();c.select("thread");c.begin_turn()
                c.observe_started({"id":"A","status":"inProgress"})
                if before_id:
                    c.observe_runtime("idle");c.observe_runtime("active")
                else:
                    c.observe_started({"id":"B","status":"inProgress"})
                self.assertFalse(c.observe_completed({"id":"A","status":"interrupted"}))
                self.assertTrue(c.busy)
                self.assertIsNone(c.turn_id)
                self.assertEqual(c.phase,"uncertain")
                c.disconnected()
                c.hydrate({"id":"thread","status":{"type":"idle"}})
                self.assertTrue(c.busy)
                with self.assertRaises(RuntimeError):c.begin_turn()
                c.observe_started({"id":"B","status":"inProgress"})
                self.assertIn("B",c.pending_turns)
                self.assertIn("A",c.excluded_turns)

    def test_foreground_initial_activity_and_duplicate_notices(self):
        from session_controller import SessionController
        c=SessionController();c.select("thread");c.begin_turn()
        c.observe_runtime("idle");c.observe_runtime("active")
        c.observe_started({"id":"A","status":"inProgress"})
        c.observe_runtime("active");c.observe_runtime("idle")
        self.assertTrue(c.observe_completed({"id":"A","status":"completed"}))
        self.assertFalse(c.busy)
        self.assertFalse(c.observe_started({"id":"A","status":"inProgress"}))

    def test_definite_failure_versus_uncertain_delivery(self):
        from session_controller import SessionController
        c=SessionController();c.select("thread");g=c.begin_turn()
        c.start_failed(g,True);self.assertFalse(c.busy)
        g=c.begin_turn();c.start_failed(g,False)
        self.assertTrue(c.busy);self.assertEqual(c.phase,"uncertain")
        with self.assertRaises(RuntimeError):c.begin_turn()

    def test_resume_disconnect_and_reconcile(self):
        from session_controller import SessionController
        c=SessionController()
        active={"id":"thread","status":{"type":"active"},"turns":[{"id":"one","status":"inProgress"}]}
        c.hydrate(active);self.assertEqual(c.turn_id,"one");self.assertTrue(c.busy)
        c.disconnected();self.assertEqual(c.thread_id,"thread")
        self.assertEqual(c.turn_id,"one");self.assertTrue(c.busy)
        c.hydrate(active);self.assertEqual(c.phase,"running")
        c.hydrate({"id":"thread","status":{"type":"idle"},"turns":[{"id":"one","status":"inProgress"}]})
        self.assertFalse(c.busy);self.assertIsNone(c.turn_id)
        c.hydrate({"id":"thread","status":{"type":"active"},"turns":[]})
        self.assertTrue(c.busy);self.assertIsNone(c.turn_id)
        c.begin_operation("reconcile","thread");c.disconnected()
        self.assertEqual(c.thread_id,"thread");self.assertTrue(c.busy)

    def test_writer_conflicts_are_exact_and_scoped(self):
        from session_controller import SessionController,writer_resume_error
        target="12345678-1234-7000-8000-123456789abc"
        message=f"thread {target} already has an active writer"
        self.assertTrue(writer_resume_error(message,target))
        self.assertTrue(writer_resume_error("thread/resume: "+message,target))
        for other in (message+".",message+" for a different thread",message.replace(target,target[:-1]+"d"),
                      "thread already has an active writer",None):
            self.assertFalse(writer_resume_error(other,target))
        self.assertFalse(writer_resume_error("thread x already has an active writer","x"))
        session=SessionController()
        for reset in (lambda:session.select(None),lambda:session.begin_operation("start"),session.disconnected):
            session.writer_target=target
            reset()
            self.assertIsNone(session.writer_target)

    def test_archive_detection_only_matches_the_requested_thread(self):
        from session_controller import archived_resume_error
        self.assertTrue(archived_resume_error("Thread is archived","A"))
        self.assertTrue(archived_resume_error("session A is archived. Run unarchive first.","A"))
        for message in ("session B is archived.","Session A is not archived","Cannot read archived sessions"):
            self.assertFalse(archived_resume_error(message,"A"))

    def test_archived_recovery_is_locked_and_only_idle_source_can_open_copy(self):
        from session_controller import SessionController
        c=SessionController();c.select("idle-source");c.disconnected();c.mark_archived()
        self.assertTrue(c.busy and c.archived_copy_can_open)
        with self.assertRaises(RuntimeError):c.begin_turn()
        self.assertFalse(c.observe_started({"id":"unexpected","status":"inProgress"}))
        self.assertFalse(c.archived_copy_can_open)
        self.assertFalse(c.observe_completed({"id":"unexpected","status":"completed"}))
        self.assertTrue(c.busy and c.phase=="archived")
        c.hydrate({"id":"idle-source","status":{"type":"idle"}})
        self.assertFalse(c.busy)
        c.select("active-source");c.begin_turn();c.observe_started({"id":"old","status":"inProgress"})
        c.disconnected();c.mark_archived()
        self.assertTrue(c.busy and not c.archived_copy_can_open)
        self.assertFalse(c.observe_completed({"id":"old","status":"completed"}))
        self.assertTrue(c.busy)
        c.disconnected();c.mark_archived()
        self.assertFalse(c.archived_copy_can_open)

    def test_unsent_recovery_requires_fresh_identity_and_no_delivery_attempt(self):
        from session_controller import SessionController
        c=SessionController();c.select("fresh");c.mark_fresh()
        c.begin_operation("snapshot");c.disconnected()
        self.assertTrue(c.busy);self.assertTrue(c.abandon_unsent())
        self.assertFalse(c.busy);self.assertTrue(c.replacement_required)
        with self.assertRaises(RuntimeError):c.begin_turn()
        c.select("replacement");c.mark_fresh()
        c.begin_turn();c.disconnected()
        self.assertFalse(c.abandon_unsent());self.assertTrue(c.busy)
        c.select("legacy");c.disconnected();self.assertFalse(c.abandon_unsent())
        c.select("external");c.mark_fresh();c.observe_activity()
        c.disconnected();self.assertFalse(c.abandon_unsent())

    def test_first_prompt_rejection_is_distinct_from_uncertain_delivery(self):
        from session_controller import SessionController
        c=SessionController();c.select("fresh");c.mark_fresh();g=c.begin_turn()
        c.start_failed(g,True);self.assertTrue(c.rejected_first)
        c.disconnected();self.assertTrue(c.abandon_unsent());self.assertTrue(c.replacement_required)
        c.select("retry");c.mark_fresh();c.start_failed(c.begin_turn(),True)
        c.start_failed(c.begin_turn(),False);c.disconnected();self.assertFalse(c.abandon_unsent())
        c.select("live");c.mark_fresh();g=c.begin_turn()
        c.observe_started({"id":"actual","status":"inProgress"});c.start_failed(g,True)
        c.disconnected();self.assertFalse(c.abandon_unsent())

    def test_draft_recovery_metadata_and_workspace_keys(self):
        from session_controller import DraftStore
        d=DraftStore();a=d.key("/tmp/a","empty");new=d.key("/tmp/a",None);b=d.key("/tmp/b","other")
        d.save(a,"Recovered");d.save(new,"Unrelated");d.save(b,"Other workspace")
        d.remember_recovery(a,"replacement")
        attach=d.key("/tmp/a","attachment-only")
        self.assertEqual(set(d.keys("/tmp/a",{attach:("file",)})),{a,new,attach})
        self.assertEqual(d.recovery[a],"replacement")
        dest=d.key("/tmp/a","replacement");d.move(a,dest)
        self.assertEqual(d.load(dest),"Recovered");self.assertNotIn(a,d.recovery)
        self.assertEqual(d.load(new),"Unrelated");self.assertEqual(d.load(b),"Other workspace")

    def test_drafts_and_absolute_paths(self):
        from session_controller import DraftStore,is_reference_slash_command
        from catalog import STARTER
        d=DraftStore()
        with tempfile.TemporaryDirectory() as root:
            a=Path(root)/"a";b=Path(root)/"b"
            k=d.key(a,None);d.save(k,"draft A")
            d.save(d.key(b,None),"draft B")
            self.assertEqual(d.load(d.key(a,None)),"draft A")
            self.assertEqual(d.load(d.key(a,"one")),"")
            d.move(k,d.key(a,"one"))
            self.assertEqual(d.load(k),"")
            self.assertEqual(d.load(d.key(a,"one")),"draft A")
            self.assertEqual(d.load(d.key(b,None)),"draft B")
        for text in ("/home/jaco/project review this","/srv/app","/status/file","/home"):
            self.assertFalse(is_reference_slash_command(text,STARTER))
        self.assertTrue(is_reference_slash_command("/status",STARTER))
        self.assertTrue(is_reference_slash_command("/plan fix this",STARTER))


class AgentActivityTests(unittest.TestCase):
    def setUp(self):
        from agent_activity import TurnActivity
        self.m=TurnActivity(("/tmp/project","thread"),"Review project",observed=True)
        self.m.bind({"id":"turn","startedAt":10},"running")

    def event(self,method,**params):
        return self.m.event(method,{"threadId":"thread","turnId":"turn",**params})

    def test_reject_foreign_activity_before_mutating_the_inspector(self):
        item=dict(id="cmd",type="commandExecution",exitCode=1,status="failed")
        self.m.hydrate_items(dict(id="turn",items=[item,dict(item,id="other",threadId="wrong")]))
        self.assertFalse(self.m.operations)
        self.assertTrue(self.m.checkpoint_details_pending)
        self.assertFalse(self.event("item/completed",item=dict(item,turnId="other")))
        self.assertFalse(self.m.operations)

    def test_scoping_and_terminal_output(self):
        from agent_activity import MAX_OUTPUT
        self.assertFalse(self.event("item/started",threadId="other",item={"id":"bad","type":"commandExecution"}))
        self.assertFalse(self.event("item/started",turnId="old",item={"id":"bad","type":"commandExecution"}))
        self.event("item/started",item={"id":"c","type":"commandExecution","command":"echo fixture","status":"inProgress"})
        self.event("item/commandExecution/outputDelta",itemId="c",delta="x"*(MAX_OUTPUT+10)+"tail")
        op=self.m.operations["c"]
        self.assertEqual(len(op.output),MAX_OUTPUT);self.assertTrue(op.output_truncated)
        self.assertTrue(op.output.endswith("tail"))
        self.event("item/completed",item={"id":"c","type":"commandExecution","status":"completed","aggregatedOutput":"finished","exitCode":0,"durationMs":100})
        self.event("item/commandExecution/outputDelta",itemId="c",delta="late")
        self.m.hydrate_items({"id":"turn","items":[{"id":"c","type":"commandExecution","aggregatedOutput":"stale"}]})
        self.assertEqual(op.output,"finished");self.assertEqual(op.duration(),.1)
        self.assertEqual(self.m.command_counts(),(1,1,0))
        self.event("item/completed",item={"id":"bad","type":"commandExecution","status":"failed","exitCode":2})
        self.assertEqual(self.m.command_counts(),(2,1,1))
        self.event("item/completed",item={"id":"private","type":"reasoning","content":["must not retain"]})
        self.assertNotIn("private",self.m.operations)
        self.m.bind({"id":"turn","startedAt":10,"completedAt":15},"completed")
        self.assertEqual(self.m.elapsed(),5)

    def test_plan_and_reported_diff_are_snapshots(self):
        from agent_activity import diff_summary
        self.event("turn/plan/updated",plan=[{"step":"Inspect","status":"inProgress"}])
        self.event("turn/plan/updated",plan=[{"step":"Inspect","status":"completed"},{"step":"Edit","status":"pending"}])
        self.assertEqual(self.m.plan,[("Inspect","completed"),("Edit","pending")])
        diff="diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n"
        self.event("turn/diff/updated",diff=diff+"+extra\n")
        self.event("turn/diff/updated",diff=diff)
        self.assertEqual(self.m.diff,diff);self.assertEqual(diff_summary(diff),(["a"],1,1))
        changes=[{"path":"a","kind":{"type":"update"},"diff":diff}]
        self.event("item/started",item={"id":"p","type":"fileChange","status":"inProgress","changes":changes})
        self.assertEqual(self.m.reported_paths(),{"/tmp/project/a"})
        self.assertFalse(self.m.reported_paths(completed_only=True))
        self.event("item/fileChange/patchUpdated",itemId="p",changes=[{"path":"b","kind":{"type":"add"},"diff":"+b"}])
        self.event("item/completed",item={"id":"p","type":"fileChange","status":"completed","changes":changes})
        self.assertEqual(self.m.reported_paths(completed_only=True),{"/tmp/project/a"})
        self.event("item/fileChange/patchUpdated",itemId="p",changes=[])
        self.assertEqual(self.m.reported_paths(completed_only=True),{"/tmp/project/a"})

    def test_interrupted_turn_does_not_confirm_unfinished_patch(self):
        changes=[{"path":"possibly-unapplied","kind":{"type":"add"},"diff":"+proposal"}]
        self.event("item/started",item={"type":"fileChange","id":"proposal","status":"inProgress","changes":changes})
        self.m.bind({"id":"turn","status":"interrupted"},"interrupted")
        self.assertEqual(self.m.operations["proposal"].status,"uncertain")
        self.assertFalse(self.m.reported_paths(completed_only=True))
        self.m.hydrate_items({"id":"turn","status":"interrupted","items":[{"type":"fileChange","id":"proposal","status":"inProgress","changes":changes}]})
        self.assertFalse(self.m.reported_paths(completed_only=True))
        self.m.hydrate_items({"id":"turn","status":"interrupted","items":[{"type":"fileChange","id":"proposal","status":"completed","changes":changes}]})
        self.assertEqual(self.m.reported_paths(completed_only=True),{"/tmp/project/possibly-unapplied"})

    def test_workspace_observations_distinguish_preexisting_and_unattributed_changes(self):
        import subprocess
        from agent_snapshot import snapshot_workspace,compare_snapshots
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def git(*args):subprocess.run(["git","-C",d,*args],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            git("init");git("config","user.name","Fixture");git("config","user.email","fixture@example.invalid")
            for name in ("pre","same","clear"):(root/name).write_text("base")
            git("add",".");git("commit","-m","baseline")
            for name in ("pre","same","clear"):(root/name).write_text("dirty")
            before=snapshot_workspace(root)
            self.assertTrue(before.available);self.assertFalse(before.partial)
            (root/"pre").write_text("other");(root/"agent").write_text("agent reported")
            (root/"unknown").write_text("unknown");(root/"clear").write_text("base")
            current=snapshot_workspace(root)
            self.assertTrue(current.available);self.assertFalse(current.partial)
            c=compare_snapshots(before,current,{str(root/"agent"),str(root/"pre")})
            self.assertTrue(c.comparable)
            self.assertEqual(set(c.changed),{str(root/"agent"),str(root/"pre")})
            self.assertEqual(c.unchanged,[str(root/"same")]);self.assertEqual(c.cleared,[str(root/"clear")])
            self.assertEqual(c.unattributed,[str(root/"unknown")])
            self.assertFalse(compare_snapshots(None,current,{str(root/"agent")}).comparable)
            before.partial=True
            c=compare_snapshots(before,current,{str(root/"agent")})
            self.assertIn(str(root/"agent"),c.uncertain);self.assertNotIn(str(root/"agent"),c.changed)


class TurnInteractionTests(unittest.TestCase):
    def test_attachment_inputs_and_validation(self):
        from interaction import attachment,build_input,display_input,validate_attachments,MAX_IMAGE_BYTES
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/"source with spaces.py";source.write_text("PRIVATE CONTENT")
            image=root/"fixture.png";image.write_bytes(b"fixture-image")
            refs=(attachment(source),attachment(image))
            payload=build_input("Inspect attachments",refs)
            self.assertEqual(payload[1],{"type":"localImage","path":str(image)})
            self.assertIn(str(source),payload[0]["text"])
            self.assertNotIn("PRIVATE CONTENT",payload[0]["text"])
            self.assertIn("[Image attachment]",display_input(payload))
            self.assertNotIn("data:image",display_input([{"type":"image","url":"data:image/png;base64,secret"}]))
            self.assertEqual(len(validate_attachments((refs[0],refs[0]))),1)
            with self.assertRaises(ValueError):attachment(root)
            with self.assertRaises(ValueError):build_input("",())
            image.unlink()
            with self.assertRaises(OSError):build_input("Review",refs)
            image.touch()
            with image.open("wb") as f:f.truncate(MAX_IMAGE_BYTES+1)
            with self.assertRaises(ValueError):attachment(image)

    def test_question_response_explicit_options_and_secret(self):
        from interaction import parse_questions,question_response
        raw={"questions":[{"id":"choice","header":"Approach","question":"Choose","options":[{"label":"A","description":"First"},{"label":"B","description":"Second"}],"isOther":False,"isSecret":False},
            {"id":"text","header":"Input","question":"Provide input","options":None,"isOther":True,"isSecret":True}]}
        questions=parse_questions(raw)
        self.assertTrue(questions[1].secret)
        with self.assertRaises(ValueError):question_response(questions,{"choice":"A"})
        with self.assertRaises(ValueError):question_response(questions,{"choice":"C","text":"example"})
        with self.assertRaises(ValueError):question_response(questions,{"choice":"A","text":""})
        self.assertEqual(question_response(questions,{"choice":"B","text":" exact "}),
                         {"answers":{"choice":{"answers":["B"]},"text":{"answers":[" exact "]}}})
        raw["questions"].append(raw["questions"][0])
        with self.assertRaises(ValueError):parse_questions(raw)



class IntegrationsTests(unittest.TestCase):
    def configuration(self):
        user={"type":"user","file":"/tmp/config.toml","profile":None}
        project={"type":"project","dotCodexFolder":"/tmp/project/.codex"}
        base={"local":{"command":"/bin/true","args":["dummy-secret-arg"],"env":{"EXAMPLE":"dummy-secret-env"}},
              "remote":{"url":"https://user:dummy-secret-url@example.invalid/mcp?q=secret","enabled":False,"bearer_token_env_var":"TOKEN"},
              "layered":{"command":"/bin/true"}}
        override={"layered":{"enabled":False},"inherited":{"url":"https://other.invalid/mcp"}}
        return {"config":{"mcp_servers":{**base,**override,"layered":{**base["layered"],**override["layered"]}}},
            "origins":{"mcp_servers.local.command":{"name":user,"version":"v1"}},
            "layers":[{"name":user,"version":"v1","config":{"mcp_servers":base},"disabledReason":None},
                      {"name":project,"version":"v2","config":{"mcp_servers":override},"disabledReason":None}]}

    def test_config_projection_and_version_checked_edits(self):
        from integrations_model import config_view,write_params
        view=config_view(self.configuration());servers={s.name:s for s in view.servers}
        self.assertNotIn("dummy-secret",repr(view))
        self.assertEqual(servers["remote"].origin,"https://example.invalid")
        self.assertTrue(servers["local"].editable);self.assertFalse(servers["inherited"].editable)
        self.assertFalse(servers["layered"].editable)
        method,params=write_params(view,"local",{"enabled":False})
        self.assertEqual(method,"config/batchWrite");self.assertEqual(params["expectedVersion"],"v1")
        self.assertEqual(params["edits"],[{"keyPath":"mcp_servers.local.enabled","value":False,"mergeStrategy":"replace"}])
        self.assertNotIn("dummy-secret",repr(params))
        with self.assertRaises(ValueError):write_params(view,"inherited",remove=True)
        with self.assertRaises(ValueError):write_params(view,"layered",{"enabled":True})
        with self.assertRaises(ValueError):write_params(view,"local",{"url":"https://example.invalid"})
        with self.assertRaises(ValueError):write_params(view,"local",{"command":"/usr/bin/python3"})
        with self.assertRaises(ValueError):write_params(view,"local",{"args":["other-script"]})
        with self.assertRaises(ValueError):write_params(view,"remote",{"url":"https://other.invalid/mcp"})
        self.assertEqual(write_params(view,"remote",{"url":"https://example.invalid/mcp"})[0],"config/batchWrite")
        with self.assertRaises(ValueError):write_params(view,"remote",{"url":"https://example.invalid","enabled":False},add=True)
        with self.assertRaises(ValueError):write_params(view,"bad.name",{"enabled":False},add=True)
        with self.assertRaises(ValueError):write_params(view,"fresh",{"enabled":True},add=True)
        _,params=write_params(view,"fresh",{"url":"https://example.invalid","enabled":False},add=True)
        self.assertEqual(params["value"]["enabled"],False)
        _,params=write_params(view,"local",remove=True);self.assertIsNone(params["value"])

    def test_endpoint_and_command_validation(self):
        from integrations_model import validate_url,command_value,command_args,environment_names
        self.assertEqual(validate_url("http://127.0.0.1:8080/mcp"),"http://127.0.0.1:8080/mcp")
        self.assertEqual(validate_url("https://example.invalid/oauth?state=opaque",authorization=True),"https://example.invalid/oauth?state=opaque")
        for unsafe in ("http://example.invalid/mcp","file:///etc/passwd","https://user:secret@example.invalid","https://example.invalid/mcp?token=secret"):
            with self.assertRaises(ValueError):validate_url(unsafe)
        self.assertEqual(command_args('one "two words"'),["one","two words"])
        self.assertEqual(command_value("/usr/bin/python3"),"/usr/bin/python3")
        with self.assertRaises(ValueError):command_value("python3 script.py")
        with self.assertRaises(ValueError):environment_names("TOKEN=secret")

    def test_skill_projection_and_native_input(self):
        from integrations_model import skills_view
        from interaction import build_input,display_input
        fixture={"data":[{"cwd":"/tmp/workspace","skills":[{"name":"fixture","path":"/tmp/s/SKILL.md","description":"Fixture skill","scope":"repo","enabled":True,"pluginId":None}],"errors":[]}]}
        skills,errors,limited=skills_view(fixture,"/tmp/workspace")
        self.assertEqual(len(skills),1);self.assertTrue(skills[0].enabled)
        self.assertEqual(build_input("Use",(),(skills[0].ref,skills[0].ref))[1:],[{"type":"skill","name":"fixture","path":"/tmp/s/SKILL.md"}])
        self.assertIn("[Skill: fixture]",display_input(build_input("Use",(),(skills[0].ref,))))
        with self.assertRaises(ValueError):skills_view(fixture,"/tmp/another")

if __name__ == "__main__":
    unittest.main()
