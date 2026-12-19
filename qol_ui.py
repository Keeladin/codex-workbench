"""Local navigation and accessibility helpers. No model or shell requests."""
from gi.repository import Gtk,Gdk,GLib

MAX_MATCHES=1000
MAX_QUERY=256

def accessible(widget,name,description=None):
    props=[Gtk.AccessibleProperty.LABEL];values=[str(name)]
    if description:props.append(Gtk.AccessibleProperty.DESCRIPTION);values.append(str(description))
    widget.update_property(props,values)
    return widget

def name_controls(root):
    if isinstance(root,(Gtk.Button,Gtk.ToggleButton,Gtk.MenuButton)):
        if not root.get_label() and root.get_tooltip_text():accessible(root,root.get_tooltip_text())
    elif isinstance(root,(Gtk.Entry,Gtk.SearchEntry)):
        placeholder=root.get_property("placeholder-text")
        if placeholder:accessible(root,placeholder)
    child=root.get_first_child()
    while child:
        name_controls(child);child=child.get_next_sibling()

def matches(buffer,query,limit=MAX_MATCHES):
    if not query or len(query)>MAX_QUERY:return [],False
    pos=buffer.get_start_iter();flags=Gtk.TextSearchFlags.TEXT_ONLY|Gtk.TextSearchFlags.CASE_INSENSITIVE
    found=[]
    while len(found)<limit+1:
        pair=pos.forward_search(query,flags,None)
        if pair is None:break
        start,end=pair
        if end.get_offset()<=pos.get_offset():break
        found.append((start.get_offset(),end.get_offset()));pos=end
    return found[:limit],len(found)>limit

def icon_button(icon,title,callback):
    b=Gtk.Button(icon_name=icon,tooltip_text=title)
    b.add_css_class("flat");accessible(b,title);b.connect("clicked",callback)
    return b

class ConversationFind(Gtk.Box):
    """Debounced find of loaded text only; at most 1000 nonoverlapping matches."""
    def __init__(self,owner):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL,spacing=4)
        self.owner=owner;self.buffer=owner.buffer;self.view=owner.transcript
        self.pending=0;self.ranges=[];self.index=-1;self.truncated=False;self.query=""
        self.last_focus=None;self.anchor=None;self.closed=False
        self.all_tag=self.buffer.create_tag("find_match",background="#5e4621",foreground="#ffe9be")
        self.current_tag=self.buffer.create_tag("find_current",background="#e99b55",foreground="#18130d")
        self.entry=Gtk.SearchEntry(placeholder_text="Find in loaded conversation",hexpand=True)
        accessible(self.entry,"Find in loaded conversation","Enter advances; Shift+Enter goes back. Escape closes search.")
        self.entry.connect("search-changed",self.query_changed);self.entry.connect("stop-search",lambda *_:self.hide_find())
        self.entry.connect("activate",lambda *_:self.navigate(1))
        keys=Gtk.EventControllerKey.new();keys.connect("key-pressed",self.key);self.entry.add_controller(keys)
        self.append(self.entry)
        self.status=Gtk.Label(label="");self.status.add_css_class("dim-label");self.append(self.status)
        self.prev=icon_button("go-up-symbolic","Previous match (Shift+Enter)",lambda *_:self.navigate(-1));self.append(self.prev)
        self.next=icon_button("go-down-symbolic","Next match (Enter)",lambda *_:self.navigate(1));self.append(self.next)
        self.append(icon_button("window-close-symbolic","Close conversation search (Escape)",lambda *_:self.hide_find()))
        self.changed_signal=self.buffer.connect("changed",self.buffer_changed)
        self.prev.set_sensitive(False);self.next.set_sensitive(False);self.set_visible(False)

    def key(self,_ctrl,key,_code,mods):
        if key==Gdk.KEY_Escape:self.hide_find();return True
        if key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter) and mods&Gdk.ModifierType.SHIFT_MASK:self.navigate(-1);return True
        return False
    def show_find(self):
        if not self.get_visible():self.last_focus=self.owner.get_focus()
        self.set_visible(True);self.entry.grab_focus();self.entry.select_region(0,-1)
        self.rebuild(scroll=False)
    def cancel_pending(self):
        if self.pending:GLib.source_remove(self.pending);self.pending=0
    def clear_tags(self):
        for tag in (self.all_tag,self.current_tag):self.buffer.remove_tag(tag,self.buffer.get_start_iter(),self.buffer.get_end_iter())
        if self.anchor:
            if not self.anchor.get_deleted():self.buffer.delete_mark(self.anchor)
            self.anchor=None
    def hide_find(self,restore_focus=True):
        self.cancel_pending();self.clear_tags();self.ranges=[];self.index=-1;self.set_visible(False)
        if restore_focus:
            previous=self.last_focus
            if previous is not None and previous.get_root() is self.owner and previous.is_sensitive() and previous.get_mapped():previous.grab_focus()
            else:self.owner.prompt.grab_focus()
        self.last_focus=None
    def reset_context(self):
        self.hide_find(False);self.entry.set_text("");self.query="";self.status.set_text("")
    def query_changed(self,*_):
        if self.get_visible():self.schedule()
    def buffer_changed(self,*_):
        if self.get_visible() and self.entry.get_text():self.schedule()
    def schedule(self):
        if not self.pending and not self.closed:self.pending=GLib.timeout_add(160,self.timer)
    def timer(self):
        self.pending=0
        if self.get_visible() and not self.closed:self.rebuild(scroll=self.entry.get_text()!=self.query)
        return False
    def rebuild(self,scroll=False):
        self.cancel_pending()
        query=self.entry.get_text();same=query==self.query;self.query=query
        old=self.buffer.get_iter_at_mark(self.anchor).get_offset() if same and self.anchor and not self.anchor.get_deleted() else None
        self.clear_tags();self.index=-1
        self.ranges,self.truncated=matches(self.buffer,query)
        for start,end in self.ranges:self.buffer.apply_tag(self.all_tag,self.buffer.get_iter_at_offset(start),self.buffer.get_iter_at_offset(end))
        if self.ranges:
            index=min(range(len(self.ranges)),key=lambda i:abs(self.ranges[i][0]-old)) if old is not None else 0
            self.select(index,scroll)
        else:self.update_status()
    def select(self,index,scroll):
        if not self.ranges:return
        self.index=index%len(self.ranges)
        self.buffer.remove_tag(self.current_tag,self.buffer.get_start_iter(),self.buffer.get_end_iter())
        start,end=self.ranges[self.index];first=self.buffer.get_iter_at_offset(start);last=self.buffer.get_iter_at_offset(end)
        self.buffer.apply_tag(self.current_tag,first,last)
        if self.anchor:self.buffer.move_mark(self.anchor,first)
        else:self.anchor=self.buffer.create_mark(None,first,False)
        if scroll:self.view.scroll_to_mark(self.anchor,.12,True,.0,.5)
        self.update_status()
        if scroll and hasattr(self.entry,"announce"):self.entry.announce(self.status.get_text(),Gtk.AccessibleAnnouncementPriority.MEDIUM)
    def update_status(self):
        if len(self.query)>MAX_QUERY:text="Search too long"
        elif not self.query:text=""
        elif not self.ranges:text="No matches"
        else:text=f"{self.index+1}/{len(self.ranges)}"+("+" if self.truncated else "")
        self.status.set_text(text);self.status.set_tooltip_text("Only currently loaded text is searched. At most 1,000 matches are highlighted.")
        accessible(self.status,text or "Type a search term")
        for b in (self.prev,self.next):b.set_sensitive(bool(self.ranges))
    def navigate(self,delta):
        changed=self.entry.get_text()!=self.query
        if self.pending or changed:self.rebuild(scroll=changed)
        if self.ranges and not changed:self.select(self.index+delta,True)
    def shutdown(self):
        self.closed=True;self.cancel_pending()
        self.buffer.disconnect(self.changed_signal);self.clear_tags()

def filtered_actions(entries,query):
    terms=query.casefold().split()[:12]
    return [entry for entry in entries if all(t in (entry[0]+" "+entry[1]).casefold() for t in terms)]

class ActionPalette(Gtk.Window):
    def __init__(self,owner):
        super().__init__(title="Quick actions",transient_for=owner,modal=True,default_width=560,default_height=440)
        self.add_css_class("wb-palette-window")
        self.owner=owner;self.rows=[];self.closed=False
        root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,margin_top=14,margin_bottom=14,margin_start=14,margin_end=14)
        self.set_child(root)
        self.entry=Gtk.SearchEntry(placeholder_text="Search actions or workspaces")
        accessible(self.entry,"Search quick actions","Up and Down choose an action; Enter opens it; Escape cancels.")
        root.append(self.entry)
        self.list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("boxed-list");self.list.connect("row-activated",self.activated)
        self.scroll=Gtk.ScrolledWindow(vexpand=True);self.scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC);self.scroll.set_child(self.list);root.append(self.scroll)
        self.hint=Gtk.Label(label="",xalign=0);self.hint.add_css_class("dim-label");root.append(self.hint)
        self.entry.connect("changed",lambda *_:self.render())
        self.entry.connect("activate",lambda *_:self.activated(self.list,self.list.get_selected_row()))
        self.entry.connect("stop-search",lambda *_:self.close())
        k=Gtk.EventControllerKey.new();k.connect("key-pressed",self.key);self.entry.add_controller(k)
        k2=Gtk.EventControllerKey.new();k2.set_propagation_phase(Gtk.PropagationPhase.CAPTURE);k2.connect("key-pressed",self.escape);self.add_controller(k2)
        self.connect("close-request",self.closed_action);self.render()
    def render(self):
        while child:=self.list.get_first_child():self.list.remove(child)
        self.rows=[]
        for entry in filtered_actions(self.owner.palette_entries(),self.entry.get_text()):
            title,aliases,shortcut,callback,enabled=entry
            row=Gtk.ListBoxRow();row.entry=entry
            body=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8,margin_top=9,margin_bottom=9,margin_start=12,margin_end=12)
            name=Gtk.Label(label=title,xalign=0,hexpand=True,ellipsize=3);body.append(name)
            if shortcut:
                key=Gtk.Label(label=shortcut);key.add_css_class("dim-label");body.append(key)
            row.set_child(body);row.set_sensitive(enabled);accessible(row,title+((", "+shortcut) if shortcut else ""))
            self.list.append(row);self.rows.append(row)
        first=next((r for r in self.rows if r.is_sensitive()),None)
        if first:self.list.select_row(first)
        self.hint.set_text("↑ ↓ Navigate · Enter open · Esc close" if first else "No available matching actions")
    def key(self,_ctrl,key,_code,_mods):
        if key in (Gdk.KEY_Up,Gdk.KEY_Down):
            rows=[r for r in self.rows if r.is_sensitive()]
            if rows:
                selected=self.list.get_selected_row();index=rows.index(selected) if selected in rows else -1
                row=rows[(index+(1 if key==Gdk.KEY_Down else -1))%len(rows)]
                self.list.select_row(row)
                ok,bounds=row.compute_bounds(self.list)
                if ok:self.scroll.get_vadjustment().clamp_page(bounds.get_y(),bounds.get_y()+bounds.get_height())
            return True
        return False
    def escape(self,_ctrl,key,_code,_mods):
        if key==Gdk.KEY_Escape:self.close();return True
        return False
    def activated(self,_list,row):
        if row is None or not row.is_sensitive() or self.closed:return
        # Revalidate at dispatch time; arbitrary search text never becomes an action.
        title=row.entry[0]
        current=next((e for e in self.owner.palette_entries() if e[0]==title and e[1]==row.entry[1]),None)
        if not current or not current[4]:self.render();return
        callback=current[3];self.close()
        if not self.owner.closing:callback()
    def closed_action(self,*_):
        self.closed=True
        if self.owner.palette is self:self.owner.palette=None
        return False
