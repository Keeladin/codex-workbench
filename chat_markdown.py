"""Render Markdown as native GTK text tags; never interpret HTML or fetch resources."""
try:
    from markdown_it import MarkdownIt
except ImportError:
    MarkdownIt = None

PARSER=MarkdownIt("commonmark",{"html":False}).enable("table").enable("strikethrough") if MarkdownIt else None

def markdown_runs(message):
    """Return (plain text, style names) runs; preserve unsupported text safely."""
    if not PARSER:
        return [(message,())]
    try:
        tokens=PARSER.parse(message)
        runs=[];styles=[];links=[];lists=[];table=False
        def emit(text,*extra):
            if text:runs.append((text,tuple(dict.fromkeys(styles+list(extra)))))
        def endline():
            if runs and not runs[-1][0].endswith("\n"):emit("\n")
        def paragraph():
            if runs:
                if runs[-1][0].endswith("\n\n"):return
                if not runs[-1][0].endswith("\n"):emit("\n")
                emit("\n")
        def add_style(s):styles.append(s)
        def remove_style(s):
            if s in styles:styles.remove(s)
        def inline(children):
            for t in children:
                kind=t.type
                if kind=="text":emit(t.content)
                elif kind=="code_inline":emit(t.content,"md_code")
                elif kind in ("softbreak","hardbreak"):emit("\n")
                elif kind in ("strong_open","em_open","s_open"):add_style({"strong_open":"md_bold","em_open":"md_italic","s_open":"md_strike"}[kind])
                elif kind in ("strong_close","em_close","s_close"):remove_style({"strong_close":"md_bold","em_close":"md_italic","s_close":"md_strike"}[kind])
                elif kind=="link_open":
                    links.append(t.attrGet("href") or "");add_style("md_link")
                elif kind=="link_close":
                    remove_style("md_link")
                    href=links.pop() if links else ""
                    if href and (not runs or runs[-1][0]!=href):emit(" ("+href+")","md_link_url")
                elif kind=="image":emit("[Image: "+(t.content or "image")+"]","md_italic")
                elif t.children:inline(t.children)
                else:emit(t.content)
        for t in tokens:
            kind=t.type
            if kind=="inline":inline(t.children or [])
            elif kind=="heading_open":
                add_style("md_"+t.tag)
            elif kind=="heading_close":
                remove_style("md_"+t.tag);paragraph()
            elif kind=="paragraph_close":
                if not t.hidden and not table and not lists:paragraph()
                elif not table:endline()
            elif kind=="blockquote_open":add_style("md_quote")
            elif kind=="blockquote_close":remove_style("md_quote");paragraph()
            elif kind in ("bullet_list_open","ordered_list_open"):
                lists.append([kind,int(t.attrGet("start") or 1)])
            elif kind in ("bullet_list_close","ordered_list_close"):
                if lists:lists.pop()
                if not lists:paragraph()
            elif kind=="list_item_open":
                endline()
                marker="• "
                if lists and lists[-1][0]=="ordered_list_open":
                    marker=str(lists[-1][1])+". ";lists[-1][1]+=1
                emit("    "*max(0,len(lists)-1)+marker)
            elif kind=="list_item_close":endline()
            elif kind in ("fence","code_block"):
                endline()
                if t.info.strip():emit(t.info.strip().split()[0]+"\n","md_code_label")
                emit(t.content.rstrip("\n")+"\n","md_block");paragraph()
            elif kind=="hr":emit("────────────────────────\n","md_rule");paragraph()
            elif kind=="table_open":table=True;add_style("md_table")
            elif kind=="table_close":table=False;remove_style("md_table");paragraph()
            elif kind=="tr_open":emit("│ ")
            elif kind=="tr_close":endline()
            elif kind in ("th_close","td_close"):
                if kind=="th_close":remove_style("md_bold")
                emit(" │ ")
            elif kind=="th_open":add_style("md_bold")
            elif kind=="thead_close":remove_style("md_bold")
            elif t.content:emit(t.content)
        # The chat owns its inter-message spacing.
        while runs and not runs[-1][0].strip("\n"):runs.pop()
        if runs:runs[-1]=(runs[-1][0].rstrip("\n"),runs[-1][1])
        return runs
    except Exception:
        return [(message,())]

def configure_markdown(buffer):
    from gi.repository import Pango
    for level,scale in enumerate((1.55,1.32,1.16,1.06,1.0,1.0),1):
        buffer.create_tag("md_h"+str(level),weight=700,scale=scale,pixels_above_lines=8)
    buffer.create_tag("md_bold",weight=700)
    buffer.create_tag("md_italic",style=Pango.Style.ITALIC)
    buffer.create_tag("md_strike",strikethrough=True)
    buffer.create_tag("md_code",family="monospace",weight=600)
    buffer.create_tag("md_block",family="monospace",left_margin=18,pixels_above_lines=2)
    buffer.create_tag("md_code_label",family="monospace",scale=0.85,weight=700,left_margin=18)
    buffer.create_tag("md_quote",style=Pango.Style.ITALIC,left_margin=18)
    buffer.create_tag("md_link",underline=Pango.Underline.SINGLE)
    buffer.create_tag("md_link_url",scale=0.88)
    buffer.create_tag("md_rule",scale=0.85)
    buffer.create_tag("md_table",family="monospace",scale=0.94)

def insert_markdown(buffer,position,message):
    for text,tags in markdown_runs(message):
        if tags:buffer.insert_with_tags_by_name(position,text,*tags)
        else:buffer.insert(position,text)
