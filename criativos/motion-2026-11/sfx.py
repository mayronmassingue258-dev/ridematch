"""Faixa de efeitos sonoros do motion RideMatch (sintetizada, sem samples de terceiros).
Gera sfx_ridematch.wav (48 kHz, estéreo) sincronizado com motion.html (33 s)."""
import numpy as np, wave, sys

SR = 48000
DUR = 33.0
rng = np.random.default_rng(7)
L = np.zeros(int(SR * DUR)); R = np.zeros_like(L)

def t_(d): return np.arange(int(SR * d)) / SR

def lowpass(x, cutoff):
    """Filtro de 1 polo com corte variável (array ou escalar)."""
    cutoff = np.broadcast_to(np.asarray(cutoff, float), x.shape)
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = np.zeros_like(x); s = 0.0
    for i in range(len(x)):
        s = a[i] * s + (1 - a[i]) * x[i]; y[i] = s
    return y

def place(sig, at, gain=1.0, pan=0.0):
    i = int(at * SR); n = min(len(sig), len(L) - i)
    if n <= 0: return
    l = np.cos((pan + 1) * np.pi / 4); r = np.sin((pan + 1) * np.pi / 4)
    L[i:i+n] += sig[:n] * gain * l * 1.414; R[i:i+n] += sig[:n] * gain * r * 1.414

def whoosh(d=0.6, f0=300, f1=4000, up=True):
    t = t_(d); x = rng.standard_normal(len(t))
    k = t / d
    cut = f0 + (f1 - f0) * (k if up else 1 - k) ** 1.5
    env = np.sin(np.pi * np.clip(k, 0, 1)) ** 2
    y = lowpass(x, cut) - lowpass(x, cut * 0.25)
    return y * env / (np.abs(y).max() + 1e-9)

def pop(f0=900, f1=180, d=0.12):
    t = t_(d); f = f1 + (f0 - f1) * np.exp(-t * 40)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * np.exp(-t * 28)

def bell(f=1760, d=1.2, decay=4.5, partials=((1, 1), (2.76, .35), (5.4, .15), (2, .25))):
    t = t_(d); y = sum(a * np.sin(2 * np.pi * f * m * t) * np.exp(-t * decay * (1 + m * .3)) for m, a in partials)
    att = np.clip(t / 0.004, 0, 1)
    return y * att / sum(a for _, a in partials)

def tick(f=2600, d=0.035):
    t = t_(d); return (np.sin(2 * np.pi * f * t) + .5 * rng.standard_normal(len(t))) * np.exp(-t * 160)

def thud(f=90, d=0.25):
    t = t_(d); ph = 2 * np.pi * np.cumsum(f + 120 * np.exp(-t * 30)) / SR
    return np.sin(ph) * np.exp(-t * 14)

def riser(d=0.9, f0=200, f1=900):
    t = t_(d); k = t / d; f = f0 * (f1 / f0) ** k
    ph = 2 * np.pi * np.cumsum(f) / SR
    saw = 2 * ((ph / (2 * np.pi)) % 1) - 1
    y = lowpass(saw, 600 + 3000 * k) * (k ** 1.5)
    return y / (np.abs(y).max() + 1e-9)

def chime(notes=(1046.5, 1318.5, 1568.0), gap=0.09):
    out = np.zeros(int(SR * (gap * len(notes) + 1.2)))
    for i, f in enumerate(notes):
        b = bell(f, 1.0, 5.0); s = int(i * gap * SR); out[s:s+len(b)] += b
    return out / len(notes) * 1.6

def coin():
    a = bell(1975.5, .5, 9); b = bell(2637.0, .6, 8)
    out = np.zeros(int(SR * .7)); out[:len(a)] += a; s = int(.07 * SR); out[s:s+len(b)] += b
    return out * .7

def kaching():
    out = np.zeros(int(SR * 1.3))
    n = rng.standard_normal(int(SR * .08)) * np.exp(-t_(.08) * 50)
    out[:len(n)] += (n - lowpass(n, 3000)) * .5
    b = bell(2093, 1.2, 3.5); s = int(.05 * SR); out[s:s+len(b)] += b
    b2 = bell(3136, 1.0, 4.0); s = int(.12 * SR); out[s:s+len(b2)] += b2 * .6
    return out * .8

# ---------------- pistas (segundos) ----------------
# 1 · logótipo
place(whoosh(1.0, 120, 2500), 0.00, .55)
place(pop(700, 140, .18), 0.25, .9)
place(thud(70, .5), 0.25, .7)
place(whoosh(.45, 800, 6000), 0.95, .25, .3)    # ponto a cair
place(bell(1568, 1.6, 3.0), 1.30, .55)            # "plim" do ponto ao assentar
place(tick(3500), 1.47, .25); place(tick(3500), 1.58, .15)  # pequenos ressaltos
place(whoosh(.5, 400, 3500), 1.55, .35, -.2)     # wordmark
place(whoosh(.55, 300, 5000), 2.85, .6)           # transição circular
# 2 · cidades
place(thud(110, .2), 3.40, .5); place(thud(110, .2), 3.60, .5)
for i, at in enumerate([4.10, 5.0, 5.7, 6.4]):
    place(tick(2400 + i * 200), at, .45, (-.4, .4, -.2, .2)[i]); place(whoosh(.25, 900, 4000), at - .05, .18)
place(bell(1318.5, 1.0, 4), 7.10, .4); place(bell(1975.5, 1.0, 4), 7.16, .3)
place(whoosh(.5, 250, 4500), 7.75, .6)
# 3 · pesquisa
place(whoosh(.7, 200, 2000), 8.25, .5)
place(thud(80, .3), 8.95, .5)
for i, at in enumerate([9.6, 9.95, 10.3, 10.65]):
    place(pop(1000 + i * 150, 300, .1), at, .55, (-.6, .6, -.6, .6)[i])
place(whoosh(1.5, 300, 900), 10.0, .15)          # deslizar da lista
place(whoosh(.45, 300, 5000, up=False), 12.75, .55)
# 4 · reserva
place(whoosh(.6, 200, 3000), 13.40, .45, .4)
place(riser(.9, 180, 700), 14.85, .35)
place(pop(600, 150, .16), 15.72, .8); place(thud(90, .3), 15.72, .5)
for k in range(18):                                # contador a subir (desacelera)
    at = 15.9 + 1.1 * (1 - (1 - k / 18) ** 2)
    place(tick(3000 + k * 40, .02), at, .22)
place(kaching(), 17.0, .7)
place(whoosh(.45, 300, 5000), 17.95, .55)
# 5 · pagamento
for i, at in enumerate([18.6, 18.8, 19.0]):
    place(thud(120 + i * 20, .2), at + .3, .55, (-.5, 0, .5)[i])
place(whoosh(.6, 250, 2500), 19.15, .4)
place(tick(2000, .03), 20.45, .3)
place(chime(), 20.55, .75)                         # reserva confirmada
place(whoosh(.5, 3000, 200, up=True), 22.35, .45)
# 6 · donos
place(thud(55, .7), 22.45, .6)
place(riser(1.0, 150, 600), 23.0, .3)
place(bell(1046.5, 1.0, 4.0), 24.0, .35)
place(coin(), 24.7, .55, -.3); place(coin(), 25.1, .5, .3)
# 7 · fecho
place(whoosh(.7, 200, 6000), 26.75, .65)
place(pop(800, 160, .18), 27.15, .9); place(thud(65, .5), 27.15, .7)
place(whoosh(.5, 600, 5000), 27.7, .35, .3)
place(bell(1568, 1.8, 2.5), 28.3, .4)
for i in range(4):
    place(tick(2200 + i * 300, .03), 30.0 + i * .28, .35, (-.4, -.1, .1, .4)[i])
place(pop(900, 250, .14), 31.3, .8)
place(chime((1568.0, 2093.0, 2637.0), .07), 31.35, .55)

mix = np.stack([L, R], 1)
mix = np.tanh(mix * 1.1)                     # limitador suave
mix *= 0.89 / np.abs(mix).max()
fade = int(SR * .6); mix[-fade:] *= np.linspace(1, 0, fade)[:, None]
pcm = (mix * 32767).astype(np.int16)
with wave.open(sys.argv[1] if len(sys.argv) > 1 else 'sfx_ridematch.wav', 'wb') as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
print('ok', pcm.shape)
