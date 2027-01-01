"""Deux portefeuilles avec la même interface : papier (simulé) et réel (Kraken)."""
import math, time
from .kraken import KrakenError

MAKER_FEE = 0.004
USERREF = 430127          # marque les ordres du robot ; il ne touche à aucun autre
CONVERT_REF = 430128      # marque la vente initiale, tenue hors du calcul de performance
ATTEMPTS = 6
WAIT = 240                # secondes laissées à chaque ordre limite
POLL = 20
MAX_SPREAD = 0.01


def floor_to(x, decimals):
    f = 10 ** decimals
    return math.floor(x * f + 1e-9) / f


def fmt(x, decimals):
    return f"{x:.{decimals}f}"


def free_balance(api):
    """Soldes négociables. « .F » (Auto Earn) se négocie ; les fonds bloqués (.S, .B, .M...) non."""
    bal = {}
    for k, v in api.private("Balance").items():
        name, _, suffix = k.partition(".")
        if suffix in ("", "F"):
            bal[name] = bal.get(name, 0) + float(v)
    return bal


def euros(bal):
    return bal.get("ZEUR", 0) + bal.get("EUR", 0)


def convert(api, pairs, coin, limit, sleep=time.sleep):
    """Vend `coin` contre des euros, sans dépasser `limit` euros (10 % de tolérance pour tout vendre).
    Rend True s'il ne reste rien à vendre."""
    b = Live(api, {coin: pairs[coin]}, 0, sleep, CONVERT_REF)
    have, bid = free_balance(api).get(pairs[coin]["base"], 0), api.quote(coin)[0]
    b.qty = {coin: have if have * bid <= limit * 1.1 else limit / bid}
    b.sell(coin, urgent=True)
    return coin not in b.qty


class Paper:
    """Suppose chaque ordre limite exécuté au meilleur prix affiché, frais de 0,40 % compris."""
    def __init__(self, api, state):
        self.api, self.state = api, state
        self.cash = state.setdefault("cash", 100.0)
        self.qty = state.setdefault("qty", {})

    def sell(self, coin, urgent=False):
        self.cash += self.qty.pop(coin) * self.api.quote(coin)[1] * (1 - MAKER_FEE)
        self.state["cash"] = self.cash

    def buy(self, coin):
        self.qty[coin] = self.qty.get(coin, 0) + self.cash / (1 + MAKER_FEE) / self.api.quote(coin)[0]
        self.cash = self.state["cash"] = 0.0


class Live:
    """Le portefeuille se recalcule à chaque passage depuis l'historique Kraken du robot :
    un fichier d'état perdu ne peut donc pas provoquer de double achat."""
    def __init__(self, api, pairs, budget, sleep=time.sleep, ref=USERREF):
        self.api, self.pairs, self.sleep, self.ref = api, pairs, sleep, ref
        self.cancel_open()
        self.cash, self.qty = self.replay(budget)
        self.cap_to_balance()

    def cancel_open(self):
        found = self.api.private("OpenOrders", userref=self.ref)["open"]
        mine = [t for t, o in found.items() if o.get("userref") == self.ref]
        for txid in mine:
            self.finish(txid)

    def history(self):
        orders, ofs = {}, 0
        while True:
            r = self.api.private("ClosedOrders", userref=self.ref, ofs=ofs)
            page = r["closed"]
            orders.update(page)
            ofs += len(page)
            if not page or ofs >= int(r.get("count", 0)):
                break
        if len(orders) < int(r.get("count", 0)):
            raise KrakenError("historique d'ordres incomplet")
        return [o for o in orders.values() if o.get("userref") == self.ref]

    def coin_of(self, pair):
        for c, p in self.pairs.items():
            if pair.replace("/", "") in (c + "EUR", p["name"]):
                return c
        raise KrakenError("paire inconnue dans l'historique")

    def replay(self, budget):
        cash, qty = budget, {}
        for o in self.history():
            v, cost, fee = float(o["vol_exec"]), float(o["cost"]), float(o["fee"])
            if not v:
                continue
            c = self.coin_of(o["descr"]["pair"])
            buy = o["descr"]["type"] == "buy"
            cash += -cost - fee if buy else cost - fee
            qty[c] = qty.get(c, 0) + (v if buy else -v)
        return cash, qty

    def cap_to_balance(self):
        bal = free_balance(self.api)
        self.cash = max(0.0, min(self.cash, euros(bal)))
        for c in list(self.qty):
            names = {self.pairs[c]["base"], c}
            self.qty[c] = min(self.qty[c], sum(bal.get(n, 0) for n in names))
            bid = self.api.quote(c)[0]
            p = self.pairs[c]
            if self.qty[c] < p["min_qty"] or self.qty[c] * bid < p["min_cost"]:
                del self.qty[c]                       # reliquat invendable

    def finish(self, txid):
        """Annule si besoin, puis rend l'ordre dans son état définitif."""
        for _ in range(10):
            o = self.api.private("QueryOrders", txid=txid).get(txid, {})
            if o.get("status") in ("closed", "canceled", "expired"):
                return o
            try:
                self.api.private("CancelOrder", txid=txid)
            except KrakenError as e:
                if "Unknown order" not in str(e):
                    raise
            self.sleep(2)
        raise KrakenError("état final d'un ordre introuvable")

    def place(self, side, coin, qty, price, post=True):
        p = self.pairs[coin]
        try:
            r = self.api.private(
                "AddOrder", retry=False, ordertype="limit", type=side, pair=p["name"],
                volume=fmt(qty, p["lot_dec"]), price=fmt(price, p["price_dec"]), userref=self.ref,
                oflags="post,fciq" if post else "fciq", timeinforce="GTD", expiretm=f"+{WAIT + 60}")
        except KrakenError as e:
            if "Post only" in str(e):
                return None
            raise
        txid = r["txid"][0]
        for _ in range(WAIT // POLL):
            self.sleep(POLL)
            o = self.api.private("QueryOrders", txid=txid).get(txid, {})
            if o.get("status") in ("closed", "canceled", "expired"):
                return o
        return self.finish(txid)

    def work(self, side, coin, urgent=False):
        p = self.pairs[coin]
        for i in range(ATTEMPTS):
            bid, ask = self.api.quote(coin)
            if ask / bid - 1 > MAX_SPREAD and not urgent:
                print("écart achat/vente trop large, passage suivant")
                return
            cross = urgent and i == ATTEMPTS - 1      # arrêt définitif : sortir, quitte à payer 0,80 %
            price = bid if side == "buy" else ask
            if cross:
                price = floor_to(bid * 0.99, p["price_dec"])
            have = self.cash / (1 + MAKER_FEE + 0.0005) / price if side == "buy" else self.qty.get(coin, 0)
            qty = floor_to(have, p["lot_dec"])
            if qty < p["min_qty"] or qty * price < p["min_cost"]:
                break
            o = self.place(side, coin, qty, price, post=not cross)
            if o is None:
                self.sleep(2)
                continue
            v, cost, fee = float(o["vol_exec"]), float(o["cost"]), float(o["fee"])
            sign = 1 if side == "buy" else -1
            self.cash -= sign * cost + fee
            self.qty[coin] = self.qty.get(coin, 0) + sign * v
        left = self.qty.get(coin, 0)
        if left < p["min_qty"]:
            self.qty.pop(coin, None)

    def sell(self, coin, urgent=False):
        self.work("sell", coin, urgent)

    def buy(self, coin):
        self.work("buy", coin)
