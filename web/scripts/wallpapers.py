"""Draws the wallpapers in src/assets/wallpapers from maths only, with no outside pictures.

Run in that folder: uv run --no-project --with numpy --with pillow python ../../../scripts/wallpapers.py
The -small ones beside them are the same pictures at 400 by 225.
"""
import numpy as np
from PIL import Image
W, H = 2560, 1440
y, x = np.mgrid[0:H, 0:W].astype(np.float32)
u, v = x / H, y / H                      # square units; u runs 0..1.78
rng = np.random.default_rng(7)

def noise(px, py, seed):
    g = np.random.default_rng(seed).uniform(0, 2 * np.pi, (64, 64)).astype(np.float32)
    xi, yi = np.floor(px).astype(int), np.floor(py).astype(int)
    fx, fy = px - xi, py - yi
    s = lambda t: t * t * t * (t * (t * 6 - 15) + 10)
    d = lambda ix, iy, dx, dy: np.cos(a := g[iy % 64, ix % 64]) * dx + np.sin(a) * dy
    a0 = d(xi, yi, fx, fy); a1 = d(xi + 1, yi, fx - 1, fy)
    b0 = d(xi, yi + 1, fx, fy - 1); b1 = d(xi + 1, yi + 1, fx - 1, fy - 1)
    top = a0 + s(fx) * (a1 - a0); bot = b0 + s(fx) * (b1 - b0)
    return top + s(fy) * (bot - top)

def fbm(px, py, seed, n=4):
    return sum(noise(px * 2**i, py * 2**i, seed + i) * .5**i for i in range(n))

def ramp(t, stops):
    t = np.clip(t, 0, 1); ks = [s[0] for s in stops]
    return np.stack([np.interp(t, ks, [int(s[1][i:i+2], 16) for s in stops]) for i in (0, 2, 4)], -1)

def save(name, rgb, grain=1.6):
    rgb = rgb + rng.normal(0, grain, (H, W, 1))          # grain also hides banding
    im = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
    im.save(f"{name}.webp", quality=82, method=6)

def light(h, k, d=(-.55, -.6, .58)):
    gy, gx = np.gradient(h * H * k)
    n = 1 / np.sqrt(gx**2 + gy**2 + 1)
    return np.clip((-gx * d[0] - gy * d[1] + d[2]) * n, 0, 1), n

# 1 Graphite: the plain black to grey gradient.
g = .62 * np.exp(-((u - 1.5)**2 / .55 + (v - .02)**2 / .5)) + .3 * np.exp(-((u - .1)**2 / .5 + (v - 1.05)**2 / .25))
save("graphite", ramp(g + .04, [(0, "0a0a0b"), (.35, "26272a"), (.7, "55575c"), (1, "8a8c91")]))

# 2 Drift: folded cloth lit from the top left. The signature one.
q = fbm(u * .9, v * .9, 11, 2)
w = u * .75 + v * 1.15 + q * 1.15
h = .055 * np.sin(w * 8.5) + .018 * np.sin(w * 19 + q * 5) + .04 * q
L, n = light(h, 1.9)
s = L**1.5 * .85 + L**14 * .5
s *= .35 + .75 * np.clip(.25 + u * .42 - v * .1, 0, 1)
save("drift", ramp(s * .74, [(0, "070708"), (.3, "1b1c1f"), (.6, "4b4d52"), (.85, "96989d"), (1, "d6d5d1")]))

# 3 Contour: a night map, height lines with every fifth one brighter.
f = fbm(u * 1.35 + 3, v * 1.35 + 9, 40, 3)
k = f * 26; gy, gx = np.gradient(k); px = np.sqrt(gx**2 + gy**2) + 1e-4
line = np.clip(1.5 - np.abs(k - np.round(k)) / px, 0, 1)
major = (np.round(k).astype(int) % 5 == 0)
base = ramp(.5 + f * .9, [(0, "09090a"), (.5, "17181a"), (1, "323438")])
save("contour", base + (line * np.where(major, 105, 38))[..., None] * np.array([1, .99, .96]))

# 4 Matrix: dots whose size follows two crossing waves, like the app's dot headings.
c = 20; cx, cy = (np.floor(x / c) + .5) * c, (np.floor(y / c) + .5) * c
U, V = cx / H, cy / H
z = .5 + .5 * np.sin(U * 5 + 2.2 * np.sin(V * 3.1 + U)) * np.cos(V * 4.2 - U * 1.4)
z = z**1.7; r = 1 + z * 6.6
dot = np.clip(r - np.hypot(x - cx, y - cy) + .5, 0, 1)
bg = ramp(v * .6 + .1, [(0, "101112"), (1, "070708")])
save("matrix", bg + dot[..., None] * (ramp(z, [(0, "2a2b2e"), (.6, "74767b"), (1, "e2e1dd")]) - bg), 1)

# 5 Eclipse: a dark disc with a thin lit rim and soft corona.
R = np.hypot(u - 1.18, v - .56); a = np.arctan2(v - .56, u - 1.18); r0 = .34
side = .5 + .5 * np.cos(a + 2.2)
cor = np.where(R > r0, np.exp(-(R - r0) / (.05 + .24 * side)), 0) * (.12 + .75 * side**2)
rim = np.exp(-((R - r0) / .0035)**2) * (.15 + .95 * side**3)
e = cor * .8 + rim + .035 + .05 * (1 - v)
e = np.where(R < r0, .012 + rim + .06 * side * np.exp((R - r0) / .05), e)
save("eclipse", ramp(e, [(0, "060607"), (.25, "2b2c2f"), (.6, "8b8c90"), (1, "f7f4ec")]))

# 6 Ember: drift's cloth in low warm light, the one with colour.
q = fbm(u * .7 + 5, v * .7 + 2, 77, 2); w = u * -.5 + v * 1.3 + q * 1.3
L, n = light(.07 * np.sin(w * 6.5) + .05 * q, 1.7, (.5, -.62, .6))
s = (L**1.6 * .8 + L**16 * .35) * (.4 + .7 * np.clip(1.1 - v, 0, 1))
save("ember", ramp(s * .74, [(0, "080706"), (.3, "231a17"), (.6, "6b4336"), (.85, "c08263"), (1, "f0cfae")]))
