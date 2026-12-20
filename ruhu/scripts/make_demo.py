#!/usr/bin/env python3
"""Build a self-contained demo project from code alone: 32 arc stills (landscape and
portrait), an original 22-second score and a shots.json manifest.

Nothing is downloaded and no outside media is used, so the renderer can be tried,
tested and benchmarked anywhere:

    python3 scripts/make_demo.py
    python3 scripts/render.py --shots examples/demo/shots.json --language both
"""
from __future__ import annotations
import argparse, json, math, wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SR = 44100
BPM = 120.0
SECONDS = 22.0

# One colour field per shot, alternating cool and warm (index parity).
PALETTE = [
    ('青', 'TEAL', (18, 92, 104)), ('朱', 'VERMILION', (178, 58, 38)),
    ('靛', 'INDIGO', (34, 48, 112)), ('赭', 'OCHRE', (176, 112, 40)),
    ('松', 'PINE', (28, 86, 62)), ('琥珀', 'AMBER', (196, 128, 30)),
    ('藏蓝', 'NAVY', (20, 34, 74)), ('胭脂', 'ROUGE', (150, 36, 62)),
    ('黛', 'SLATE', (52, 66, 84)), ('杏', 'APRICOT', (214, 132, 82)),
]
FORMS = [
    ('穹顶', 'DOME'), ('圆环', 'RING'), ('彩虹', 'RAINBOW'), ('拱门', 'ARCH'),
    ('车轮', 'WHEEL'), ('新月', 'CRESCENT'), ('镜头', 'LENS'), ('日出', 'SUNRISE'),
    ('拱桥', 'BRIDGE'), ('鼓面', 'DRUM'), ('条纹', 'STRIPES'), ('种子', 'SEEDS'),
]

def smooth(d: np.ndarray, aa: float = 1.2) -> np.ndarray:
    """Anti-aliased coverage from a signed distance (negative inside)."""
    return np.clip(.5 - d / aa, 0, 1)

def tint(rgb, k: float) -> np.ndarray:
    c = np.array(rgb, dtype=np.float32)
    return np.clip(c + (255 - c) * k, 0, 255) if k >= 0 else c * (1 + k)

def form_mask(kind: str, X, Y, cx, by, R) -> tuple[np.ndarray, np.ndarray]:
    """Coverage of the motif and a 0..1 shading term. Every form shares one circle:
    centre (cx, by), radius R, so hard cuts read as one curve transforming."""
    dx, dy = X - cx, Y - by
    r = np.hypot(dx, dy)
    above = smooth(Y - by)
    disc = smooth(r - R) * above
    shade = np.clip(1 - (by - Y) / (R * 1.15), 0, 1)
    if kind == 'DOME':
        return disc, shade
    if kind == 'RING':
        return smooth(np.abs(r - R * .82) - R * .14) * above, shade
    if kind == 'RAINBOW':
        bands = sum(smooth(np.abs(r - R * f) - R * .055) for f in (.60, .76, .92))
        return np.clip(bands, 0, 1) * above, np.clip(r / R, 0, 1)
    if kind == 'ARCH':
        doorway = smooth(r - R * .56) * above
        return np.clip(disc - doorway, 0, 1), shade
    if kind == 'WHEEL':
        rim = smooth(np.abs(r - R * .9) - R * .07)
        hub = smooth(r - R * .14)
        ang = np.arctan2(-dy, dx)
        spokes = smooth(np.abs(np.sin(ang * 6)) * r - R * .022) * smooth(r - R * .9)
        return np.clip(rim + hub + spokes, 0, 1) * above, shade
    if kind == 'CRESCENT':
        bite = smooth(np.hypot(dx - R * .38, dy) - R * .80)
        return np.clip(disc - bite, 0, 1), np.clip(-dx / R * .5 + .6, 0, 1)
    if kind == 'LENS':
        rings = (np.floor(r / (R * .17)) % 2 == 0).astype(np.float32) * .35 + .65
        return disc, shade * rings
    if kind == 'SUNRISE':
        return disc, np.clip(1 - r / R, 0, 1) * .6 + .4
    if kind == 'BRIDGE':
        deck = smooth(np.abs(r - R * .9) - R * .05) * above
        mirror = smooth(np.abs(r - R * .9) - R * .05) * smooth(by - Y) * np.clip(1 - (Y - by) / (R * .7), 0, 1) * .45
        return np.clip(deck + mirror, 0, 1), shade
    if kind == 'DRUM':
        top = smooth(np.hypot(dx / R, (dy + R * .55) / (R * .26)) * R - R)
        body = smooth(np.abs(dx) - R) * smooth(Y - by) * smooth((by - R * .55) - Y)
        return np.clip(np.maximum(top, body), 0, 1), np.where(top > .5, 1.0, .62)
    if kind == 'STRIPES':
        stripes = (np.floor((by - Y) / (R * .12)) % 2 == 0).astype(np.float32) * .4 + .6
        return disc, shade * stripes
    if kind == 'SEEDS':
        gx, gy = (dx / (R * .16)), ((by - Y) / (R * .16))
        dots = smooth(np.hypot(gx - np.round(gx), gy - np.round(gy)) * R * .16 - R * .05)
        return dots * smooth(r - R) * above, shade
    raise ValueError(kind)

def still(kind: str, colour, w: int, h: int, seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    Y, X = np.mgrid[0:h, 0:w].astype(np.float32)
    portrait = h > w
    cx, by = w / 2, h * (.80 if portrait else .86)
    R = w * (.36 if portrait else .235)
    base = np.array(colour, dtype=np.float32)
    # Colour field: a soft top-to-bottom falloff and a gentle glow behind the motif.
    field = base * (1.06 - .16 * (Y / h))[..., None]
    glow = np.exp(-((X - cx) ** 2 + (Y - by + R * .4) ** 2) / (2 * (R * 1.25) ** 2))[..., None]
    field = field + (tint(colour, .35) - base) * glow * .55
    cover, shade = form_mask(kind, X, Y, cx, by, R)
    light, dark = tint(colour, .62), tint(colour, .12)
    fill = dark + (light - dark) * shade[..., None]
    # Soft contact shadow under the curve.
    sh = Image.fromarray((cover * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(R * .06))
    shadow = np.asarray(sh, dtype=np.float32)[..., None] / 255
    img = field * (1 - shadow * .28)
    img = img * (1 - cover[..., None]) + fill * cover[..., None]
    # Horizon line, film grain.
    img[np.abs(Y - by) < 1.0] = img[np.abs(Y - by) < 1.0] * .82
    img += rng.normal(0, 2.2, img.shape).astype(np.float32)
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))

# ---------- score ----------
def score(seconds: float = SECONDS) -> np.ndarray:
    n = int(SR * seconds); t = np.arange(n) / SR
    beat = 60 / BPM
    out = np.zeros((n, 2), dtype=np.float32)
    rng = np.random.default_rng(7)
    def add(start: float, sig: np.ndarray, pan: float = 0, gain: float = 1):
        i = int(start * SR); j = min(n, i + len(sig))
        if i >= n or j <= i: return
        s = sig[:j - i] * gain
        out[i:j, 0] += s * (1 - max(0, pan)); out[i:j, 1] += s * (1 + min(0, pan))
    def kick():
        k = np.arange(int(.38 * SR)) / SR
        f = 46 + 110 * np.exp(-k * 32)
        return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-k * 9)
    def clap():
        k = np.arange(int(.22 * SR)) / SR
        return np.convolve(rng.normal(0, 1, len(k)), np.ones(6) / 6, 'same') * np.exp(-k * 22)
    def hat(open_: bool = False):
        k = np.arange(int((.16 if open_ else .05) * SR)) / SR
        x = rng.normal(0, 1, len(k)); x = x - np.convolve(x, np.ones(3) / 3, 'same')
        return x * np.exp(-k * (14 if open_ else 70))
    roots = [57, 53, 60, 55]  # A3 F3 C4 G3: Am F C G
    def note(midi: float, dur: float, kind: str):
        k = np.arange(int(dur * SR)) / SR; f = 440 * 2 ** ((midi - 69) / 12)
        if kind == 'bass':
            x = np.sin(2 * np.pi * f / 2 * k) + .3 * np.sin(2 * np.pi * f * k)
            return x * np.minimum(1, k * 60) * np.exp(-k * 2.2)
        x = sum(np.sin(2 * np.pi * f * d * k + p) for d, p in ((1, 0), (1.004, 1.3), (.996, 2.1), (2, .4)))
        env = np.minimum(1, k / .35) * np.minimum(1, (dur - k) / .4)
        return x / 4 * env
    bars = int(seconds / (beat * 4)) + 1
    climax_end = 19.2  # bridge + final card after this
    for b in range(bars):
        t0 = b * beat * 4; root = roots[b % 4]
        if t0 < climax_end:
            for m in (0, 3, 7, 12):
                third = 4 if root in (53, 60, 55) else 3  # major on F, C, G; minor on A
                add(t0, note(root + (third if m == 3 else m), beat * 4, 'pad'), pan=(m - 6) / 12, gain=.10)
        for q in range(4):
            tb = t0 + q * beat
            if tb >= climax_end: break
            add(tb, kick(), gain=.95)
            if q in (1, 3): add(tb, clap(), pan=.1, gain=.26)
            add(tb, note(root - 12, beat * .9, 'bass'), gain=.42)
            sub = 4 if 12 <= tb < climax_end else 2
            for s in range(sub):
                add(tb + s * beat / sub, hat(open_=(s == sub - 1 and q == 3)), pan=-.3 + .6 * (s % 2), gain=.11)
    # Riser into the bridge, then one wide hit and a long tail for the final card.
    rlen = 2.0; k = np.arange(int(rlen * SR)) / SR
    riser = rng.normal(0, 1, len(k)) * (k / rlen) ** 2
    add(climax_end - rlen, np.convolve(riser, np.ones(9) / 9, 'same'), gain=.22)
    hit_t = climax_end
    add(hit_t, kick(), gain=1.0)
    for m in (0, 7, 12, 16, 19):
        add(hit_t, note(57 + m, seconds - hit_t, 'pad') * np.exp(-np.arange(int((seconds - hit_t) * SR)) / SR * .6), pan=(m - 9) / 20, gain=.16)
    tail = rng.normal(0, 1, int(2.5 * SR)) * np.exp(-np.arange(int(2.5 * SR)) / SR * 2.4)
    add(hit_t, np.convolve(tail, np.ones(40) / 40, 'same'), gain=.5)
    fade = np.clip((seconds - t) / .6, 0, 1)
    out *= fade[:, None]
    out /= max(1e-6, np.max(np.abs(out))) / .89
    return out

def write_wav(path: Path, audio: np.ndarray) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(2); f.setsampwidth(2); f.setframerate(SR); f.writeframes(pcm.tobytes())

def main() -> int:
    p = argparse.ArgumentParser(description='Generate the code-only arc-film demo project.')
    p.add_argument('--out', default=str(ROOT / 'examples' / 'demo'))
    p.add_argument('--shots', type=int, default=32, help='Number of shots including the opener and the two closing cards.')
    p.add_argument('--no-vertical', action='store_true', help='Skip the 1080x1920 portrait stills.')
    a = p.parse_args()
    out = Path(a.out).resolve(); (out / 'assets' / 'stills').mkdir(parents=True, exist_ok=True)
    if not a.no_vertical: (out / 'assets' / 'stills-vertical').mkdir(parents=True, exist_ok=True)
    count = max(6, a.shots)
    plan = [('SUNRISE', 1, '圆弧', 'ARC FILM')]
    for i in range(count - 3):
        zh, en = FORMS[i % len(FORMS)]
        cz, ce, _ = PALETTE[(i + 2) % len(PALETTE)]
        plan.append((en, (i + 2) % len(PALETTE), f'{cz} · {zh}', f'{ce} · {en}'))
    plan += [('RING', 6, '这就是', 'THIS IS'), ('SUNRISE', 1, '圆弧', 'ARC FILM')]
    shots = []
    for n, (kind, ci, zh, en) in enumerate(plan, 1):
        sid = f'{n:02d}'; colour = PALETTE[ci][2]
        reuse = n == len(plan)  # the final card is a bookend of the opener
        src = f'assets/stills/{"01" if reuse else sid}.jpg'
        if not reuse:
            still(kind, colour, 1920, 1080, n).save(out / src, quality=94, subsampling=0)
        entry = {'id': sid, 'title': {'zh': zh, 'en': en}, 'source': {'type': 'image', 'src': src},
                 'prompt': f'{en.split(" · ")[-1].title()} silhouette, centred low in frame on a flat {PALETTE[ci][1].lower()} field, soft studio light.',
                 'motion': 'push-in' if n % 2 else 'drift-left', 'title_area': [0.22, 0.12, 0.56, 0.17]}
        if not a.no_vertical:
            vsrc = f'assets/stills-vertical/{"01" if reuse else sid}.jpg'
            if not reuse:
                still(kind, colour, 1080, 1920, n + 100).save(out / vsrc, quality=94, subsampling=0)
            entry['source']['sourceVertical'] = vsrc
        if n == len(plan): entry['outro'] = True
        shots.append(entry)
    write_wav(out / 'assets' / 'score.wav', score())
    manifest = {'project': 'arc-film demo (code-generated)', 'version': 1, 'durationSeconds': SECONDS, 'fps': 30,
                'canvas': {'16:9': [1920, 1080], '9:16': [1080, 1920]},
                'aspectRatios': ['16:9'] + ([] if a.no_vertical else ['9:16']), 'languages': ['zh', 'en', 'both'],
                'music': 'assets/score.wav', 'shots': shots}
    (out / 'shots.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Demo ready: {out / "shots.json"} ({len(shots)} shots, {SECONDS:.0f} s score)')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
