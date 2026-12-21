"""Show a Transcript in a terminal or as one self-contained HTML page."""

from __future__ import annotations

import textwrap
from html import escape
from html.parser import HTMLParser

from tenderbot.demo.transcript import Bubble, Edited, Note, Pressed, Sent, Transcript, Typed

ALLOWED_TAGS = {"b", "i", "code", "pre"}


class _Plain(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def plain(telegram_html: str) -> str:
    parser = _Plain()
    parser.feed(telegram_html)
    return "".join(parser.parts)


class _Safe(HTMLParser):
    """Keeps Telegram's few formatting tags and drops everything else, links included
    unless they point at http(s)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ALLOWED_TAGS:
            self.out.append(f"<{tag}>")
            self.open.append(tag)
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("https://", "http://")):
                self.out.append(f'<a href="{escape(href)}" target="_blank" rel="noopener">')
                self.open.append("a")
            else:
                self.open.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag in ALLOWED_TAGS or tag == "a":
            closing = self.open.pop() if self.open else ""
            if closing:
                self.out.append(f"</{closing}>")

    def handle_data(self, data: str) -> None:
        self.out.append(escape(data))


def safe_html(telegram_html: str) -> str:
    parser = _Safe()
    parser.feed(telegram_html)
    parser.close()
    parser.out.extend(f"</{t}>" for t in reversed(parser.open) if t)
    return "".join(parser.out)


def _size(n: int) -> str:
    return f"{n / 1024:.1f} KB" if n >= 1024 else f"{n} B"


def to_text(transcript: Transcript, width: int = 88) -> str:
    """A plain transcript: `you` lines on the left, the bot's messages indented."""
    lines: list[str] = []

    def block(prefix: str, text: str) -> None:
        pad = " " * len(prefix)
        wrapped: list[str] = []
        for raw in text.split("\n"):
            wrapped += textwrap.wrap(raw, width - len(prefix)) or [""]
        lines.append(prefix + wrapped[0])
        lines.extend(pad + w if w else "" for w in wrapped[1:])

    for event in transcript.events:
        if isinstance(event, Note):
            lines += ["", *textwrap.wrap(f"-- {event.text}", width), ""]
        elif isinstance(event, Typed):
            block("you  > ", event.text)
        elif isinstance(event, Pressed):
            block("you  > ", f"[ {event.label} ]")
        elif isinstance(event, Sent | Edited):
            bubble = event.bubble
            body = plain(bubble.text)
            if bubble.file:
                body = f"[file] {bubble.file[0]} ({_size(bubble.file[1])})\n{body}"
            if isinstance(event, Edited):
                body += "\n(message edited)"
            block("bot  < ", body)
            for row in bubble.buttons:
                lines.append(" " * 7 + " ".join(f"[ {label} ]" for label in row))
            for row in bubble.menu:
                lines.append(" " * 7 + " ".join(f"( {label} )" for label in row))
    return "\n".join(lines).strip() + "\n"


def _bubble_html(bubble: Bubble, edited: bool) -> str:
    parts = ['<div class="msg bot" lang="uk">']
    if bubble.file:
        name, size = bubble.file
        parts.append(
            f'<div class="file"><span class="ico" aria-hidden="true"></span>'
            f"<div><b>{escape(name)}</b><br><small>{_size(size)}</small></div></div>"
        )
    parts.append(f'<div class="body">{safe_html(bubble.text)}</div>')
    if edited:
        parts.append('<div class="meta">edited</div>')
    parts.append("</div>")
    rows = []
    for row in bubble.buttons:
        cells = "".join(
            f'<span class="btn{" link" if label in bubble.links else ""}" lang="uk">'
            f"{escape(label)}</span>"
            for label in row
        )
        rows.append(f'<div class="row">{cells}</div>')
    if rows:
        parts.append(
            f'<div class="inline" aria-label="Buttons under the message">{"".join(rows)}</div>'
        )
    if bubble.menu:
        menu = "".join(
            '<div class="row">'
            + "".join(f'<span class="key" lang="uk">{escape(x)}</span>' for x in r)
            + "</div>"
            for r in bubble.menu
        )
        parts.append(f'<div class="menu" aria-label="Menu keyboard">{menu}</div>')
    return "".join(parts)


CSS = """
:root{color-scheme:dark;--bg:#0e1621;--bot:#182533;--me:#2b5278;--ink:#e8eef4;--dim:#8da2b5;
--accent:#6ab3f3;--line:#233649}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}
header{max-width:620px;margin:0 auto;padding:28px 16px 8px}
h1{font-size:1.35rem;margin:0 0 6px}
header p{margin:0 0 8px;color:var(--dim)}
main{max-width:620px;margin:0 auto;padding:8px 16px 48px}
.note{margin:22px 0 10px;padding:8px 12px;border-left:3px solid var(--accent);
color:var(--dim);font-size:.9rem}
.me{display:flex;justify-content:flex-end;margin:6px 0}
.me span{background:var(--me);padding:7px 12px;border-radius:14px 14px 4px 14px;
max-width:85%;overflow-wrap:anywhere}
.me .tap{background:transparent;border:1px dashed var(--dim);color:var(--dim);font-size:.9rem}
.msg{background:var(--bot);border-radius:14px 14px 14px 4px;padding:9px 13px;margin:6px 0 2px;
max-width:92%;white-space:pre-wrap;overflow-wrap:anywhere}
.msg a{color:var(--accent)}
.msg code{font-family:ui-monospace,Menlo,Consolas,monospace;color:#b9d3ea}
.meta{font-size:.75rem;color:var(--dim);text-align:right;margin-top:2px}
.file{display:flex;gap:10px;align-items:center;white-space:normal;margin-bottom:4px}
.ico{width:38px;height:38px;border-radius:50%;background:var(--accent);flex:none}
.inline,.menu{max-width:92%;margin:2px 0}
.row{display:flex;gap:4px;margin-bottom:4px}
.btn,.key{flex:1;text-align:center;background:#1c2e40;border-radius:8px;padding:6px 8px;
font-size:.9rem;overflow-wrap:anywhere}
.btn.link{color:var(--accent)}
.key{background:#101b27;border:1px solid var(--line);color:var(--dim)}
.menu{margin-top:6px}
footer{max-width:620px;margin:0 auto;padding:0 16px 40px;color:var(--dim);font-size:.85rem}
@media (max-width:420px){.msg{max-width:100%}.inline,.menu{max-width:100%}}
"""


def to_html(transcript: Transcript, *, title: str = "Prozorro Tender Bot demo") -> str:
    body: list[str] = []
    for event in transcript.events:
        if isinstance(event, Note):
            body.append(f'<p class="note">{escape(event.text)}</p>')
        elif isinstance(event, Typed):
            body.append(f'<div class="me"><span lang="uk">{escape(event.text)}</span></div>')
        elif isinstance(event, Pressed):
            label = escape(event.label)
            body.append(f'<div class="me"><span class="tap" lang="uk">tapped: {label}</span></div>')
        elif isinstance(event, Sent | Edited):
            body.append(_bubble_html(event.bubble, isinstance(event, Edited)))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{CSS}</style>
</head>
<body>
<header>
<h1>{escape(title)}</h1>
<p>A recorded conversation with the bot, played without a Telegram token. The dialogue, the
matcher and the notifier are the real ones. Only Telegram and the live ProZorro API are
replaced: the tenders were recorded on 1 October 2026.</p>
</header>
<main>
{chr(10).join(body)}
</main>
<footer>The bot speaks Ukrainian. Buttons are shown as chips under each message.</footer>
</body>
</html>
"""
