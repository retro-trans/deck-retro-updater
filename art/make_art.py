"""Render the Steam library artwork (original design) with rsvg-convert.

Outputs into art/: cover.png (600x900), capsule.png (920x430), hero.png (1920x620),
logo.png (1280x360, transparent), icon.png (256x256).
"""
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
FONT = "'Noto Sans', 'DejaVu Sans', sans-serif"
JP = "'Noto Sans CJK JP', 'Noto Sans CJK TC', 'Noto Sans CJK SC', sans-serif"

DEFS = """
<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="0.35" y2="1">
    <stop offset="0" stop-color="#1b1446"/>
    <stop offset="0.55" stop-color="#2a1259"/>
    <stop offset="1" stop-color="#0b0a1f"/>
  </linearGradient>
  <radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">
    <stop offset="0" stop-color="#ff4fa3" stop-opacity="0.55"/>
    <stop offset="1" stop-color="#ff4fa3" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="disc" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#e9f6ff"/>
    <stop offset="0.35" stop-color="#9fd8ff"/>
    <stop offset="0.6" stop-color="#c9a6ff"/>
    <stop offset="1" stop-color="#ffb3d9"/>
  </linearGradient>
  <linearGradient id="arrow" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0" stop-color="#2ef2c4"/>
    <stop offset="1" stop-color="#3fa9ff"/>
  </linearGradient>
  <linearGradient id="title" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ffffff"/>
    <stop offset="1" stop-color="#ffd6ef"/>
  </linearGradient>
  <pattern id="scan" width="6" height="6" patternUnits="userSpaceOnUse">
    <rect width="6" height="3" fill="#000" fill-opacity="0.18"/>
  </pattern>
  <pattern id="grid" width="60" height="60" patternUnits="userSpaceOnUse">
    <path d="M60 0H0V60" fill="none" stroke="#7d6bff" stroke-opacity="0.16" stroke-width="2"/>
  </pattern>
</defs>
"""


def emblem(cx, cy, r):
    """Optical disc wrapped by a circular update arrow, with an あ→A badge."""
    ar = r * 1.28           # arrow ring radius
    w = r * 0.16            # arrow stroke width
    import math
    def pt(a, rad):
        return cx + rad * math.cos(math.radians(a)), cy + rad * math.sin(math.radians(a))
    # two clockwise arcs (SVG angles grow clockwise), each ending in an arrow head
    s1, e1 = pt(178, ar), pt(330, ar)
    s2, e2 = pt(358, ar), pt(150, ar)
    def head(a):
        tip = pt(a + 16, ar)
        o, i = pt(a, ar + w * 1.6), pt(a, ar - w * 1.6)
        return '<polygon points="{:.1f},{:.1f} {:.1f},{:.1f} {:.1f},{:.1f}" fill="url(#arrow)"/>'.format(*o, *tip, *i)
    badge_r = r * 0.62
    bx, by = cx + r * 0.95, cy + r * 0.95
    return """
<g>
  <circle cx="{cx}" cy="{cy}" r="{gr}" fill="url(#glow)"/>
  <path d="M{s1x:.1f},{s1y:.1f} A{ar},{ar} 0 0 1 {e1x:.1f},{e1y:.1f}" fill="none" stroke="url(#arrow)" stroke-width="{w}" stroke-linecap="round"/>
  <path d="M{s2x:.1f},{s2y:.1f} A{ar},{ar} 0 0 1 {e2x:.1f},{e2y:.1f}" fill="none" stroke="url(#arrow)" stroke-width="{w}" stroke-linecap="round"/>
  {h1}{h2}
  <circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#disc)"/>
  <circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#ffffff" stroke-opacity="0.7" stroke-width="{t1}"/>
  <path d="M{cx},{cy} m-{r6},0 a{r6},{r6} 0 0 1 {r12},0" fill="none" stroke="#ffffff" stroke-opacity="0.35" stroke-width="{t2}"/>
  <path d="M{cx},{cy} m-{r8},0 a{r8},{r8} 0 0 0 {r16},0" fill="none" stroke="#5a3d9a" stroke-opacity="0.25" stroke-width="{t2}"/>
  <circle cx="{cx}" cy="{cy}" r="{hub}" fill="#2a1259"/>
  <circle cx="{cx}" cy="{cy}" r="{hole}" fill="#0b0a1f"/>
  <circle cx="{bx}" cy="{by}" r="{br}" fill="#ff4fa3" stroke="#ffffff" stroke-width="{t1}"/>
  <text x="{bx}" y="{by}" dy="{bdy}" text-anchor="middle" font-family="{jp}" font-weight="700" font-size="{bfs}" fill="#ffffff">あ<tspan font-family="{font}" font-size="{afs}" dx="{adx}">›A</tspan></text>
</g>""".format(cx=cx, cy=cy, r=r, gr=r * 2.2, ar=ar, w=w,
               s1x=s1[0], s1y=s1[1], e1x=e1[0], e1y=e1[1], s2x=s2[0], s2y=s2[1], e2x=e2[0], e2y=e2[1],
               h1=head(330), h2=head(150), t1=max(2, r * 0.03), t2=max(2, r * 0.05),
               r6=r * 0.62, r12=r * 1.24, r8=r * 0.8, r16=r * 1.6, hub=r * 0.24, hole=r * 0.09,
               bx=bx, by=by, br=badge_r, bdy=badge_r * 0.34, bfs=badge_r * 0.82, afs=badge_r * 0.7,
               adx=badge_r * 0.02, jp=JP, font=FONT)


def background(w, h):
    return """<rect width="{w}" height="{h}" fill="url(#bg)"/>
<g transform="translate(0,{hz}) scale(1,0.45)"><rect x="-{w}" width="{w3}" height="{h}" fill="url(#grid)"/></g>
<rect width="{w}" height="{h}" fill="url(#scan)"/>""".format(w=w, h=h, hz=h * 0.62, w3=w * 3)


def title(x, y, size, anchor='middle', lines=('DECK RETRO', 'UPDATER')):
    out = []
    for i, line in enumerate(lines):
        out.append('<text x="{}" y="{}" text-anchor="{}" font-family="{}" font-weight="900" font-size="{}" '
                   'letter-spacing="{}" fill="url(#title)" stroke="#120a33" stroke-width="{}" paint-order="stroke">{}</text>'
                   .format(x, y + i * size * 1.05, anchor, FONT, size, size * 0.04, size * 0.09, line))
    return '\n'.join(out)


def subtitle(x, y, size, anchor='middle', text='FAN TRANSLATION UPDATES'):
    return ('<text x="{}" y="{}" text-anchor="{}" font-family="{}" font-weight="700" font-size="{}" '
            'letter-spacing="{}" fill="#2ef2c4">{}</text>').format(x, y, anchor, FONT, size, size * 0.18, text)


def svg(w, h, body):
    return '<svg xmlns="http://www.w3.org/2000/svg" width="{0}" height="{1}" viewBox="0 0 {0} {1}">{2}{3}</svg>'.format(w, h, DEFS, body)


ART = {
    'cover.png': (600, 900, lambda: background(600, 900) + emblem(300, 345, 150)
                  + title(300, 690, 74) + subtitle(300, 840, 26)),
    'capsule.png': (920, 430, lambda: background(920, 430) + emblem(215, 205, 118)
                    + title(445, 190, 70, 'start') + subtitle(449, 335, 22, 'start')),
    'hero.png': (1920, 620, lambda: background(1920, 620) + emblem(1520, 300, 190)),
    'logo.png': (1280, 360, lambda: title(640, 150, 118) + subtitle(640, 330, 32)),
    'icon.png': (256, 256, lambda: '<rect width="256" height="256" rx="44" fill="url(#bg)"/>' + emblem(118, 118, 66)),
}


def main():
    for name, (w, h, body) in ART.items():
        src = OUT / (name[:-4] + '.svg')
        src.write_text(svg(w, h, body()), encoding='utf-8')
        subprocess.run(['rsvg-convert', '-w', str(w), '-h', str(h), '-o', str(OUT / name), str(src)], check=True)
        src.unlink()
        print('wrote', OUT / name)


if __name__ == '__main__':
    sys.exit(main())
