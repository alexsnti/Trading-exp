import tempfile, unittest
from unittest import mock
from bot import brokers, run
from bot.brokers import Live, Paper, USERREF
from bot.kraken import Kraken, KrakenError, sign
from bot.strategy import decide

PAIRS = {c: {"name": n, "base": b, "price_dec": 2, "lot_dec": 8, "min_qty": .01, "min_cost": .45}
         for c, n, b in (("XBT", "XXBTZEUR", "XXBT"), ("NEAR", "NEAREUR", "NEAR"), ("UNI", "UNIEUR", "UNI"), ("SHIB", "SHIBEUR", "SHIB"))}


class FakeKraken:
    """Simule un compte ; `fills` donne la part exécutée de chaque ordre successif."""
    def __init__(self, fills=(), cash=43.0, bal=None):
        self.fills, self.orders, self.sent = list(fills), {}, []
        self.bal = {"ZEUR": cash, **(bal or {})}
        self.prices = {"XBT": (100., 100.1), "NEAR": (2., 2.01), "UNI": (4., 4.01), "SHIB": (.5, .501)}

    def quote(self, c):
        return self.prices[c]

    def private(self, m, retry=True, **p):
        if m == "Balance":
            return {k: str(v) for k, v in self.bal.items()}
        if m == "OpenOrders":
            return {"open": {t: o for t, o in self.orders.items() if o["status"] == "open"}}
        if m == "ClosedOrders":
            d = {t: o for t, o in self.orders.items() if o["status"] != "open"}
            return {"closed": dict(list(d.items())[p["ofs"]:p["ofs"] + 50]), "count": len(d)}
        if m == "QueryOrders":
            return {p["txid"]: self.orders[p["txid"]]}
        if m == "CancelOrder":
            self.orders[p["txid"]]["status"] = "canceled"
            return {}
        if m == "AddOrder":
            self.sent.append(p)
            part = self.fills.pop(0) if self.fills else 1
            if isinstance(part, Exception):
                raise part
            v = float(p["volume"]) * part
            cost = v * float(p["price"])
            s = 1 if p["type"] == "buy" else -1
            base = next(x["base"] for x in PAIRS.values() if x["name"] == p["pair"])
            self.bal["ZEUR"] -= s * cost + cost * .004
            assert self.bal["ZEUR"] >= 0
            self.bal[base] = self.bal.get(base, 0) + s * v
            t = f"T{len(self.orders)}"
            self.orders[t] = {"status": "closed" if part == 1 else "open", "vol_exec": str(v), "cost": str(cost),
                              "fee": str(cost * .004), "userref": p["userref"],
                              "descr": {"pair": p["pair"], "type": p["type"]}}
            return {"txid": [t]}
        raise AssertionError(m)


def live(api, budget=43.0):
    return Live(api, PAIRS, budget, sleep=lambda s: None)


def closes(up="NEAR", btc_up=True):
    def serie(drift, wob, start=100.):
        out = [start]
        for i in range(60):
            out.append(out[-1] * (1 + drift + (wob if i % 2 else -wob)))
        return out
    d = {f"C{i}": serie(-.001, .001) for i in range(12)}      # calmes
    d["XBT"] = serie(.002 if btc_up else -.002, .0005)
    d["NEAR"] = serie(.01, .05)
    d["UNI"] = serie(.005, .05)
    return d


class Strategy(unittest.TestCase):
    def test_picks_strongest_volatile(self):
        self.assertEqual(decide(closes())["target"], "NEAR")

    def test_cash_when_btc_below_trend(self):
        s = decide(closes(btc_up=False))
        self.assertIsNone(s["target"])
        self.assertEqual(s["leader"], "NEAR")

    def test_calm_winner_is_ignored(self):
        d = {f"V{i}": [100 * (1 - .002 * n) * (1.05 if n % 2 else 1) for n in range(61)] for i in range(10)}
        d["XBT"] = [100 * 1.02 ** n for n in range(61)]
        self.assertIsNone(decide(d)["target"])


class Api(unittest.TestCase):
    def test_signature_matches_kraken_doc(self):
        data = {"nonce": "1616492376594", "ordertype": "limit", "pair": "XBTUSD", "price": 37500, "type": "buy", "volume": 1.25}
        self.assertEqual(
            sign("/0/private/AddOrder", data, "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="),
            "4/dpxb3iT4tp/ZCVEwSnEsLxx0bqyhLpdfOpc6fn7OR8+UClSV5n9E6aSS8MPtnRfp32bAb0nmbRn6H8ndwLUQ==")

    def test_unfinished_day_is_dropped_and_stale_is_empty(self):
        k, now = Kraken(), 100 * 86400 + 500
        rows = lambda last: {"X": [[d * 86400, 0, 0, 0, str(d)] for d in range(90, last + 1)], "last": 1}
        with mock.patch.object(k, "public", return_value=rows(100)):
            self.assertEqual(k.closes("XBT", now)[-1], 99.0)
        with mock.patch.object(k, "public", return_value=rows(97)):
            self.assertEqual(k.closes("XBT", now), [])

    def test_order_is_never_resent(self):
        k = Kraken("a", "YQ==")
        with mock.patch.object(k, "_send", side_effect=TimeoutError) as s, self.assertRaises(TimeoutError):
            k.private("AddOrder", retry=False)
        self.assertEqual(s.call_count, 1)


class LiveBroker(unittest.TestCase):
    def test_buy_stays_in_budget_even_with_more_cash(self):
        api = FakeKraken(cash=500.)
        b = live(api)
        b.buy("NEAR")
        self.assertLess(500 - api.bal["ZEUR"], 43)
        self.assertGreater(500 - api.bal["ZEUR"], 42.5)
        o = api.sent[0]
        self.assertEqual((o["ordertype"], o["oflags"], o["timeinforce"]), ("limit", "post,fciq", "GTD"))

    def test_restart_rebuilds_position_and_does_not_buy_twice(self):
        api = FakeKraken()
        run.rebalance(live(api), api, "NEAR")
        n = len(api.sent)
        again = live(api)
        self.assertIn("NEAR", again.qty)
        self.assertEqual(run.rebalance(again, api, "NEAR"), [])
        self.assertEqual(len(api.sent), n)

    def test_partial_fills_are_completed(self):
        api = FakeKraken(fills=[.3, 0, 1])
        b = live(api)
        b.buy("NEAR")
        self.assertEqual(len(api.sent), 3)
        self.assertAlmostEqual(b.qty["NEAR"], api.bal["NEAR"])
        self.assertAlmostEqual(live(api).qty["NEAR"], b.qty["NEAR"])

    def test_no_buy_while_sale_incomplete(self):
        api = FakeKraken()
        b = live(api)
        b.buy("NEAR")
        api.fills = [0] * 6
        acts = run.rebalance(b, api, "UNI")
        self.assertEqual(acts, ["vente NEAR (partielle)"])
        self.assertNotIn("UNI", b.qty)

    def test_user_holdings_are_untouched(self):
        api = FakeKraken(bal={"UNI": 10})
        b = live(api)
        self.assertEqual(b.qty, {})
        b.buy("UNI")
        b.sell("UNI")
        self.assertAlmostEqual(api.bal["UNI"], 10)

    def test_open_order_cancelled_at_start(self):
        api = FakeKraken(fills=[.5])
        api.private("AddOrder", type="buy", pair="NEAREUR", volume="5", price="2", userref=USERREF)
        b = live(api)
        self.assertEqual(api.orders["T0"]["status"], "canceled")
        self.assertAlmostEqual(b.qty["NEAR"], 2.5)

    def test_post_only_rejection_retries(self):
        api = FakeKraken(fills=[KrakenError("EOrder:Post only order"), 1])
        b = live(api)
        b.buy("NEAR")
        self.assertIn("NEAR", b.qty)

    def test_urgent_sale_crosses_last(self):
        api = FakeKraken()
        b = live(api)
        b.buy("NEAR")
        api.fills = [0] * 5 + [1]
        b.sell("NEAR", urgent=True)
        self.assertEqual(b.qty, {})
        self.assertEqual(api.sent[-1]["oflags"], "fciq")
        self.assertLess(float(api.sent[-1]["price"]), 2.)


class Funding(unittest.TestCase):
    def sell(self, api):
        return brokers.convert(api, PAIRS, "SHIB", 43., sleep=lambda s: None)

    def test_shib_sold_once_and_kept_out_of_performance(self):
        api = FakeKraken(cash=0., bal={"SHIB": 86., "UNI": 3.})
        self.assertEqual(run.funding_status(api, PAIRS), "SHIB à vendre")
        self.assertTrue(self.sell(api))
        self.assertEqual((api.bal["SHIB"], api.bal["UNI"]), (0., 3.))
        self.assertEqual(run.funding_status(api, PAIRS), "EUR")
        b = live(api)
        self.assertEqual(b.qty, {})
        self.assertAlmostEqual(b.cash, min(43., api.bal["ZEUR"]))

    def test_large_holding_is_sold_only_up_to_budget(self):
        api = FakeKraken(cash=0., bal={"SHIB": 1000.})
        self.assertTrue(self.sell(api))
        self.assertAlmostEqual(api.bal["SHIB"], 914.)

    def test_incomplete_sale_is_reported_and_resumes(self):
        api = FakeKraken(cash=0., bal={"SHIB": 86.}, fills=[.5] + [0] * 5)
        self.assertFalse(self.sell(api))
        self.assertTrue(self.sell(api))
        self.assertAlmostEqual(api.bal["SHIB"], 0)

    def test_locked_shib_does_not_count(self):
        api = FakeKraken(cash=0., bal={"SHIB.S": 86.})
        self.assertEqual(run.funding_status(api, PAIRS), "insuffisants")


class Stops(unittest.TestCase):
    SIG = {"target": "NEAR", "leader": "NEAR", "btc_vs_trend": .01}

    def test_floor_sells_and_halts_for_good(self):
        api, st = FakeKraken(), {}
        b = Paper(api, st)
        run.step(st, b, api, self.SIG, 100., 0)
        api.prices["NEAR"] = (.8, .81)
        r = run.step(st, b, api, self.SIG, 100., 86400)
        self.assertEqual((r["arret"], r["position"]), ("plancher atteint", "EUR"))
        api.prices["NEAR"] = (9., 9.)
        self.assertEqual(run.step(st, b, api, self.SIG, 100., 2 * 86400)["position"], "EUR")

    def test_clock_starts_at_first_buy(self):
        api, st = FakeKraken(), {}
        b, wait = Paper(api, st), {**self.SIG, "target": None}
        self.assertEqual(run.step(st, b, api, wait, 100., 0)["jour"], 0)
        api.prices["XBT"] = (200., 200.1)
        r = run.step(st, b, api, self.SIG, 100., 40 * 86400)
        self.assertEqual((r["jour"], r["position"], r["arret"], r["btc_pct"]), (1, "NEAR", "", 0))
        self.assertEqual(run.step(st, b, api, wait, 100., 50 * 86400)["jour"], 11)
        self.assertEqual(run.step(st, b, api, self.SIG, 100., 70 * 86400)["arret"], "30 jours écoulés")

    def test_stops_after_30_days(self):
        api, st = FakeKraken(), {}
        b = Paper(api, st)
        self.assertEqual(run.step(st, b, api, self.SIG, 100., 0)["position"], "NEAR")
        r = run.step(st, b, api, self.SIG, 100., 30 * 86400)
        self.assertEqual((r["arret"], r["position"]), ("30 jours écoulés", "EUR"))

    def test_key_check_never_sends_a_real_order(self):
        api = mock.Mock()
        api.quote.return_value = (100., 100.1)
        run.check_key(api, PAIRS)
        orders = [c for c in api.private.call_args_list if c.args[0] == "AddOrder"]
        self.assertEqual([c.kwargs["validate"] for c in orders], ["true"])

    def test_live_without_key_refuses(self):
        with mock.patch.dict("os.environ", {"LIVE": "true"}, clear=True), self.assertRaises(SystemExit):
            run.main()


if __name__ == "__main__":
    unittest.main()
