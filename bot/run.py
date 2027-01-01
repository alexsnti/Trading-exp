"""Un passage du robot : décider, rééquilibrer, noter. Lancer avec `python -m bot.run`."""
import csv, json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
from .brokers import Live, Paper, convert, euros, free_balance
from .kraken import Kraken
from .strategy import COINS, decide

BUDGET = 43.0             # plafond en euros
FLOOR = 20.0 / BUDGET     # arrêt sous 20 €
DURATION = 30 * 86400
FUNDING = "SHIB"          # vendue une seule fois, au premier passage réel, pour obtenir les euros de départ
STATE = Path(__file__).resolve().parent.parent / "state"


def equity(broker, api):
    return broker.cash + sum(q * api.quote(c)[0] for c, q in broker.qty.items())


def rebalance(broker, api, target, urgent=False):
    """Vend ce qui n'est pas la cible, puis achète. Attend la fin des ventes avant d'acheter."""
    actions = []
    for c in [c for c in broker.qty if c != target]:
        broker.sell(c, urgent)
        actions.append(f"vente {c}" + (" (partielle)" if c in broker.qty else ""))
    if target and not [c for c in broker.qty if c != target] and broker.cash > 0.1 * equity(broker, api):
        before = broker.qty.get(target, 0)
        broker.buy(target)
        actions.append(f"achat {target}" if broker.qty.get(target, 0) > before else f"achat {target} non exécuté")
    return actions


def step(state, broker, api, signal, start_cash, now):
    value = equity(broker, api)
    btc = api.quote("XBT")[0]
    if "base" not in state:
        state.update(start=None, halted=None)
    if state["start"] is None:                 # en attente : les repères suivent jusqu'au premier achat
        state.update(base=value, btc_start=btc)
    if not state["halted"]:
        if value < FLOOR * start_cash:
            state["halted"] = "plancher atteint"
        elif state["start"] is not None and now - state["start"] >= DURATION:
            state["halted"] = "30 jours écoulés"
    target = None if state["halted"] else signal["target"]
    actions = rebalance(broker, api, target, urgent=bool(state["halted"]))
    value = equity(broker, api)
    if broker.qty and state["start"] is None:
        state["start"] = now
    return {
        "date": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M"),
        "jour": int((now - state["start"]) // 86400) + 1 if state["start"] is not None else 0,
        "perf_pct": round((value / state["base"] - 1) * 100, 2),
        "btc_pct": round((btc / state["btc_start"] - 1) * 100, 2),
        "position": "+".join(broker.qty) or "EUR",
        "cible": target or "EUR",
        "favorite": signal["leader"],
        "btc_vs_mm50_pct": round(signal["btc_vs_trend"] * 100, 2),
        "actions": ", ".join(actions) or "aucune",
        "arret": state["halted"] or "",
    }


def check_key(api, pairs):
    """Passage à blanc : Kraken contrôle un ordre sans l'exécuter."""
    api.private("Balance")
    api.private("OpenOrders")
    api.private("ClosedOrders")
    bid = api.quote("XBT")[0]
    p = pairs["XBT"]
    api.private("AddOrder", retry=False, ordertype="limit", type="buy", pair=p["name"], validate="true",
                volume=f"{p['min_qty'] * 2:.{p['lot_dec']}f}", price=f"{bid * 0.9:.{p['price_dec']}f}")


def funding_status(api, pairs):
    """Dit d'où viendront les euros de départ, sans révéler de montant."""
    bal, floor = free_balance(api), FLOOR * BUDGET
    if euros(bal) >= floor:
        return "EUR"
    shib = bal.get(pairs[FUNDING]["base"], 0) * api.quote(FUNDING)[0]
    return f"{FUNDING} à vendre" if shib >= floor else "insuffisants"


def main():
    key, secret = os.getenv("KRAKEN_API_KEY", ""), os.getenv("KRAKEN_API_SECRET", "")
    live = os.getenv("LIVE", "").lower() == "true"
    if live and os.getenv("GITHUB_EVENT_NAME") == "push":
        return print("push de code en mode réel : aucun passage")
    if live and not (key and secret):
        sys.exit("LIVE=true mais la clé Kraken manque dans les secrets")
    api, now = Kraken(key, secret), time.time()
    pairs = api.pairs(COINS + [FUNDING])
    closes = {}
    for c in COINS:
        if c in pairs:
            closes[c] = api.closes(c, now)
            time.sleep(1)
    missing = [c for c in COINS if not closes.get(c)]
    if "XBT" in missing or len(missing) > 4:
        sys.exit("données de prix incomplètes : " + ", ".join(missing))
    signal = decide({c: p for c, p in closes.items() if p})

    mode = "reel" if live else "papier"
    path = STATE / f"{mode}.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    key_status, funds, sold = "absente", "", False
    if not live and key and secret:
        try:
            check_key(api, pairs)
            key_status, funds = "ok", funding_status(api, pairs)
        except Exception as e:
            key_status = f"refusée : {e}"
    if live:
        key_status = "ok"
        if "base" not in state and funding_status(api, pairs) != "EUR":
            if not convert(api, pairs, FUNDING, BUDGET):
                sys.exit(f"vente des {FUNDING} incomplète, nouvel essai au passage suivant")
            sold = True
            time.sleep(5)
    broker = Live(api, pairs, BUDGET) if live else Paper(api, state)
    if live and "base" not in state and equity(broker, api) < FLOOR * BUDGET:
        sys.exit("solde en euros insuffisant pour démarrer")
    finished = bool(state.get("halted")) and not broker.qty
    row = {"mode": mode, **step(state, broker, api, signal, BUDGET if live else 100.0, now)}
    if sold:
        row["actions"] = f"vente {FUNDING} (départ)" + ("" if row["actions"] == "aucune" else ", " + row["actions"])
    STATE.mkdir(exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n")
    (STATE / "dernier.json").write_text(json.dumps({**row, "cle": key_status, "fonds": funds}, indent=2, ensure_ascii=False) + "\n")
    if not finished:
        log = STATE / "journal.csv"
        new = not log.exists()
        with log.open("a", newline="") as f:
            w = csv.DictWriter(f, row)
            if new:
                w.writeheader()
            w.writerow(row)
    print(json.dumps({**row, "cle": key_status}, ensure_ascii=False))


if __name__ == "__main__":
    main()
