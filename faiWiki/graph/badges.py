"""Original type badges. Only this bounded set of SVGs is served."""
from hashlib import sha256
from html import escape
import re

COLORS = ("#79d9be", "#f2c575", "#92bafa", "#dd9fef", "#f89f89", "#9ed68b", "#82d6ed")


def glyph(label, english, group):
    """Render at most two characters, also readable at the diagram's small scale."""
    accent = COLORS[sum(group.encode()) % len(COLORS)]
    letters = "".join(re.findall(r"[\u3400-\u9fff]", label))
    if letters:
        initials = letters[:2]
    else:
        words = re.findall("[A-Za-z0-9]+", english)
        initials = ("".join(word[0] for word in words) if len(words)>1 else english)[:2].upper()
    text = escape(initials)
    size = 26 if len(initials) == 2 else 36
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<title>{escape(label)}</title>
<rect x="2" y="2" width="60" height="60" rx="14" fill="#14232e" stroke="{accent}" stroke-width="3"/>
<text x="32" y="42" fill="{accent}" text-anchor="middle" font-family="sans-serif"
 font-size="{size}" font-weight="bold">{text}</text></svg>""".encode()


def install(nodes, translations):
    images = {}
    for key, node in nodes.items():
        path = "/badges/" + sha256(key.encode()).hexdigest()[:20] + ".svg"
        node["icon"] = path
        images[path] = glyph(node["label"], key, node["group"])
    for i, quality in enumerate(translations["qualities"]):
        path = f"/badges/quality-{i}.svg"
        quality["icon"] = path
        images[path] = glyph(quality["zh"], quality["en"], quality["en"])
    return images
