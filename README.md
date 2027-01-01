# Robot crypto, 30 jours

Une expérience : jusqu'où peut monter un petit solde Kraken en un mois, avec une règle simple et sans levier ? La somme engagée est une somme qu'on accepte de perdre.

## La règle

Chaque jour, après la clôture de minuit UTC :

1. Si le Bitcoin est sous sa moyenne des 50 derniers jours, tout reste en euros.
2. Sinon, parmi 20 cryptos très échangées, le robot garde les 10 plus volatiles sur 30 jours.
3. Il détient celle qui a le plus monté sur 20 jours, si elle a monté.

Deux autres passages dans la journée terminent les ordres restés en plan. Le robot s'arrête sous 20 € ou 30 jours après son premier achat (l'attente en euros ne compte pas) : il vend, puis ne rachète plus. Il vérifie ce plancher à chaque passage, pas en continu ; une chute brutale peut donc le traverser.

Il n'utilise que des ordres limites. Seule exception au tarif de 0,40 % : lors de l'arrêt définitif, si la vente n'aboutit pas, le dernier essai accepte un prix un peu plus bas et paie 0,80 %.

## Ce que dit l'historique

`python backtest.py` rejoue la règle sur environ deux ans. Au 1er janvier 2027, avec 0,45 % de coût par ordre : +73 % au total, et sur 30 jours glissants un pire cas à -36 %, une médiane à 0 % et un maximum à +123 %. Ces chiffres flattent la règle, choisie après coup parmi des cryptos encore cotées aujourd'hui.

## Passer en réel

Dans GitHub, *Settings > Secrets and variables > Actions* :

1. Onglet *Secrets* : ajouter `KRAKEN_API_KEY` et `KRAKEN_API_SECRET`. La clé Kraken doit pouvoir lire les fonds, consulter les ordres ouverts et clôturés, créer et annuler des ordres. Aucun droit de retrait.
2. Attendre un passage. `state/dernier.json` doit afficher `"cle": "ok"` (Kraken a validé un ordre sans l'exécuter) et `"fonds"` à `EUR` ou `SHIB à vendre`.
3. Onglet *Variables* : ajouter `LIVE` avec la valeur `true`. Le robot devient actif au passage suivant ; les 30 jours démarrent à son premier achat. Si le compte contient moins de 20 € mais des SHIB, ce premier passage les vend d'abord, à hauteur du budget et une seule fois.

Pour couper : supprimer `LIVE` et vendre à la main dans Kraken si une position est ouverte. Supprimer la clé côté Kraken arrête tout aussi.

## Où regarder

- `state/journal.csv` : une ligne par passage, en pourcentages seulement (le repo peut être public)
- `state/dernier.json` : le dernier passage
- mode `papier` : portefeuille fictif, qui suppose chaque ordre exécuté ; le réel fera un peu moins bien

Tests : `python -m unittest`
