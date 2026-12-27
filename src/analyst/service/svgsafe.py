"""SVG графика, присланный окном, попадает в HTML только после разбора как XML и проверки по спискам разрешённого.

Не проходит целиком (а не чинится): внешние сущности и DOCTYPE, любые элементы вне списка (script, foreignObject, image, use, a, style…),
обработчики on*, ссылки href и xlink:href, `style` со ссылкой `url(...)` кроме `url(#внутренняя)`, чужие пространства имён, размер больше 2 МБ.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

MAX_BYTES = 2 * 1024 * 1024
SVG_NS = "http://www.w3.org/2000/svg"
ELEMENTS = {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "title", "desc", "defs",
            "lineargradient", "radialgradient", "stop", "clippath"}
ATTRS = {
    "id", "class", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "width", "height", "d", "points", "transform",
    "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
    "opacity", "fill-opacity", "stroke-opacity", "fill-rule", "clip-rule", "font-size", "font-family", "font-weight", "font-style",
    "text-anchor", "dominant-baseline", "alignment-baseline", "letter-spacing", "dx", "dy", "viewbox", "preserveaspectratio", "xmlns",
    "role", "aria-label", "aria-hidden", "offset", "stop-color", "stop-opacity", "gradientunits", "gradienttransform", "clip-path",
    "style", "version", "x-unused",
}
STYLE_PROPS = {"fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity", "fill-opacity",
               "stroke-opacity", "font-size", "font-family", "font-weight", "font-style", "text-anchor", "dominant-baseline", "letter-spacing"}
_URL = re.compile(r"url\(\s*([^)]*)\)", re.I)
_BAD_VALUE = re.compile(r"javascript:|@import|<|\\|&#|data:|/\*|//", re.I)
_CALL = re.compile(r"([A-Za-z-]*)\s*\(")
CALLS = {"url", "rgb", "rgba", "hsl", "hsla", "translate", "scale", "rotate", "matrix", "skewx", "skewy"}  # остальные функции (image-set, expression…) — отказ
MAX_DEPTH = 40


class Rejected(Exception):
    pass


def _check_value(value: str) -> None:
    if _BAD_VALUE.search(value):
        raise Rejected("dangerous attribute value")
    if any(m.group(1).lower() not in CALLS for m in _CALL.finditer(value)):
        raise Rejected("function not in the allowed list")
    for m in _URL.finditer(value):
        if not re.fullmatch(r"['\"]?#[A-Za-z0-9_.:-]+['\"]?", m.group(1).strip()):
            raise Rejected("reference outside the drawing")


def _check_style(value: str) -> None:
    _check_value(value)
    for decl in value.split(";"):
        if not decl.strip():
            continue
        prop, _, val = decl.partition(":")
        if prop.strip().lower() not in STYLE_PROPS or not val.strip():
            raise Rejected("style property not in the allowed list")


def _local(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


def _parse(svg: str) -> ET.Element:
    """Разбор с пределом вложенности: слишком глубокий рисунок отклоняется до построения дерева целиком."""
    parser = ET.XMLPullParser(events=("start", "end"))
    depth = 0
    for i in range(0, len(svg), 65536):
        parser.feed(svg[i:i + 65536])
        for kind, _ in parser.read_events():
            depth += 1 if kind == "start" else -1
            if depth > MAX_DEPTH:
                raise Rejected("nesting is too deep")
    parser.close()
    return ET.fromstring(svg)


def sanitize(svg: str) -> str:
    """Возвращает безопасный SVG или поднимает Rejected с причиной (без значений из рисунка)."""
    if not isinstance(svg, str) or len(svg.encode("utf-8")) > MAX_BYTES:
        raise Rejected("drawing is too large")
    head = svg.lstrip()[:2000].lower()
    if "<!doctype" in svg.lower() or "<!entity" in svg.lower() or "<?xml-stylesheet" in svg.lower():
        raise Rejected("DOCTYPE and entities are not allowed")
    if not head.startswith(("<svg", "<?xml")):
        raise Rejected("not an SVG")
    try:
        root = _parse(svg)
    except ET.ParseError:
        raise Rejected("cannot be parsed as XML") from None
    if _local(root.tag) != (SVG_NS, "svg") and _local(root.tag) != ("", "svg"):
        raise Rejected("root is not svg")
    for el in root.iter():
        if not isinstance(el.tag, str):
            raise Rejected("processing nodes are not allowed")
        ns, name = _local(el.tag)
        if ns not in ("", SVG_NS) or name.lower() not in ELEMENTS:
            raise Rejected(f"element {name[:20]} is not allowed")
        for attr, value in el.attrib.items():
            ans, aname = _local(attr)
            low = aname.lower()
            if ans or low.startswith("on") or "href" in low or low not in ATTRS:
                raise Rejected(f"attribute {aname[:20]} is not allowed")
            if low == "style":
                _check_style(value)
            elif low in ("xmlns",):
                if value != SVG_NS:
                    raise Rejected("foreign namespace")
            else:
                _check_value(value)
    ET.register_namespace("", SVG_NS)
    out = ET.tostring(root, encoding="unicode")
    if "xmlns=" not in out.split(">", 1)[0]:
        out = out.replace("<svg", f'<svg xmlns="{SVG_NS}"', 1)
    return out
