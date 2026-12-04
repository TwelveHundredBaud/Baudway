"""Guestbook: visitors read the entries and press W to sign.

Entries are kept in the MariaDB table `guestbook` (made automatically the
first time). Settings are in config.toml in this folder.
"""
import simplenet_apps as apps

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS guestbook (
    id      INT AUTO_INCREMENT PRIMARY KEY,
    name    VARCHAR(20) NOT NULL,
    message VARCHAR(40) NOT NULL,
    machine VARCHAR(4),
    created DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) CHARACTER SET utf8mb4
"""
_table_ready = False


def enter(ctx):
    ctx.state.clear()
    show_entries(ctx)


def key(ctx, key):
    if key.lower() == "w":
        if ctx.state.get("signed"):
            show_entries(ctx, "You have already signed. Thank you!")
            return
        ctx.state["step"] = "name"
        ctx.ask("Your name (RUN/STOP to cancel):", 20)
    show_entries(ctx)


def line(ctx, text):
    text = " ".join(text.split())                 # tidy spaces
    step = ctx.state.get("step")
    if step == "name":
        if not text:
            return cancel(ctx)
        ctx.state["name"] = text[:20]
        ctx.state["step"] = "message"
        ctx.ask(f"Your message, {text[:20]}:", 38)
        show_entries(ctx)
    elif step == "message":
        if not text:
            return cancel(ctx)
        with ctx.db.cursor() as cur:
            cur.execute("INSERT INTO guestbook (name, message, machine) VALUES (%s, %s, %s)",
                        (ctx.state["name"], text[:40], ctx.machine.upper()))
        ctx.log(f"new entry from {ctx.state['name']!r}")
        name = ctx.state["name"]
        ctx.state.clear()
        ctx.state["signed"] = True
        ctx.play(ctx.config.get("signed_sound", "click.sfx"))
        show_entries(ctx, f"Thanks for signing, {name}!")
    else:
        show_entries(ctx)


def cancel(ctx):
    signed = ctx.state.get("signed")
    ctx.state.clear()
    if signed:
        ctx.state["signed"] = True
    show_entries(ctx)


def show_entries(ctx, note=None):
    global _table_ready
    with ctx.db.cursor() as cur:
        if not _table_ready:
            cur.execute(CREATE_TABLE)
            _table_ready = True
        cur.execute("SELECT name, message, machine, created FROM guestbook "
                    "ORDER BY id DESC LIMIT %s", (int(ctx.config.get("show_entries", 30)),))
        rows = cur.fetchall()

    out = [ctx.config.get("heading", "Guestbook"), apps.RULE]
    out.append(note or "Press W to sign the guestbook.")
    out.append("")
    if not rows:
        out.append("No entries yet. Be the first!")
    for name, message, machine, created in rows:
        when = created.strftime("%d %b %Y") if hasattr(created, "strftime") else str(created)[:10]
        out.append(f"{name} ({machine or 'C64'}, {when}):")
        out.append(f"  {message}")
        out.append("")
    ctx.show("\n".join(out))
