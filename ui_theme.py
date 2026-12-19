"""Glossy, textured anodized-graphite & amber instrument theme (GTK4/Libadwaita).

Visual material system derived directly from assets/codex-workbench.svg:
  - Brushed anodized aluminum housing: #454b55 -> #252a32 with specular top bevel #626975
  - Deep glossy recessed display well: #1b1f26 framed in chassis shadow #12151a
  - Machined grip rails & ticks: #373e49, #777f8d
  - Luminous two-stop amber glass prompt accent: #ffe0a3 -> #e99b55
  - Warm bone ink: #e9e5dc
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderMeta:
    id: str
    name: str
    short: str
    placeholder: str
    help_tooltip: str


PROVIDERS = {
    "codex": ProviderMeta(
        id="codex",
        name="Codex",
        short="CX",
        placeholder="Instruct Codex…",
        help_tooltip="Official Codex CLI command reference",
    ),
    "generic": ProviderMeta(
        id="agent",
        name="Agent",
        short="AG",
        placeholder="Instruct agent…",
        help_tooltip="Provider command reference",
    ),
}

DEFAULT_PROVIDER = "codex"


def provider_meta(provider_id=None):
    return PROVIDERS.get(provider_id or DEFAULT_PROVIDER, PROVIDERS["generic"])


DARK = {
    "mode": "dark",
    # Base housing & glass wells (exact icon colors)
    "chassis_top": "#3e444e",
    "chassis_mid": "#2b313a",
    "chassis_bot": "#1f242c",
    "chrome": "#191d24",
    "chrome_top": "#2d333d",
    "chrome_bot": "#151920",
    "shadow": "#12151a",
    "canvas": "#191d24",
    "canvas_top": "#20252e",
    "rail_top": "#282e37",
    "rail_mid": "#21262e",
    "rail_bot": "#191d24",
    "surface": "#252a32",
    "elev": "#2c333e",
    "surface_top": "#333944",
    "surface_bot": "#1f242c",
    "elev_top": "#3c424d",
    "elev_mid": "#2f353f",
    "elev_bot": "#262b34",
    "hover_top": "#454c59",
    "hover_bot": "#2d333e",
    "active_top": "#353c48",
    "active_bot": "#232831",
    # Hairlines & specular bevels
    "line": "#12151a",
    "line_soft": "#2f3641",
    "line_rail": "#373e49",
    "line_strong": "#4f5765",
    "bezel": "#626975",
    "tick": "#777f8d",
    "spec_hi": "rgba(255, 255, 255, 0.16)",
    "spec_mid": "rgba(255, 255, 255, 0.08)",
    "spec_soft": "rgba(255, 255, 255, 0.04)",
    "shade_hi": "rgba(0, 0, 0, 0.62)",
    "shade_mid": "rgba(0, 0, 0, 0.42)",
    "shade_soft": "rgba(0, 0, 0, 0.26)",
    "grain_hi": "rgba(255, 255, 255, 0.024)",
    "grain_lo": "rgba(0, 0, 0, 0.075)",
    "glass_sheen": "rgba(255, 255, 255, 0.055)",
    # Inks
    "fg": "#e9e5dc",
    "fg2": "#bcc2cc",
    "fg3": "#868f9e",
    # Luminous Amber Glass Accent (icon prompt gradient)
    "accent": "#e99b55",
    "accent_hi": "#ffe0a3",
    "accent_mid": "#f0b26c",
    "accent_deep": "#c67630",
    "accent_edge": "#8f4e18",
    "accent_soft": "rgba(233, 155, 85, 0.18)",
    "accent_glow": "rgba(233, 155, 85, 0.26)",
    "accent_border": "rgba(242, 179, 108, 0.58)",
    "accent_fg": "#1a120a",
    # Semantic statuses
    "ok": "#74e3a8",
    "ok_top": "#284539",
    "ok_bot": "#1a2f26",
    "ok_border": "rgba(116, 227, 168, 0.48)",
    "warn": "#f6c976",
    "warn_top": "#493820",
    "warn_bot": "#302414",
    "warn_border": "rgba(246, 201, 118, 0.52)",
    "err": "#f58c98",
    "err_top": "#4a252d",
    "err_bot": "#32181e",
    "err_border": "rgba(245, 140, 152, 0.52)",
    "info": "#8fc2ff",
    # Diff, Code & Transcript Wells
    "diff_add_bg": "#182b23",
    "diff_del_bg": "#311c23",
    "diff_hunk_bg": "#1c2837",
    "diff_head_bg": "#242a34",
    "code_bg": "#12151a",
    "code_inline_bg": "#282e39",
    "user_bg": "#222832",
    "find_bg": "#614820",
    "find_fg": "#ffebbf",
    "find_cur_bg": "#e99b55",
    "find_cur_fg": "#18120b",
    "syntax": {
        "syntax_comment": "#7f8896",
        "syntax_keyword": "#d4b4f7",
        "syntax_string": "#8cdeaa",
        "syntax_number": "#ffe0a3",
        "syntax_function": "#8fc2ff",
        "syntax_operator": "#f0a560",
    },
    "ansi": [
        "#1b1f26", "#f2828f", "#70dca3", "#f0be6e",
        "#8bb8f0", "#d2b0f5", "#7fd1c9", "#d4cfc5",
        "#626975", "#ff9ea9", "#94ebc0", "#ffe0a3",
        "#a8ccfa", "#e0c8fa", "#a3e4dd", "#e9e5dc",
    ],
}

LIGHT = {
    "mode": "light",
    # Brushed anodized silver / warm stone housing & bright glass wells
    "chassis_top": "#f6f3ed",
    "chassis_mid": "#e8e3da",
    "chassis_bot": "#d8d2c7",
    "chrome": "#e4dfd6",
    "chrome_top": "#f2efe8",
    "chrome_bot": "#d4cec2",
    "shadow": "#fbfaf6",
    "canvas": "#f7f5f0",
    "canvas_top": "#fdfcf9",
    "rail_top": "#efebe3",
    "rail_mid": "#e6e1d7",
    "rail_bot": "#dcd6cb",
    "surface": "#e8e3da",
    "elev": "#e5e0d7",
    "surface_top": "#f4f1ea",
    "surface_bot": "#dcd6ca",
    "elev_top": "#ffffff",
    "elev_mid": "#f3f0ea",
    "elev_bot": "#e3ded4",
    "hover_top": "#ffffff",
    "hover_bot": "#dbd5c9",
    "active_top": "#e2dcd0",
    "active_bot": "#f0ece4",
    # Hairlines & specular bevels
    "line": "#b9b2a4",
    "line_soft": "#cec8bc",
    "line_rail": "#b2aa9b",
    "line_strong": "#9c9485",
    "bezel": "#7d776c",
    "tick": "#6e7582",
    "spec_hi": "rgba(255, 255, 255, 0.90)",
    "spec_mid": "rgba(255, 255, 255, 0.62)",
    "spec_soft": "rgba(255, 255, 255, 0.35)",
    "shade_hi": "rgba(37, 42, 50, 0.24)",
    "shade_mid": "rgba(37, 42, 50, 0.14)",
    "shade_soft": "rgba(37, 42, 50, 0.08)",
    "grain_hi": "rgba(255, 255, 255, 0.22)",
    "grain_lo": "rgba(37, 42, 50, 0.028)",
    "glass_sheen": "rgba(255, 255, 255, 0.55)",
    # Inks
    "fg": "#252a32",
    "fg2": "#484f5b",
    "fg3": "#6c7380",
    # Glossy Copper / Amber Accent
    "accent": "#c2691e",
    "accent_hi": "#eb9e56",
    "accent_mid": "#d47c2d",
    "accent_deep": "#a45210",
    "accent_edge": "#753708",
    "accent_soft": "rgba(194, 105, 30, 0.14)",
    "accent_glow": "rgba(194, 105, 30, 0.24)",
    "accent_border": "rgba(184, 98, 24, 0.58)",
    "accent_fg": "#fffaf3",
    # Semantic statuses
    "ok": "#17663d",
    "ok_top": "#e4f4eb",
    "ok_bot": "#cde8d9",
    "ok_border": "rgba(23, 102, 61, 0.42)",
    "warn": "#8c5206",
    "warn_top": "#fcf0d3",
    "warn_bot": "#eed9aa",
    "warn_border": "rgba(158, 96, 12, 0.46)",
    "err": "#ad2134",
    "err_top": "#fbe4e7",
    "err_bot": "#efc9cf",
    "err_border": "rgba(173, 33, 52, 0.44)",
    "info": "#215bb2",
    # Diff, Code & Transcript Wells
    "diff_add_bg": "#e3f2e8",
    "diff_del_bg": "#f7e5e8",
    "diff_hunk_bg": "#e3ecf7",
    "diff_head_bg": "#e5e0d6",
    "code_bg": "#eeeae2",
    "code_inline_bg": "#e4dfd5",
    "user_bg": "#ece7de",
    "find_bg": "#f6dea6",
    "find_fg": "#252a32",
    "find_cur_bg": "#b8641d",
    "find_cur_fg": "#fffaf3",
    "syntax": {
        "syntax_comment": "#6a717e",
        "syntax_keyword": "#6e429e",
        "syntax_string": "#196b39",
        "syntax_number": "#99540e",
        "syntax_function": "#1e56a8",
        "syntax_operator": "#a44a16",
    },
    "ansi": [
        "#252a32", "#ad2134", "#17663d", "#99540e",
        "#215bb2", "#6e429e", "#196f73", "#5c626d",
        "#777f8d", "#c42d41", "#1d7d4b", "#b8641d",
        "#2d6cc9", "#8352ba", "#1f858a", "#e9e5dc",
    ],
}


def palette(dark=True):
    return DARK if dark else LIGHT


def build_css(dark=True):
    p = palette(dark)
    # Brushed anodized micro-grain (horizontal hairlines)
    brushed = (
        f"repeating-linear-gradient(0deg, "
        f"{p['grain_hi']} 0px, {p['grain_hi']} 1px, "
        f"transparent 1px, transparent 3px, "
        f"{p['grain_lo']} 3px, {p['grain_lo']} 4px)"
    )
    # Subtle diagonal woven chassis texture for side panels
    textured_panel = (
        f"repeating-linear-gradient(135deg, "
        f"{p['grain_hi']} 0px, {p['grain_hi']} 1px, "
        f"transparent 1px, transparent 5px), "
        f"repeating-linear-gradient(0deg, "
        f"transparent 0px, transparent 2px, "
        f"{p['grain_lo']} 2px, {p['grain_lo']} 3px)"
    )
    # Raised glossy keycap gradient (two-tone specular split like the icon)
    gloss_key = (
        f"linear-gradient(180deg, "
        f"{p['elev_top']} 0%, {p['elev_mid']} 49%, {p['elev_bot']} 51%, {p['surface_bot']} 100%)"
    )
    gloss_hover = (
        f"linear-gradient(180deg, "
        f"{p['hover_top']} 0%, {p['elev_mid']} 50%, {p['hover_bot']} 100%)"
    )
    gloss_amber = (
        f"linear-gradient(180deg, "
        f"{p['accent_hi']} 0%, {p['accent_mid']} 47%, {p['accent']} 52%, {p['accent_deep']} 100%)"
    )
    gloss_amber_hover = (
        f"linear-gradient(180deg, "
        f"{p['accent_hi']} 0%, {p['accent_hi']} 18%, {p['accent_mid']} 55%, {p['accent']} 100%)"
    )

    return f"""
/* ── Window & Outer Anodized Housing ────────────────────────── */
window, window.background {{
  background-color: {p['chrome']};
  background-image: linear-gradient(180deg, {p['chassis_mid']} 0%, {p['chrome']} 100%);
  color: {p['fg']};
}}

headerbar.workbench-header {{
  background-color: {p['chrome']};
  background-image:
    linear-gradient(180deg, {p['chassis_top']} 0%, {p['chrome_top']} 46%, {p['chrome']} 52%, {p['chrome_bot']} 100%),
    {brushed};
  color: {p['fg']};
  min-height: 44px;
  padding: 3px 10px;
  border-bottom: 1px solid {p['line']};
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    inset 0 -1px 0 {p['spec_soft']},
    0 2px 6px {p['shade_mid']};
}}
headerbar.workbench-header button {{
  border-radius: 6px;
  min-height: 28px;
  min-width: 28px;
  padding: 2px 8px;
  color: {p['fg2']};
  background-image: none;
  border: 1px solid transparent;
  box-shadow: none;
  transition: background-image 120ms ease, border-color 120ms ease, box-shadow 120ms ease;
}}
headerbar.workbench-header button:hover {{
  background-image: {gloss_hover};
  border-color: {p['line_strong']};
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_hi']}, 0 1px 3px {p['shade_soft']};
}}
headerbar.workbench-header button:checked {{
  background-image: linear-gradient(180deg, {p['active_bot']} 0%, {p['active_top']} 100%);
  border-color: {p['accent_border']};
  color: {p['accent_hi'] if dark else p['accent']};
  box-shadow:
    inset 0 1px 3px {p['shade_mid']},
    0 1px 0 {p['spec_soft']};
}}

.wb-brand-name {{
  font-weight: 700;
  color: {p['fg']};
  text-shadow: 0 1px 0 {p['shade_mid'] if dark else p['spec_hi']};
}}
.wb-breadcrumb-sep {{
  color: {p['tick']};
}}

.wb-conn-pill {{
  font-family: monospace;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 5px;
  background-image: {gloss_key};
  border: 1px solid {p['line_strong']};
  color: {p['fg2']};
  box-shadow: inset 0 1px 0 {p['spec_hi']}, 0 1px 2px {p['shade_soft']};
}}
.wb-conn-ok {{
  background-image: linear-gradient(180deg, {p['ok_top']} 0%, {p['ok_bot']} 100%);
  border-color: {p['ok_border']};
  color: {p['ok']};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.wb-conn-warn {{
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border-color: {p['warn_border']};
  color: {p['warn']};
}}
.wb-dot-ok {{ color: {p['ok']}; text-shadow: 0 0 6px {p['ok_border']}; }}
.wb-dot-warn {{ color: {p['warn']}; text-shadow: 0 0 6px {p['warn_border']}; }}
.wb-dot-err {{ color: {p['err']}; text-shadow: 0 0 6px {p['err_border']}; }}
.wb-dot-accent {{ color: {p['accent']}; text-shadow: 0 0 6px {p['accent_glow']}; }}
.wb-dot-muted {{ color: {p['fg3']}; }}

.wb-kbd-btn {{
  background-image: {gloss_key};
  border: 1px solid {p['line_strong']};
  border-radius: 6px;
  padding: 2px 9px;
  color: {p['fg']};
  font-size: 12px;
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    inset 0 -1px 0 {p['shade_soft']},
    0 1px 3px {p['shade_mid']};
}}
.wb-kbd-btn:hover {{
  background-image: {gloss_hover};
  border-color: {p['bezel']};
  box-shadow: inset 0 1px 0 {p['spec_hi']}, 0 2px 5px {p['shade_mid']};
}}
.wb-kbd-hint {{
  font-family: monospace;
  font-size: 10.5px;
  color: {p['fg3']};
  padding: 0 4px;
  border-radius: 3px;
  background-color: {p['shadow']};
  border: 1px solid {p['line_soft']};
}}

/* ── Textured Machined Sidebars & Inspector Shell ───────────── */
.sidebar, .inspector {{
  background-color: {p['rail_mid']};
  background-image:
    linear-gradient(180deg, {p['rail_top']} 0%, {p['rail_mid']} 45%, {p['rail_bot']} 100%),
    {textured_panel};
  color: {p['fg']};
}}
.wb-pane-left {{
  border-right: 1px solid {p['line']};
  box-shadow:
    inset -1px 0 0 {p['spec_soft']},
    2px 0 8px {p['shade_soft']};
}}
.wb-pane-right {{
  border-left: 1px solid {p['line']};
  box-shadow:
    inset 1px 0 0 {p['spec_soft']},
    -2px 0 8px {p['shade_soft']};
}}
.wb-side-section {{
  padding: 9px 9px 8px 9px;
  border-bottom: 1px solid {p['line']};
  background-image: linear-gradient(180deg, {p['glass_sheen']} 0%, transparent 100%);
  box-shadow: inset 0 -1px 0 {p['spec_soft']};
}}
.wb-side-footer {{
  padding: 5px 8px;
  border-top: 1px solid {p['line']};
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['chrome']} 48%, {p['chrome_bot']} 100%),
    {brushed};
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}

.section-label {{
  font-family: monospace;
  font-weight: 700;
  font-size: 10.5px;
  letter-spacing: 1px;
  color: {p['fg3']};
  text-shadow: 0 1px 0 {p['shade_mid'] if dark else p['spec_hi']};
}}
.heading {{
  font-size: 14px;
  font-weight: 650;
  color: {p['fg']};
}}
.dim-label {{
  color: {p['fg3']};
}}

/* Machined Resize Grips (inspired by icon side vents) */
.side-grip {{
  min-width: 8px;
  background-color: {p['chrome_bot']};
  background-image: linear-gradient(90deg, {p['line']} 0%, {p['chrome']} 50%, {p['line']} 100%);
  border-left: 1px solid {p['spec_soft']};
  border-right: 1px solid {p['spec_soft']};
}}
.side-grip:hover, .side-grip:focus-visible {{
  background-image: linear-gradient(90deg, {p['line']} 0%, {p['accent_soft']} 50%, {p['line']} 100%);
}}
.side-grip-bar {{
  background-image: linear-gradient(180deg, {p['bezel']} 0%, {p['tick']} 50%, {p['bezel']} 100%);
  border-radius: 2px;
  box-shadow: 0 0 0 1px {p['line']}, inset 0 1px 0 {p['spec_mid']};
}}
.side-grip:hover .side-grip-bar, .side-grip:focus-visible .side-grip-bar {{
  background-image: {gloss_amber};
  box-shadow: 0 0 8px {p['accent_glow']};
}}

/* ── Glossy Navigation Rows & Beveled Inset Lists ───────────── */
.navigation-sidebar {{
  background-color: transparent;
  padding: 2px 1px;
}}
.navigation-sidebar row {{
  border-radius: 5px;
  margin: 2px 2px;
  padding: 3px 5px;
  border: 1px solid transparent;
  border-left: 2px solid transparent;
  color: {p['fg2']};
  min-height: 29px;
  transition: background-image 100ms ease, border-color 100ms ease, box-shadow 100ms ease;
}}
.navigation-sidebar row:hover {{
  background-image: linear-gradient(180deg, {p['hover_top']} 0%, {p['hover_bot']} 100%);
  border-color: {p['line_soft']};
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.navigation-sidebar row:selected {{
  background-image: linear-gradient(180deg, {p['active_top']} 0%, {p['active_bot']} 100%);
  border-color: {p['line_strong']};
  border-left: 3px solid {p['accent']};
  color: {p['fg']};
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    inset 0 -1px 0 {p['shade_soft']},
    0 2px 5px {p['shade_mid']};
}}

.wb-provider-tag {{
  font-family: monospace;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background-image: {gloss_key};
  border: 1px solid {p['line_strong']};
  color: {p['accent_hi'] if dark else p['accent']};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.wb-session-row-title {{
  color: inherit;
}}

list.boxed-list {{
  background-color: {p['shadow']};
  background-image: linear-gradient(180deg, {p['shadow']} 0%, {p['canvas']} 100%);
  border: 1px solid {p['line']};
  border-radius: 6px;
  box-shadow:
    inset 0 2px 6px {p['shade_mid']},
    0 1px 0 {p['spec_soft']};
}}
list.boxed-list row {{
  border-bottom: 1px solid {p['line_soft']};
  border-radius: 0;
  background-color: transparent;
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_soft']};
}}
list.boxed-list row:last-child {{
  border-bottom: none;
}}
list.boxed-list row:hover {{
  background-image: linear-gradient(180deg, {p['hover_top']} 0%, {p['hover_bot']} 100%);
}}
list.boxed-list row:selected {{
  background-image: linear-gradient(180deg, {p['active_top']} 0%, {p['active_bot']} 100%);
  box-shadow: inset 2px 0 0 {p['accent']}, inset 0 1px 0 {p['spec_mid']};
}}

/* Recessed Gloss Inputs */
entry, searchentry {{
  background-color: {p['shadow']};
  background-image: linear-gradient(180deg, {p['shadow']} 0%, {p['canvas']} 100%);
  color: {p['fg']};
  border: 1px solid {p['line']};
  border-radius: 5px;
  min-height: 29px;
  padding: 0 9px;
  box-shadow:
    inset 0 2px 4px {p['shade_hi']},
    inset 0 1px 0 {p['shade_mid']},
    0 1px 0 {p['spec_soft']};
}}
entry:focus-within, searchentry:focus-within {{
  border-color: {p['accent_border']};
  box-shadow:
    inset 0 2px 4px {p['shade_mid']},
    0 0 0 1px {p['accent_border']},
    0 0 10px {p['accent_glow']};
}}

/* ── Center Column & Beveled Glass Display Well ─────────────── */
.wb-center {{
  background-color: {p['surface']};
  background-image:
    linear-gradient(180deg, {p['chassis_mid']} 0%, {p['surface']} 100%),
    {brushed};
}}

.wb-session-header {{
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['surface']} 48%, {p['surface_bot']} 100%),
    {brushed};
  border-bottom: 1px solid {p['line']};
  padding: 5px 14px;
  min-height: 40px;
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    0 2px 5px {p['shade_soft']};
}}
.wb-session-header .heading {{
  font-size: 13.5px;
  font-weight: 650;
}}
.wb-session-header button {{
  border-radius: 5px;
  min-width: 26px;
  min-height: 26px;
  padding: 2px;
  color: {p['fg2']};
  border: 1px solid transparent;
}}
.wb-session-header button:hover {{
  background-image: {gloss_hover};
  border-color: {p['line_strong']};
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}
.wb-session-header button:checked {{
  background-image: linear-gradient(180deg, {p['active_bot']} 0%, {p['active_top']} 100%);
  border-color: {p['accent_border']};
  color: {p['accent_hi'] if dark else p['accent']};
  box-shadow: inset 0 1px 3px {p['shade_mid']};
}}

.wb-state-pill {{
  font-family: monospace;
  font-size: 10.5px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
  border: 1px solid {p['line_strong']};
  background-image: {gloss_key};
  color: {p['fg2']};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.wb-state-ok {{
  color: {p['ok']};
  background-image: linear-gradient(180deg, {p['ok_top']} 0%, {p['ok_bot']} 100%);
  border-color: {p['ok_border']};
}}
.wb-state-running {{
  color: {p['accent_hi'] if dark else p['accent']};
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border-color: {p['accent_border']};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 0 8px {p['accent_glow']};
}}
.wb-state-warn {{
  color: {p['warn']};
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border-color: {p['warn_border']};
}}
.wb-state-err {{
  color: {p['err']};
  background-image: linear-gradient(180deg, {p['err_top']} 0%, {p['err_bot']} 100%);
  border-color: {p['err_border']};
}}

.wb-history-bar, .wb-find-bar {{
  background-image: linear-gradient(180deg, {p['elev_bot']} 0%, {p['surface_bot']} 100%);
  border-bottom: 1px solid {p['line']};
  padding: 4px 12px;
  box-shadow: inset 0 1px 0 {p['spec_soft']};
}}

/* Recessed Display Well Frame around Transcript */
.wb-transcript-well {{
  margin: 8px 12px 6px 12px;
  background-color: {p['canvas']};
  background-image: linear-gradient(180deg, {p['shadow']} 0%, {p['canvas']} 20%, {p['canvas']} 100%);
  border: 1px solid {p['line']};
  border-radius: 9px;
  box-shadow:
    inset 0 3px 10px {p['shade_hi']},
    inset 0 0 0 1px {p['spec_soft']},
    0 1px 0 {p['spec_mid']};
}}
textview.transcript, textview.transcript text {{
  background-color: transparent;
  color: {p['fg']};
}}
.transcript {{
  padding: 12px 16px;
}}

textview.wb-mono-view, textview.wb-mono-view text {{
  background-color: {p['code_bg']};
  color: {p['fg']};
}}
.wb-mono-frame {{
  border: 1px solid {p['line']};
  border-radius: 6px;
  background-color: {p['code_bg']};
  box-shadow:
    inset 0 2px 6px {p['shade_mid']},
    0 1px 0 {p['spec_soft']};
}}

/* ── Docked Glossy Composer Chassis ─────────────────────────── */
.wb-composer-dock {{
  background-image:
    linear-gradient(180deg, {p['chassis_top']} 0%, {p['surface']} 30%, {p['surface_bot']} 100%),
    {brushed};
  border-top: 1px solid {p['line']};
  padding: 9px 12px 10px 12px;
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    0 -2px 8px {p['shade_soft']};
}}
.message-composer {{
  padding: 6px 9px 7px 9px;
  border-radius: 8px;
  background-color: {p['shadow']};
  background-image: linear-gradient(180deg, {p['shadow']} 0%, {p['canvas']} 38%, {p['canvas']} 100%);
  border: 1px solid {p['line']};
  box-shadow:
    inset 0 2px 8px {p['shade_hi']},
    inset 0 0 0 1px {p['spec_soft']},
    0 1px 0 {p['spec_mid']};
}}
.message-composer:focus-within {{
  border-color: {p['accent_border']};
  box-shadow:
    inset 0 2px 8px {p['shade_mid']},
    0 0 0 1px {p['accent_border']},
    0 0 14px {p['accent_glow']};
}}
textview.prompt-input, textview.prompt-input text {{
  background-color: transparent;
  color: {p['fg']};
  caret-color: {p['accent']};
}}
.composer-toolbar {{
  margin-top: 5px;
  padding-top: 6px;
  border-top: 1px solid {p['line_soft']};
  box-shadow: inset 0 1px 0 {p['spec_soft']};
}}
.composer-toolbar button, .composer-toolbar menubutton > button {{
  border-radius: 5px;
  min-height: 27px;
  padding: 2px 9px;
  color: {p['fg2']};
}}
.composer-toolbar button:hover, .composer-toolbar menubutton > button:hover {{
  background-image: {gloss_hover};
  border-color: {p['line_strong']};
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}
.wb-model-trigger > button {{
  background-image: {gloss_key};
  border: 1px solid {p['line_strong']};
  font-family: monospace;
  font-size: 11.5px;
  font-weight: 600;
  color: {p['fg']};
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    inset 0 -1px 0 {p['shade_soft']},
    0 1px 3px {p['shade_soft']};
}}
.wb-perm-pill {{
  font-family: monospace;
  font-size: 11px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: 5px;
  border: 1px solid {p['line_strong']};
  background-image: {gloss_key};
  color: {p['fg2']};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.composer-toolbar .permission-write {{
  color: {p['warn']};
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border-color: {p['warn_border']};
  font-weight: 700;
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 0 8px {p['warn_top']};
}}

/* Glossy Amber Hardware Send Keycap */
.wb-send-btn, button.suggested-action {{
  background-image: {gloss_amber};
  color: {p['accent_fg']};
  border: 1px solid {p['accent_edge']};
  border-radius: 6px;
  font-weight: 700;
  font-size: 12px;
  padding: 3px 14px;
  min-height: 28px;
  text-shadow: 0 1px 0 rgba(255, 255, 255, 0.30);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.52),
    inset 0 -1px 0 rgba(90, 42, 6, 0.42),
    0 2px 5px {p['shade_mid']},
    0 0 10px {p['accent_glow']};
}}
.wb-send-btn:hover, button.suggested-action:hover {{
  background-image: {gloss_amber_hover};
  color: {p['accent_fg']};
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.65),
    0 2px 7px {p['shade_hi']},
    0 0 14px {p['accent_glow']};
}}
.wb-send-btn:active, button.suggested-action:active {{
  background-image: linear-gradient(180deg, {p['accent_deep']} 0%, {p['accent']} 100%);
  box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.38);
}}
.wb-send-btn:disabled, button.suggested-action:disabled {{
  background-image: {gloss_key};
  border-color: {p['line_soft']};
  color: {p['fg3']};
  text-shadow: none;
  box-shadow: none;
  opacity: 0.6;
}}

.wb-stop-btn, button.destructive-action {{
  color: {p['err']};
  background-image: linear-gradient(180deg, {p['err_top']} 0%, {p['err_bot']} 100%);
  border: 1px solid {p['err_border']};
  border-radius: 6px;
  padding: 3px 11px;
  min-height: 28px;
  font-weight: 700;
  font-size: 12px;
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 3px {p['shade_mid']};
}}
.wb-stop-btn:hover, button.destructive-action:hover {{
  background-image: linear-gradient(180deg, {p['err']} 0%, {p['err_top']} 100%);
  color: {p['accent_fg']};
}}

.attachment-chip {{
  background-image: {gloss_key};
  border: 1px solid {p['line_strong']};
  border-radius: 5px;
  padding: 2px 6px;
  color: {p['fg']};
  font-family: monospace;
  font-size: 11px;
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.attachment-chip button {{
  min-width: 0;
  min-height: 0;
  padding: 2px;
}}
.turn-settings {{
  padding: 14px;
}}

/* ── Inspector Header & Machined Vertical Icon Rail ─────────── */
.wb-insp-header {{
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['surface']} 48%, {p['surface_bot']} 100%),
    {brushed};
  border-bottom: 1px solid {p['line']};
  padding: 0 12px;
  min-height: 40px;
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    0 2px 5px {p['shade_soft']};
}}
.wb-insp-title {{
  font-family: monospace;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 1px;
  color: {p['fg']};
  text-shadow: 0 1px 0 {p['shade_mid'] if dark else p['spec_hi']};
}}
.wb-insp-body {{
  padding: 10px 10px;
}}

.wb-icon-rail {{
  background-color: {p['chrome']};
  background-image:
    linear-gradient(90deg, {p['chrome_top']} 0%, {p['chrome']} 48%, {p['chrome_bot']} 100%),
    {brushed};
  border-left: 1px solid {p['line']};
  padding: 7px 4px;
  min-width: 42px;
  box-shadow: inset 1px 0 0 {p['spec_mid']};
}}
.wb-rail-btn {{
  min-width: 32px;
  min-height: 32px;
  padding: 0;
  margin: 2px 0;
  border-radius: 6px;
  border: 1px solid transparent;
  border-left: 2px solid transparent;
  color: {p['fg3']};
  background-image: none;
  box-shadow: none;
}}
.wb-rail-btn:hover {{
  background-image: {gloss_hover};
  border-color: {p['line_strong']};
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_hi']}, 0 1px 3px {p['shade_soft']};
}}
.wb-rail-btn:checked {{
  background-image: linear-gradient(180deg, {p['active_top']} 0%, {p['active_bot']} 100%);
  border-color: {p['accent_border']};
  border-left: 3px solid {p['accent']};
  color: {p['accent_hi'] if dark else p['accent']};
  box-shadow:
    inset 0 1px 0 {p['spec_mid']},
    0 0 10px {p['accent_glow']};
}}
.wb-rail-btn.wb-rail-alert {{
  color: {p['warn']};
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border-color: {p['warn_border']};
}}

/* Inset Gloss Segmented Track (Activity / Workflow / Integrations) */
.agent-subtabs {{
  background-color: {p['shadow']};
  border: 1px solid {p['line']};
  border-radius: 6px;
  padding: 3px;
  box-shadow: inset 0 2px 5px {p['shade_hi']}, 0 1px 0 {p['spec_soft']};
}}
.agent-subtabs > button {{
  padding: 3px 10px;
  min-width: 0;
  min-height: 24px;
  border-radius: 4px;
  font-size: 11.5px;
  color: {p['fg2']};
  background-image: none;
  border: 1px solid transparent;
  box-shadow: none;
}}
.agent-subtabs > button:hover {{
  color: {p['fg']};
  background-color: {p['hover_bot']};
}}
.agent-subtabs > button:checked {{
  background-image: {gloss_key};
  border-color: {p['line_strong']};
  color: {p['accent_hi'] if dark else p['accent']};
  font-weight: 700;
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    0 1px 3px {p['shade_mid']};
}}

.agent-pool-tools > button, .session-tools button {{
  min-width: 0;
  padding: 3px 6px;
  border-radius: 5px;
}}
.github-auth {{
  min-height: 0;
  padding: 2px 7px;
  font-family: monospace;
  font-size: 11px;
  border-radius: 4px;
  border: 1px solid {p['line_strong']};
  background-image: {gloss_key};
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 1px 2px {p['shade_soft']};
}}
.github-auth-ok {{ color: {p['ok']}; border-color: {p['ok_border']}; }}
.github-auth-warning {{ color: {p['warn']}; border-color: {p['warn_border']}; }}

/* Raised Beveled Approval & Question Cards */
.composer {{
  padding: 11px 12px;
  border-radius: 8px;
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['surface']} 55%, {p['surface_bot']} 100%),
    {brushed};
  border: 1px solid {p['accent_border']};
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    inset 0 2px 0 {p['accent_soft']},
    0 3px 10px {p['shade_mid']};
}}

.command {{
  font-family: monospace;
  font-size: 11.5px;
  font-weight: 700;
  color: {p['accent_hi'] if dark else p['accent']};
}}

progressbar trough {{
  background-color: {p['shadow']};
  border: 1px solid {p['line']};
  border-radius: 4px;
  min-height: 6px;
  box-shadow: inset 0 1px 3px {p['shade_hi']};
}}
progressbar progress {{
  background-image: {gloss_amber};
  border-radius: 3px;
  min-height: 6px;
  box-shadow: 0 0 6px {p['accent_glow']};
}}

/* ── Bottom Terminal Drawer ─────────────────────────────────── */
.terminal-drawer {{
  background-color: {p['code_bg']};
  border-top: 1px solid {p['line']};
  padding: 0 0 4px 0;
  box-shadow: inset 0 3px 8px {p['shade_hi']};
}}
.wb-term-header {{
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['chrome']} 52%, {p['chrome_bot']} 100%),
    {brushed};
  border-bottom: 1px solid {p['line']};
  padding: 2px 10px;
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}
.terminal-grip {{
  min-height: 9px;
  background-image: linear-gradient(180deg, {p['chassis_top']} 0%, {p['chrome']} 100%);
  border-bottom: 1px solid {p['line_soft']};
}}
.terminal-grip:hover, .terminal-grip:focus-visible {{
  background-image: linear-gradient(180deg, {p['accent_soft']} 0%, {p['chrome']} 100%);
}}
.terminal-grip-bar {{
  background-image: linear-gradient(90deg, {p['bezel']} 0%, {p['tick']} 50%, {p['bezel']} 100%);
  border-radius: 2px;
  box-shadow: 0 0 0 1px {p['line']}, inset 0 1px 0 {p['spec_hi']};
}}
.terminal-grip:hover .terminal-grip-bar {{
  background-image: {gloss_amber};
  box-shadow: 0 0 8px {p['accent_glow']};
}}

/* ── Bottom Glossy Telemetry Status Bar ─────────────────────── */
.statusbar {{
  padding: 3px 10px;
  min-height: 30px;
  background-image:
    linear-gradient(180deg, {p['chassis_top']} 0%, {p['chrome_top']} 46%, {p['chrome']} 52%, {p['chrome_bot']} 100%),
    {brushed};
  border-top: 1px solid {p['line']};
  color: {p['fg2']};
  font-size: 11.5px;
  box-shadow: inset 0 1px 0 {p['spec_hi']};
}}
.statusbar button {{
  border-radius: 5px;
  min-height: 22px;
  padding: 1px 8px;
  font-size: 11.5px;
  color: {p['fg2']};
  border: 1px solid transparent;
}}
.statusbar button:hover {{
  background-image: {gloss_hover};
  border-color: {p['line_strong']};
  color: {p['fg']};
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}
.statusbar .wb-sb-alert {{
  color: {p['warn']};
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border: 1px solid {p['warn_border']};
  font-family: monospace;
  font-weight: 700;
  box-shadow: inset 0 1px 0 {p['spec_mid']}, 0 0 6px {p['warn_top']};
}}
.statusbar .wb-sb-agents {{
  color: {p['accent_hi'] if dark else p['accent']};
  background-image: linear-gradient(180deg, {p['warn_top']} 0%, {p['warn_bot']} 100%);
  border: 1px solid {p['accent_border']};
  font-family: monospace;
  font-weight: 700;
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}
.wb-sb-meta {{
  font-family: monospace;
  font-size: 11px;
  color: {p['fg3']};
}}

/* ── Status Semantic Classes ────────────────────────────────── */
.agent-ok {{ color: {p['ok']}; }}
.agent-error {{ color: {p['err']}; }}
.agent-warning {{ color: {p['warn']}; }}
.agent-running {{ color: {p['accent']}; }}
.agent-muted {{ color: {p['fg3']}; }}

/* ── Beveled Scrollbars & Gloss Popovers ────────────────────── */
scrollbar trough {{
  background-color: transparent;
}}
scrollbar slider {{
  background-image: linear-gradient(90deg, {p['bezel']} 0%, {p['line_strong']} 100%);
  border-radius: 99px;
  min-width: 8px;
  min-height: 8px;
  box-shadow: inset 0 1px 0 {p['spec_mid']};
}}
scrollbar slider:hover {{
  background-image: linear-gradient(90deg, {p['accent']} 0%, {p['accent_deep']} 100%);
}}
popover > contents {{
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['surface']} 55%, {p['surface_bot']} 100%),
    {brushed};
  border: 1px solid {p['bezel']};
  border-radius: 8px;
  color: {p['fg']};
  box-shadow:
    inset 0 1px 0 {p['spec_hi']},
    0 8px 24px {p['shade_hi']};
}}
paned > separator {{
  background-color: {p['line']};
  min-height: 2px;
  min-width: 2px;
  box-shadow: inset 0 1px 0 {p['spec_soft']};
}}
paned.wb-workspace-split > separator {{
  min-height: 9px;
  background-image: linear-gradient({p['spec_hi']}, {p['spec_hi']});
  background-size: 48px 3px;
  background-repeat: no-repeat;
  background-position: center;
}}
paned > separator:hover {{
  background-color: {p['accent']};
  box-shadow: 0 0 6px {p['accent_glow']};
}}
.wb-palette-window {{
  background-image:
    linear-gradient(180deg, {p['surface_top']} 0%, {p['surface']} 55%, {p['surface_bot']} 100%),
    {brushed};
  color: {p['fg']};
}}
""".encode("utf-8")
