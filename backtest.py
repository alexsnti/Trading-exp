"""Rejoue la règle de bot/strategy.py sur ~2 ans de prix Kraken. Usage : python backtest.py [coût en %]"""
import sys, time
from bot.kraken import Kraken
from bot.strategy import COINS, TREND_DAYS, decide

cost = float(sys.argv[1]) / 100 if len(sys.argv) > 1 else 0.0045
api, data = Kraken(), {}
for c in COINS:
    data[c] = api.closes(c)
    time.sleep(1)
n = len(data["XBT"])
held, curve = None, [1.0]
for t in range(TREND_DAYS, n):
    day = {c: p[:len(p) - (n - t) + 1] for c, p in data.items()}   # connu à la clôture du jour t
    if held:
        curve.append(curve[-1] * day[held][-1] / day[held][-2])
    elif t > TREND_DAYS:
        curve.append(curve[-1])
    target = decide({c: p for c, p in day.items() if p})["target"]
    if target != held:
        curve[-1] *= (1 - cost) ** (bool(held) + bool(target))
        held = target
m = sorted(b / a - 1 for a, b in zip(curve, curve[30:]))
pct = lambda x: f"{x * 100:+.0f} %"
print(f"{len(curve)} jours, coût {cost:.2%} par ordre : total {pct(curve[-1] - 1)}")
print(f"fenêtres de 30 jours : pire {pct(m[0])}, médiane {pct(m[len(m) // 2])}, p95 {pct(m[int(len(m) * .95)])}, max {pct(m[-1])}")
