"""Serialize approved explanations in native Back Extra, scoped by native card ordinal."""
import html
import re
from html.parser import HTMLParser

# Mark only add-on-owned blocks. All user/model text inside these blocks is escaped.
BLOCK = re.compile(r'<!--smart-io:(\d+):(\d+)--><style>[^<]*</style>'
                   r'<div[^>]*>(<b>[^<]*</b> [^<]*)</div><!--/smart-io-->')


def location(card, index):
    if type(card) is not int or card < 1 or type(index) is not int or index < 0:
        raise ValueError("Invalid native mask location.")
    return card, index


def block(card, index, body):
    cls = f"smart-io-card-{card}"
    return (f'<!--smart-io:{card}:{index}--><style>.card{card} .{cls}{{display:block!important}}</style>'
            f'<div class="{cls}" style="display:none">{body}</div><!--/smart-io-->')


def update_extras(before, lines, moves):
    if not isinstance(lines, list) or len(lines) > 100 or not isinstance(moves, list) or len(moves) > 1000:
        raise ValueError("Invalid Back Extra edits.")
    mapping = {}
    for move in moves:
        source = location(*move["from"])
        mapping[source] = location(*move["to"]) if move["to"] is not None else None

    def relocate(match):
        old = tuple(map(int, match.group(1, 2)))
        if old not in mapping:
            return match.group()
        target = mapping[old]
        return block(*target, match[3]) if target else ""

    after = BLOCK.sub(relocate, before)
    for line in lines:
        card, index = location(line["card"], line["index"])
        topic, text = line["topic"], line["text"]
        if not all(isinstance(s, str) and 0 < len(s) <= limit for s, limit in ((topic, 120), (text, 1200))):
            raise ValueError("Invalid explanation.")
        after += block(card, index, f"<b>{html.escape(topic)}</b> {html.escape(text)}")
    return after


class ReviewMaskColors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.colors = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if not {"cloze", "cloze-highlight"}.intersection((attrs.get("class") or "").split()):
            return
        color = attrs.get("data-fill") or ""
        if re.fullmatch(r"hsl\(\d{1,3},85%,66%\)|rgb\(\d{1,3},\d{1,3},\d{1,3}\)", color) and attrs.get("data-shape") == "rect":
            self.colors.add(color)


def card_html(source, card, kind):
    """Desktop reviewer and Browser preview receive only the matching explanation."""
    if ",85%,66%)" in source or "rgb(" in source:
        masks = ReviewMaskColors()
        masks.feed(source)
        if len(masks.colors) == 1:
            color = next(iter(masks.colors))
            source = ("<style>#image-occlusion-canvas{--active-shape-color:" + color
                      + "}</style>" + source)
    if "<!--smart-io:" not in source:
        return source
    ordinal = card.ord + 1
    def visible(match):
        if kind.endswith("Answer") and int(match[1]) == ordinal:
            return "<div>" + match[3] + "</div>"
        return ""
    return BLOCK.sub(visible, source)
