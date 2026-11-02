"""Efeitos sonoros do motion RideMatch, versão discreta.
Só texturas suaves: ar (whooshes filtrados), graves curtos e cliques abafados,
com uma reverberação leve por cima. Sem sinos, moedas nem "ka-ching".
Sincronizado com motion.html (36,4 s; a narração entra aos 2,4 s)."""
import numpy as np, wave, sys

SR = 48000
DUR = 36.4
rng = np.random.default_rng(11)
L = np.zeros(int(SR * DUR)); R = np.zeros_like(L)

def t_(d): return np.arange(int(SR * d)) / SR

def lp(x, c):
    c = np.broadcast_to(np.asarray(c, float), x.shape); a = np.exp(-2 * np.pi * c / SR)
    y = np.empty_like(x); s = 0.0
    for i in range(len(x)): s = a[i] * s + (1 - a[i]) * x[i]; y[i] = s
    return y

def norm(x): return x / (np.abs(x).max() + 1e-9)

def place(sig, at, db=0.0, pan=0.0):
    i = int(at * SR); n = min(len(sig), len(L) - i)
    if n <= 0: return
    g = 10 ** (db / 20); l = np.cos((pan + 1) * np.pi / 4) * 1.414; r = np.sin((pan + 1) * np.pi / 4) * 1.414
    L[i:i+n] += sig[:n] * g * l; R[i:i+n] += sig[:n] * g * r

def air(d=0.7, c0=250, c1=1800, shape=1.0):
    """Sopro de ar macio: ruído filtrado com envelope suave (sem agudos ásperos)."""
    t = t_(d); k = t / d; x = rng.standard_normal(len(t))
    cut = c0 + (c1 - c0) * np.sin(np.pi * k) ** shape
    y = lp(lp(x, cut), cut)            # 2 polos: mais redondo
    y -= lp(y, 90)                     # tira o ronco
    env = np.sin(np.pi * k) ** 2.2
    return norm(y * env)

def swell(d=1.0, c0=150, c1=1400):
    """Crescendo de ar que acaba num ponto (entrada de impacto)."""
    t = t_(d); k = t / d; x = rng.standard_normal(len(t))
    y = lp(lp(x, c0 + (c1 - c0) * k ** 2), c0 + (c1 - c0) * k ** 2)
    env = k ** 2.5 * (1 - np.clip((k - .96) / .04, 0, 1))
    return norm(y * env)

def sub(f=48, d=1.2, punch=60):
    """Grave limpo, sentido mais do que ouvido."""
    t = t_(d); f_ = f + punch * np.exp(-t * 25)
    y = np.sin(2 * np.pi * np.cumsum(f_) / SR) * np.exp(-t * 3.2)
    return y * np.clip(t / .006, 0, 1)

def click(c=1400, d=0.05):
    """Clique abafado, tipo interface (toque de dedo)."""
    t = t_(d); x = rng.standard_normal(len(t)) * np.exp(-t * 220)
    body = np.sin(2 * np.pi * 210 * t) * np.exp(-t * 70) * .6
    return norm(lp(x, c) + body)

def tone(freqs=(659.25, 987.77), d=1.1):
    """Nota suave de confirmação: senos puros, ataque lento, sem brilho metálico."""
    t = t_(d); y = np.zeros_like(t)
    for j, f in enumerate(freqs):
        s = np.clip((t - j * .08) / .03, 0, 1)
        y += np.sin(2 * np.pi * f * t) * s * np.exp(-np.clip(t - j * .08, 0, None) * 4.5)
    return norm(lp(y, 2500))

# ---------------- pistas ----------------
# 1 · logótipo (0–2,6 s)
place(swell(.55, 120, 1200), 0.0, -14)
place(sub(46, 1.6, 70), 0.12, -4)                 # ícone entra
place(air(.5, 400, 2200), 0.6, -20, .2)            # ponto a cair
place(click(900, .06), 1.18, -12)                  # ponto assenta (toque abafado)
place(air(.6, 300, 1600), 1.0, -21, -.2)           # wordmark
place(air(.7, 200, 1500), 2.05, -15)               # transição circular
# 2 · cidades (2,1–9,9 s)
for i, at in enumerate([4.0, 4.95, 5.85, 6.85]):
    place(click(1100, .05), at + .02, -17, (-.3, .3, -.3, .3)[i])
place(air(.5, 300, 1700), 8.0, -20)
place(air(.6, 200, 1500), 9.45, -16)               # sobe para a cena 3
# 3 · pesquisa (9,5–16,5 s)
place(air(.9, 150, 900), 9.9, -18)                 # telemóvel entra
place(sub(60, .5, 30), 10.75, -14)                 # telemóvel pousa
for i, at in enumerate([13.9, 14.3, 14.7, 15.1]):
    place(click(1300, .045), at + .05, -19, (-.5, .5, -.5, .5)[i])
place(air(.6, 200, 1500), 16.05, -16)
# 4 · reserva (16,1–21,5 s)
place(air(.8, 150, 1000), 16.9, -19, .3)           # janela entra
place(swell(.9, 120, 900), 18.25, -20)             # aproximação
place(sub(55, .6, 40), 19.05, -13)                 # cartão do total
place(click(1000, .05), 20.4, -16)                 # contador pára
place(air(.6, 200, 1500), 21.05, -16)
# 5 · pagamento (21,1–26,6 s)
for i, at in enumerate([21.85, 22.55, 23.3]):
    place(sub(70, .35, 30), at + .3, -15, (-.3, 0, .3)[i]); place(click(800, .05), at + .3, -20)
place(air(.8, 150, 1100), 23.9, -19)
place(tone(), 25.45, -15)                           # reserva confirmada
place(air(.6, 200, 1200), 26.15, -17)
# 6 · donos (26,2–30,2 s)
place(sub(42, 1.4, 40), 26.25, -9)
place(air(.6, 300, 1600), 28.9, -21)
place(swell(1.0, 120, 1300), 28.65, -15)           # prepara o fecho
# 7 · fecho (29,6–36,4 s)
place(sub(44, 2.0, 80), 29.62, -5)
place(air(.7, 300, 1800), 30.45, -20, .3)
place(click(900, .05), 33.95, -15)
place(tone((783.99, 1174.66), 1.6), 34.0, -18)

# ---------------- reverberação leve ----------------
ir_t = t_(1.4); ir = rng.standard_normal(len(ir_t)) * np.exp(-ir_t * 5.0)
ir = lp(ir, 3500); ir /= np.sqrt((ir ** 2).sum())
def conv(x):
    n = len(x) + len(ir); N = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, N) * np.fft.rfft(ir, N), N)[:len(x)]
L = L + conv(L) * .22; R = R + conv(R[::-1])[::-1] * 0 + conv(R) * .22

mix = np.stack([L, R], 1)
mix = np.tanh(mix * 1.2) / 1.2
mix *= 0.7 / np.abs(mix).max()
fade = int(SR * .8); mix[-fade:] *= np.linspace(1, 0, fade)[:, None]
pcm = (mix * 32767).astype(np.int16)
with wave.open(sys.argv[1] if len(sys.argv) > 1 else 'sfx_ridematch.wav', 'wb') as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
print('ok', pcm.shape)
