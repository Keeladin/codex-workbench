"""Native, compact attachment chips and user-question cards."""
import gi
gi.require_version("Gtk","4.0")
from gi.repository import Gtk,Pango
from interaction import MAX_ANSWER,question_response
from inspector_views import row,label,action,clear_list
from qol_ui import accessible

class AttachmentBar(Gtk.ScrolledWindow):
    def __init__(self,owner):
        super().__init__(hexpand=True)
        self.owner=owner
        self.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.NEVER)
        self.set_propagate_natural_height(True)
        self.chips=row(5);self.set_child(self.chips);self.set_visible(False)

    def render(self):
        clear_list(self.chips)
        for value in self.owner.attachments:
            chip=row(3);chip.add_css_class("attachment-chip")
            icon=Gtk.Image.new_from_icon_name("image-x-generic-symbolic" if value.kind=="image" else "text-x-generic-symbolic")
            chip.append(icon)
            title=label(value.name);title.set_ellipsize(3);title.set_max_width_chars(22)
            chip.append(title)
            tip=("Native image input" if value.kind=="image" else "Local path reference (not uploaded)")+"\n"+value.path
            chip.set_tooltip_text(tip)
            remove=action("window-close-symbolic","Remove attachment",lambda *_,p=value.path:self.owner.remove_attachment(p))
            accessible(remove,"Remove attachment "+value.name);chip.append(remove)
            self.chips.append(chip)
        for ref in self.owner.selected_skills:
            chip=row(3);chip.add_css_class("attachment-chip")
            chip.append(Gtk.Image.new_from_icon_name("application-x-addon-symbolic"))
            title=label(ref.name);title.set_ellipsize(3);title.set_max_width_chars(22);chip.append(title)
            chip.set_tooltip_text("Codex skill · "+ref.name+"\n"+ref.path)
            chip.append(action("window-close-symbolic","Remove skill",lambda *_,r=ref:self.owner.remove_skill(r)))
            self.chips.append(chip)
        self.set_visible(bool(self.owner.attachments or self.owner.selected_skills))

class QuestionCard(Gtk.Box):
    def __init__(self,owner,ident,questions,blocking,*,job_id=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        self.owner=owner;self.ident=ident;self.questions=questions;self.fields={}
        # A queued signal may arrive after this request has been retired. Keep
        # the original owner key for observation without retaining the job.
        self.job_id=job_id
        self.add_css_class("composer")
        heading=label("AGENT QUESTIONS" if blocking else "AGENT QUESTIONS · NONBLOCKING")
        heading.add_css_class("section-label");self.append(heading)
        for q in questions:
            if q.header:
                h=label(q.header,dim=True,wrap=True);h.set_wrap_mode(Pango.WrapMode.WORD_CHAR);h.add_css_class("section-label");self.append(h)
            question_label=label(q.text,wrap=True);question_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR);self.append(question_label)
            choices=[];group=None
            for title,tip in q.options:
                control=Gtk.CheckButton(label=title)
                if group:control.set_group(group)
                else:group=control
                control.set_tooltip_text(tip or title);accessible(control,title,q.text)
                child=control.get_child()
                if isinstance(child,Gtk.Label):child.set_wrap(True);child.set_wrap_mode(Pango.WrapMode.WORD_CHAR);child.set_xalign(0)
                control.set_active(False);self.append(control);choices.append((title,control))
                control.connect("toggled",self.changed)
            other=None;entry=None
            if q.other:
                if choices:
                    other=Gtk.CheckButton(label="Other answer")
                    other.set_group(group);other.set_active(False);self.append(other)
                    other.connect("toggled",self.changed)
                entry=Gtk.Entry(placeholder_text="Enter answer",max_length=MAX_ANSWER,width_chars=12,hexpand=True)
                accessible(entry,"Answer to: "+q.text,"Secret input" if q.secret else None)
                if q.secret:entry.set_visibility(False);entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
                entry.set_sensitive(other is None)
                entry.connect("changed",self.changed);self.append(entry)
            self.fields[q.ident]=(choices,other,entry)
        controls=row(5)
        self.submit=Gtk.Button(label="Submit answers");self.submit.add_css_class("suggested-action")
        self.submit.connect("clicked",self.submit_answers);controls.append(self.submit)
        self.skip=Gtk.Button(label="Skip")
        self.skip.set_tooltip_text("Explicitly send no answers; no default choice will be made")
        self.skip.connect("clicked",lambda *_:owner.answer_questions(ident,{},skip=True,card=self));controls.append(self.skip)
        self.append(controls);self.changed()

    def values(self):
        values={}
        for q in self.questions:
            choices,other,entry=self.fields[q.ident]
            if entry is not None and (other is None or other.get_active()):values[q.ident]=entry.get_text() if q.secret else entry.get_text().strip()
            else:
                chosen=next((title for title,control in choices if control.get_active()),None)
                if chosen is not None:values[q.ident]=chosen
        return values

    def changed(self,*_):
        if not hasattr(self,"submit"):return
        for _,other,entry in self.fields.values():
            if other is not None:entry.set_sensitive(other.get_active())
        try:question_response(self.questions,self.values());complete=True
        except ValueError:complete=False
        active=self.owner.can_answer_questions(self.ident)
        self.submit.set_sensitive(active and complete);self.skip.set_sensitive(active)

    def submit_answers(self,*_):
        self.owner.answer_questions(self.ident,self.values(),card=self)

    def erase(self):
        # Secret inputs are not written to diagnostics or history. Clear widget data
        # on resolution, disconnect and cancellation rather than retaining the form.
        for _,_,entry in self.fields.values():
            if entry is not None:entry.set_text("")
