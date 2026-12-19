"""Render Markdown as native GTK text tags; never interpret HTML or fetch resources."""
try:
    from markdown_it import MarkdownIt
except ImportError:
    MarkdownIt = None

try:
    from pygments.lexers import get_lexer_by_name
    from pygments.token import Token
except ImportError:
    get_lexer_by_name=None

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
                emit((t.info.strip().split()[0] if t.info.strip() else "code")+"\n","md_code_label")
                emit(t.content if t.content.endswith("\n") else t.content+"\n","md_block");paragraph()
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
    for level,scale in enumerate((1.42,1.24,1.12,1.04,1.0,1.0),1):
        buffer.create_tag("md_h"+str(level),weight=700,scale=scale,pixels_above_lines=10,pixels_below_lines=3)
    buffer.create_tag("md_bold",weight=700)
    buffer.create_tag("md_italic",style=Pango.Style.ITALIC)
    buffer.create_tag("md_strike",strikethrough=True)
    buffer.create_tag("md_code",family="monospace",weight=600)
    buffer.create_tag("md_block",family="monospace",left_margin=14,right_margin=14,pixels_above_lines=2,pixels_below_lines=2)
    buffer.create_tag("md_code_label",family="monospace",scale=0.82,weight=700,left_margin=14,right_margin=14,pixels_above_lines=6,pixels_below_lines=2)
    buffer.create_tag("md_quote",style=Pango.Style.ITALIC,left_margin=14)
    buffer.create_tag("md_link",underline=Pango.Underline.SINGLE)
    buffer.create_tag("md_link_url",scale=0.86)
    buffer.create_tag("md_rule",scale=0.75)
    buffer.create_tag("md_table",family="monospace",scale=0.92)
    refresh_markdown_palette(buffer,True)

def refresh_markdown_palette(buffer,create=False):
    from gi.repository import Adw
    from ui_theme import palette as theme_palette
    dark=Adw.StyleManager.get_default().get_dark()
    p=theme_palette(dark)
    tt=buffer.get_tag_table()
    # Apply icon-matched syntax colors
    for name,color in p["syntax"].items():
        tag=tt.lookup(name)
        if tag:tag.set_property("foreground",color)
        elif create:buffer.create_tag(name,foreground=color)
    # Apply recessed code block, inline code, quote, rule, and link styling
    for name,props in (
        ("md_code",{"background":p["code_inline_bg"],"foreground":p["accent_hi"] if dark else p["accent"]}),
        ("md_block",{"paragraph_background":p["code_bg"],"foreground":p["fg"]}),
        ("md_code_label",{"paragraph_background":p["elev"],"foreground":p["accent"]}),
        ("md_quote",{"foreground":p["fg2"]}),
        ("md_link",{"foreground":p["info"]}),
        ("md_link_url",{"foreground":p["fg3"]}),
        ("md_rule",{"foreground":p["line_strong"]}),
    ):
        tag=tt.lookup(name)
        if tag:
            for k,v in props.items():tag.set_property(k,v)

def syntax_runs(text,language):
    """Use local Pygments lexers only; preserve exact displayed source."""
    if not get_lexer_by_name or len(text)>200_000:
        yield text,()
        return
    try:lexer=get_lexer_by_name(language)
    except Exception:
        yield text,()
        return
    for _offset,kind,part in lexer.get_tokens_unprocessed(text):
        style=None
        for token,name in ((Token.Comment,"syntax_comment"),(Token.Keyword,"syntax_keyword"),
                           (Token.String,"syntax_string"),(Token.Number,"syntax_number"),
                           (Token.Name.Function,"syntax_function"),(Token.Name.Class,"syntax_function"),
                           (Token.Operator,"syntax_operator")):
            if kind in token:style=name;break
        yield part,(style,) if style else ()

def insert_markdown(buffer,position,message,view=None):
    runs=markdown_runs(message);language="code"
    for i,(text,tags) in enumerate(runs):
        if "md_code_label" in tags:
            language=text.strip()
            if view is not None and i+1<len(runs) and "md_block" in runs[i+1][1]:
                from gi.repository import Gtk
                from qol_ui import accessible
                code=runs[i+1][0]
                buffer.insert_with_tags_by_name(position,text.rstrip("\n")+"  ",*tags)
                anchor=buffer.create_child_anchor(position)
                copy=Gtk.Button(icon_name="edit-copy-symbolic",tooltip_text="Copy code block")
                accessible(copy,"Copy code block");copy.add_css_class("flat");copy.set_focus_on_click(False)
                copy.connect("clicked",lambda b,source=code:b.get_clipboard().set(source))
                view.add_child_at_anchor(copy,anchor)
                buffer.insert(position,"\n")
            else:buffer.insert_with_tags_by_name(position,text,*tags)
        elif "md_block" in tags:
            for part,syntax in syntax_runs(text,language):
                buffer.insert_with_tags_by_name(position,part,*tags,*syntax)
        elif tags:buffer.insert_with_tags_by_name(position,text,*tags)
        else:buffer.insert(position,text)
