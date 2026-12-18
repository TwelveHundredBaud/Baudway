"""Modules: what the site's modules do, who made them, the pages that use
them, and a switch for this visit.

The list comes from station_modules.catalog(): every page's [module],
the modules apps load themselves (uses_modules in page.toml, or the .prg
names in app.py) and pages/_shared/modules/modules.toml (what each does,
who made it).

M turns modules off for the rest of the visit (the server may do that on
its own), or asks to turn them back on: then the client asks its own
"Allow?" question again, and only the visitor's Y turns them on. Their
answer wakes this page (update).
"""
import tomllib
from pathlib import Path

import station_apps as apps
import station_modules as modules
import station_text as rich

BASE = Path(modules.__file__).resolve().parent

STATE = {
    "on": "ON",
    "off": "OFF",
    "unasked": "not asked yet",
}


def _listing(ctx) -> str:
    try:
        try:
            with (BASE / "site.toml").open("rb") as f:
                site = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError):
            site = {}
        found = modules.catalog(BASE / "pages", site)
    except Exception as e:                       # (a broken page.toml somewhere)
        ctx.log(f"listing the modules: {e}")
        found = []
    want = "vic20" if ctx.computer == "vic20" else "c64"
    mine = [m for m in found if m["computer"] == want]
    out = []
    if not mine:
        out.append("This site has no modules for your computer.")
    for m in mine:
        out.append("£7" + m["file"].removesuffix(".prg") + "£1" +
                   (f" by {m['author']}" if m["author"] else ""))
        if m["about"]:
            out.append("  " + m["about"])
        if m["pages"]:
            out.append("  Used on: " + ", ".join(m["pages"]))
        out.append("")
    return "\n".join(out).rstrip()


def _show(ctx, note: str = ""):
    state = ctx.modules_state
    if state == "none" and ctx.computer == "vic20":
        head = ["The 40-column VIC-20 client runs no",
                "modules yet."]
    elif state == "none":
        head = ["The web client runs no modules: it has",
                "its own versions of them built in."]
    else:
        head = [f"Modules this visit: {STATE.get(state, state)}"]
    if note:
        head += ["", note]
    body = "\n".join(head) + "\n\n" + _listing(ctx)
    if not ctx.is_fullscreen:                    # (<- brought the menu back: the
        return ctx.show("MODULES\n===\n" + body)  # client pages the text)
    w, h = ctx.width, ctx.height
    lines = rich.wrap(body, w)
    toggle = "" if state == "none" else ("M: turn off" if state == "on" else "M: turn on")
    keys = apps.key_lines(ctx, ["CRSR scroll", "SPACE more", toggle, "<- menu"])
    rows = h - 3 - len(keys)                     # title, line | text | a row, keys
    if len(lines) <= rows:
        keys = apps.key_lines(ctx, [toggle, "<- menu"])
        rows = h - 3 - len(keys)
    top = max(0, min(ctx.state.get("top", 0), len(lines) - rows))
    ctx.state["top"] = top
    shown = lines[top:top + rows]
    more = "more below" if top + rows < len(lines) else ""
    title = "MODULES"
    out = [title + " " * max(1, w - len(title) - len(more)) + more, ""]
    out += shown + [""] * (rows - len(shown)) + [""] + keys
    ctx.show("\n".join(out[:h]))


def enter(ctx):
    ctx.state["top"] = 0
    _show(ctx)


def update(ctx):                                 # (the answer to "Allow?" came)
    _show(ctx)


def key(ctx, k):
    low = k.lower()
    if low in ("up", "down", " ", "space"):
        step = {"up": -1, "down": 1}.get(low, max(1, ctx.height - 8))
        ctx.state["top"] = ctx.state.get("top", 0) + step
        return _show(ctx)                        # (_show keeps it in range)
    if low != "m" or ctx.modules_state == "none":
        return _show(ctx)
    ctx.state["top"] = 0                         # (the new state and its note)
    if ctx.modules_state == "on":
        problem = ctx.modules_off()
        return _show(ctx, problem or "Modules are off for this visit.")
    problem = ctx.modules_on()
    _show(ctx, problem or "")
