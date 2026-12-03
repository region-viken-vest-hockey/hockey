"""Reference-aware HTML localization and structural offline dependency checks."""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

_URL_ATTRS = {"href", "src", "poster", "data", "action", "formaction", "srcset"}
_ATTR = re.compile(r'''(?P<prefix>\s)(?P<name>[^\s=/>]+)(?P<eq>\s*=\s*)(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s>]+))''')
_CSS_URL = re.compile(r'''url\(\s*["']?([^\s)"']+)|@import\s+["']([^"']+)''', re.I)


def _mapped(target: str, names: dict[str, str]) -> str:
    url = urlsplit(target)
    if url.scheme or url.netloc:
        return target
    path = Path(url.path)
    if path.name not in names:
        return target
    return urlunsplit(("", "", str(path.with_name(names[path.name])), url.query, url.fragment))


class _References(HTMLParser):
    def __init__(self, text: str, names: dict[str, str] | None = None):
        super().__init__(convert_charrefs=False)
        self.text, self.names = text, names or {}
        self.edits: list[tuple[int, int, str]] = []
        self.references: list[tuple[str, bool]] = []
        self.problems: list[str] = []
        self.style = False
        self.starts = [0]
        for line in text.splitlines(keepends=True):
            self.starts.append(self.starts[-1] + len(line))
        self.feed(text)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "base":
            self.problems.append("base element changes relative URL resolution")
        if tag == "meta" and str(attributes.get("http-equiv", "")).lower() == "refresh":
            self.problems.append("automatic meta refresh")
        self.style = tag == "style"
        for name, value in attrs:
            if not value:
                continue
            if name == "style":
                self._css(value)
            if name not in _URL_ATTRS:
                continue  # data-excluded-href is evidence, not navigation
            values = [v.strip().split()[0] for v in value.split(",") if v.strip()] if name == "srcset" else [value]
            for target in values:
                navigation = name == "href" and tag in {"a", "area"}
                self.references.append((target, navigation))
        if self.names:
            raw = self.get_starttag_text()

            def replace(match):
                name = match["name"].lower()
                if name not in _URL_ATTRS:
                    return match[0]
                value = html.unescape(next(v for v in (match["double"], match["single"], match["bare"]) if v is not None))
                if name == "srcset":
                    value = ", ".join(" ".join([_mapped(v.split()[0], self.names), *v.split()[1:]]) for v in value.split(",") if v.strip())
                else:
                    value = _mapped(value, self.names)
                return f'{match["prefix"]}{match["name"]}{match["eq"]}"{html.escape(value, quote=True)}"'

            changed = _ATTR.sub(replace, raw)
            line, column = self.getpos()
            start = self.starts[line - 1] + column
            self.edits.append((start, start + len(raw), changed))

    def handle_endtag(self, tag):
        if tag == "style":
            self.style = False

    def handle_data(self, data):
        if self.style:
            self._css(data)

    def _css(self, css):
        for match in _CSS_URL.finditer(css):
            self.references.append((match[1] or match[2], False))

    def rewritten(self) -> str:
        text = self.text
        for start, end, replacement in reversed(self.edits):
            text = text[:start] + replacement + text[end:]
        return text


def localize(root: Path, names: dict[str, str]) -> dict[str, str]:
    present = {old: new for old, new in names.items() if (root / old).is_file()}
    for page in [*root.rglob("*.html"), *root.rglob("*.htm")]:
        text = page.read_text(encoding="utf-8")
        page.write_text(_References(text, present).rewritten(), encoding="utf-8")
    for old, new in present.items():
        if old != new:
            (root / old).rename(root / new)
    return present


def check_offline_links(root: Path) -> list[str]:
    problems = []
    for page in sorted([*root.rglob("*.html"), *root.rglob("*.htm")]):
        parsed = _References(page.read_text(encoding="utf-8"))
        prefix = page.relative_to(root).as_posix()
        problems.extend(f"{prefix}: {p}" for p in parsed.problems)
        for target, navigation in parsed.references:
            target = target.strip()
            if not target or target.startswith("#"):
                continue
            url = urlsplit(target)
            if navigation and url.scheme in {"https", "http", "mailto", "tel"}:
                continue
            if not navigation and url.scheme == "data":
                continue
            if url.scheme or url.netloc or target.startswith(("/", "\\")):
                problems.append(f"{prefix}: prohibited dependency/link {target}")
                continue
            path = (page.parent / unquote(url.path)).resolve()
            if root.resolve() not in path.parents or not path.is_file():
                problems.append(f"{prefix}: dangling link {target}")
    for sheet in root.rglob("*.css"):
        parsed = _References("")
        parsed._css(sheet.read_text(encoding="utf-8"))
        for target, _ in parsed.references:
            url = urlsplit(target)
            if (url.scheme and url.scheme != "data") or url.netloc:
                problems.append(f"{sheet.name}: remote CSS dependency {target}")
    return problems
