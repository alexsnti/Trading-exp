"""Règle de décision. Fonctions pures : des prix de clôture en entrée, une crypto (ou None) en sortie."""
from statistics import mean, stdev

COINS = ["XBT", "ETH", "SOL", "XRP", "ADA", "XDG", "LINK", "LTC", "DOT", "AVAX",
         "SUI", "TRX", "XLM", "PEPE", "BNB", "NEAR", "AAVE", "UNI", "ATOM", "BCH"]
MOMENTUM_DAYS = 20
VOL_DAYS = 30
TREND_DAYS = 50
VOLATILE_COUNT = 10
MIN_CLOSES = TREND_DAYS


def decide(closes):
    """closes : {crypto: [clôtures quotidiennes, la plus récente en dernier]}."""
    btc = closes["XBT"]
    if len(btc) < MIN_CLOSES:
        raise ValueError("historique Bitcoin trop court")
    usable = {c: p for c, p in closes.items() if len(p) > VOL_DAYS}
    vol = {c: stdev(p[i] / p[i - 1] - 1 for i in range(-VOL_DAYS, 0)) for c, p in usable.items()}
    volatile = sorted(vol, key=vol.get, reverse=True)[:VOLATILE_COUNT]
    momentum = {c: usable[c][-1] / usable[c][-1 - MOMENTUM_DAYS] - 1 for c in volatile}
    leader = max(momentum, key=momentum.get)
    trend_ok = btc[-1] > mean(btc[-TREND_DAYS:])
    target = leader if trend_ok and momentum[leader] > 0 else None
    return {"target": target, "leader": leader, "leader_momentum": momentum[leader],
            "trend_ok": trend_ok, "btc_vs_trend": btc[-1] / mean(btc[-TREND_DAYS:]) - 1}
