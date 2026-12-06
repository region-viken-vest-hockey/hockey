"""Reference-aware HTML localization and a structural offline/active-dependency checker."""

from __future__ import annotations

import html
import xml.etree.ElementTree as ET
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

_URL_ATTRS = {
    "href",
    "src",
    "poster",
    "data",
    "action",
    "formaction",
    "srcset",
    "imagesrcset",
    "xlink:href",
    "background",
    "cite",
    "longdesc",
    "manifest",
}
_ATTR = re.compile(
    r"""(?P<prefix>\s)(?P<name>[^\s=/>]+)(?P<eq>\s*=\s*)(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s>]+))"""
)


def _mapped(target: str, names: dict[str, str]) -> str:
    url = urlsplit(target)
    if url.scheme or url.netloc:
        return target
    path = Path(url.path)
    if path.name not in names:
        return target
    return urlunsplit(("", "", str(path.with_name(names[path.name])), url.query, url.fragment))


class _Rewriter(HTMLParser):
    """Collects edits for URL-bearing attributes only; text, scripts and data are never touched."""

    def __init__(self, text: str, names: dict[str, str]):
        super().__init__(convert_charrefs=False)
        self.text, self.names = text, names
        self.edits: list[tuple[int, int, str]] = []
        self.starts = [0]
        for line in text.splitlines(keepends=True):
            self.starts.append(self.starts[-1] + len(line))
        self.feed(text)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        raw = self.get_starttag_text()
        assert raw is not None  # start-tag callbacks always have source text

        def replace(match):
            name = match["name"].lower()
            if name not in _URL_ATTRS:
                return match[0]
            value = html.unescape(next(v for v in (match["double"], match["single"], match["bare"]) if v is not None))
            if name in {"srcset", "imagesrcset"}:
                value = ", ".join(
                    " ".join([_mapped(v.split()[0], self.names), *v.split()[1:]]) for v in value.split(",") if v.strip()
                )
            else:
                value = _mapped(value, self.names)
            return f'{match["prefix"]}{match["name"]}{match["eq"]}"{html.escape(value, quote=True)}"'

        changed = _ATTR.sub(replace, raw)
        line, column = self.getpos()
        start = self.starts[line - 1] + column
        self.edits.append((start, start + len(raw), changed))

    def rewritten(self) -> str:
        text = self.text
        for start, end, replacement in reversed(self.edits):
            text = text[:start] + replacement + text[end:]
        return text


def localize(root: Path, names: dict[str, str]) -> dict[str, str]:
    present = {old: new for old, new in names.items() if (root / old).is_file()}
    for page in [*root.rglob("*.html"), *root.rglob("*.htm")]:
        text = page.read_text(encoding="utf-8")
        page.write_text(_Rewriter(text, present).rewritten(), encoding="utf-8")
    for old, new in present.items():
        if old != new:
            (root / old).rename(root / new)
    return present


# --- structural offline check ----------------------------------------------------
_FORBIDDEN_TAGS = {
    "base",
    "object",
    "embed",
    "applet",
    "frame",
    "frameset",
    "animate",
    "animatemotion",
    "animatetransform",
    "set",
    "discard",
    "foreignobject",
}
_FORBIDDEN_ATTRS = {"srcdoc", "ping"}
_NAVIGATION_SCHEMES = {"http", "https", "mailto", "tel"}
_INERT_DATA = re.compile(r"^data:image/(?:png|jpe?g|gif|webp|x-icon|vnd\.microsoft\.icon)[;,]", re.I)
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\n]?|(.))", re.S)
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s"']*))\s*\)""", re.I)
_CSS_IMPORT = re.compile(r"""@import\s*(?:url\(\s*)?(?:"([^"]*)"|'([^']*)')""", re.I)
_CSS_IMAGE_SET = re.compile(r"image-set\(([^)]*)\)", re.I)
_CSS_ACTIVE = re.compile(r"expression\s*\(|-moz-binding|behavior\s*:", re.I)


def css_references(css: str) -> tuple[list[str], list[str]]:
    """(urls, problems) for the enforced CSS subset: escapes decoded, comments dropped, no active constructs."""
    css = _CSS_COMMENT.sub("", css)
    css = _CSS_ESCAPE.sub(lambda m: chr(int(m[1], 16)) if m[1] and 0 < int(m[1], 16) < 0x110000 else (m[2] or ""), css)
    problems = ["active CSS construct"] if _CSS_ACTIVE.search(css) else []
    urls = [next(g for g in m.groups() if g is not None) for m in _CSS_URL.finditer(css)]
    urls += [next(g for g in m.groups() if g is not None) for m in _CSS_IMPORT.finditer(css)]
    if re.search(r"(?:image-set|attr)\s*\(", css, re.I):
        problems.append("image-set/attr is outside the offline CSS subset")
    # Custom properties may supply tokens to resource-bearing functions. Only
    # literal non-function/non-string values are supported (colors, dimensions).
    for value in re.findall(r"(?:^|[;{])\s*--[\w-]+\s*:\s*([^;}]+)", css):
        literal = re.sub(r"(?:rgba?|hsla?)\([\d.,%\s+-]+\)", "", value, flags=re.I)
        if not re.fullmatch(r"[-\w\s#.,%'\"]*", literal):
            problems.append("dynamic custom property is outside the offline CSS subset")
    # Fail closed on constructs the restricted scanner cannot fully consume.
    if len(list(re.finditer(r"\burl\(", css, re.I))) != len(list(_CSS_URL.finditer(css))):
        problems.append("unsupported CSS URL syntax")
    if len(list(re.finditer(r"@import\b", css, re.I))) != len(list(_CSS_IMPORT.finditer(css))):
        problems.append("unsupported CSS import syntax")
    if re.search(r"(?<![-\w])(?:image|src)\s*\(", css, re.I):
        problems.append("unsupported CSS image function")
    return urls, problems


def _inert_data(target: str) -> bool:
    if _INERT_DATA.match(target):
        return True
    if not target.lower().startswith("data:image/svg+xml,"):
        return False
    try:
        svg = ET.fromstring(unquote(target.split(",", 1)[1]))
    except (ET.ParseError, ValueError):
        return False
    # Geometry only: no scripts, foreignObject, CSS, animation or references.
    return all(
        node.tag.split("}")[-1] in {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}
        and all(
            not k.lower().startswith("on")
            and k not in {"style", "href"}
            and ":" not in k
            and "}" not in k
            and "url(" not in v.lower()
            for k, v in node.attrib.items()
        )
        for node in svg.iter()
    )


def _reference_problem(target: str, base: Path, root: Path, *, navigation: bool, data_ok: bool) -> str | None:
    target = target.strip()
    if not target or target.startswith("#"):
        return None
    url = urlsplit(target)
    scheme = url.scheme.lower()
    if scheme in {"javascript", "vbscript"}:
        return f"script URL {target[:40]}"
    if scheme == "data":
        return None if data_ok and _inert_data(target) else "non-inert data: URL"
    if scheme in _NAVIGATION_SCHEMES and navigation:
        return None
    if scheme or url.netloc or target.startswith("//"):
        return f"prohibited remote dependency {target}"
    if target.startswith(("/", "\\")) or "\\" in url.path:
        return f"prohibited root-relative or backslash link {target}"
    if not url.path:
        return None
    resolved = (base / unquote(url.path)).resolve()
    if root.resolve() not in resolved.parents:
        return f"link escapes the bundle {target}"
    if not resolved.is_file():
        return f"dangling link {target}"
    return None


class _Inspector(HTMLParser):
    def __init__(self, text: str, page: Path, root: Path):
        super().__init__(convert_charrefs=True)
        self.page, self.root, self.problems, self.style = page, root, [], False
        self.feed(text)
        self.close()

    def _check(self, target: str, *, navigation=False, data_ok=False, base: Path | None = None) -> None:
        problem = _reference_problem(
            target, base or self.page.parent, self.root, navigation=navigation, data_ok=data_ok
        )
        if problem:
            self.problems.append(f"{self.page.relative_to(self.root).as_posix()}: {problem}")

    def _css(self, css: str) -> None:
        urls, problems = css_references(css)
        self.problems.extend(f"{self.page.relative_to(self.root).as_posix()}: {p}" for p in problems)
        for url in urls:
            self._check(url, data_ok=True)

    def handle_starttag(self, tag, attrs):
        names = [name.lower() for name, _ in attrs]
        if len(names) != len(set(names)):
            self.problems.append(f"{self.page.name}: duplicate attributes on <{tag}>")
        attributes = {name.lower(): value or "" for name, value in attrs}
        if tag.lower() in _FORBIDDEN_TAGS:
            self.problems.append(f"{self.page.name}: forbidden element <{tag}>")
        if tag == "meta" and attributes.get("http-equiv", "").lower() == "refresh":
            self.problems.append(f"{self.page.name}: automatic meta refresh")
        for name in _FORBIDDEN_ATTRS & attributes.keys():
            self.problems.append(f"{self.page.name}: forbidden attribute {name} on <{tag}>")
        self.style = tag == "style"
        if "style" in attributes:
            self._css(attributes["style"])
        for name in {
            "fill",
            "stroke",
            "filter",
            "mask",
            "clip-path",
            "cursor",
            "marker",
            "marker-start",
            "marker-mid",
            "marker-end",
        } & attributes.keys():
            self._css(attributes[name])
        data_ok = tag in {"img", "source"} or (tag == "link" and "icon" in attributes.get("rel", "").lower())
        for name in _URL_ATTRS & attributes.keys():
            value = attributes[name]
            if name in {"srcset", "imagesrcset"}:
                for candidate in value.split(","):
                    if candidate.strip():
                        self._check(candidate.strip().split()[0], data_ok=data_ok)
            else:
                navigation = name in {"href", "xlink:href"} and tag in {"a", "area"}
                self._check(value, navigation=navigation, data_ok=data_ok and name == "src")

    handle_startendtag = lambda self, tag, attrs: self.handle_starttag(tag, attrs)  # noqa: E731

    def handle_endtag(self, tag):
        if tag == "style":
            self.style = False

    def handle_data(self, data):
        if self.style:
            self._css(data)


def check_offline_links(root: Path) -> list[str]:
    """Problems that make a bundle depend on anything outside itself or run active remote content.

    Outbound *navigation* (http/https/mailto/tel on <a>/<area>) is permitted; every
    other reference must be a contained, existing file or an inert data: image.
    Script bodies cannot be judged structurally; the delivered bundle is also
    exercised in a network-blocked browser by the test-suite.
    """
    problems: list[str] = []
    for page in sorted([*root.rglob("*.html"), *root.rglob("*.htm"), *root.rglob("*.svg")]):
        problems.extend(_Inspector(page.read_text(encoding="utf-8"), page, root).problems)
    for sheet in sorted(root.rglob("*.css")):
        urls, css_problems = css_references(sheet.read_text(encoding="utf-8"))
        name = sheet.relative_to(root).as_posix()
        problems.extend(f"{name}: {p}" for p in css_problems)
        for url in urls:
            problem = _reference_problem(url, sheet.parent, root, navigation=False, data_ok=True)
            if problem:
                problems.append(f"{name}: {problem}")
    return problems
