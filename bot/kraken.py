"""Client Kraken minimal, sans dépendance."""
import base64, hashlib, hmac, json, time, urllib.error, urllib.parse, urllib.request

URL = "https://api.kraken.com"
DAY = 86400


class KrakenError(Exception):
    pass


def sign(path, data, secret):
    body = urllib.parse.urlencode(data)
    digest = hashlib.sha256((str(data["nonce"]) + body).encode()).digest()
    mac = hmac.new(base64.b64decode(secret), path.encode() + digest, hashlib.sha512)
    return base64.b64encode(mac.digest()).decode()


class Kraken:
    def __init__(self, key="", secret=""):
        self.key, self.secret = key.strip(), secret.strip()

    def _send(self, request):
        with urllib.request.urlopen(request, timeout=30) as r:
            j = json.load(r)
        if j.get("error"):
            raise KrakenError("; ".join(j["error"]))
        return j["result"]

    def _retry(self, build, tries=4):
        for i in range(tries):
            try:
                return self._send(build())
            except (KrakenError, OSError, ValueError) as e:
                passing = not isinstance(e, KrakenError) or any(
                    s in str(e) for s in ("Rate limit", "EService", "Internal error", "Throttled"))
                if not passing or i == tries - 1:
                    raise
                time.sleep(3 * 2 ** i)

    def public(self, method, **params):
        url = f"{URL}/0/public/{method}?{urllib.parse.urlencode(params)}"
        return self._retry(lambda: urllib.request.Request(url, headers={"User-Agent": "spot-bot"}))

    def private(self, method, retry=True, **params):
        """retry=False pour AddOrder : relancer un envoi ambigu pourrait doubler l'ordre."""
        path = f"/0/private/{method}"

        def build():
            data = {"nonce": time.time_ns() // 1000, **params}
            return urllib.request.Request(URL + path, urllib.parse.urlencode(data).encode(), {
                "API-Key": self.key, "API-Sign": sign(path, data, self.secret), "User-Agent": "spot-bot"})
        return self._retry(build, 4 if retry else 1)

    def pairs(self, coins):
        found = {}
        wanted = {c + "EUR": c for c in coins}
        for name, p in self.public("AssetPairs").items():
            c = wanted.get(p["altname"])
            if c and p.get("status") == "online":
                found[c] = {"name": name, "base": p["base"], "price_dec": p["pair_decimals"],
                            "lot_dec": p["lot_decimals"], "min_qty": float(p["ordermin"]),
                            "min_cost": float(p.get("costmin") or 0.5)}
        return found

    def closes(self, coin, now=None):
        """Clôtures quotidiennes terminées. Vide si la dernière n'est pas celle d'hier."""
        today = int((now or time.time()) // DAY) * DAY
        res = self.public("OHLC", pair=coin + "EUR", interval=1440)
        rows = next(v for k, v in res.items() if k != "last")
        done = [r for r in rows if r[0] < today]
        return [float(r[4]) for r in done] if done and done[-1][0] == today - DAY else []

    def quote(self, coin):
        t = next(iter(self.public("Ticker", pair=coin + "EUR").values()))
        return float(t["b"][0]), float(t["a"][0])
