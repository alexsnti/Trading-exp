# Choix de conception (1er janvier 2027)

**But.** Mesurer la croissance maximale d'un petit solde sur 30 jours avec des passages automatiques. Une perte totale est acceptable ; un ordre en double ou un accès aux autres avoirs du compte ne l'est pas.

**Approches écartées.**
- *Claude passe les ordres* : la clé privée signe chaque requête, il aurait fallu la stocker en clair dans l'environnement cloud. GitHub Actions la garde chiffrée et exécute la même règle à chaque fois. Claude lit le journal et rend compte.
- *Abonnement Kraken+* : il exclut l'API.
- *Trader chaque jour sans filtre* : les frais et les marchés baissiers effacent presque tout le solde dans l'historique.

**Garde-fous.**
- La position se recalcule depuis les ordres Kraken marqués par le robot, pas depuis un fichier. Un journal perdu ne provoque pas de double achat, et les autres avoirs du compte restent hors de portée.
- Le robot ne renvoie jamais un ordre dont la réponse s'est perdue. Chaque ordre expire seul au bout de 5 minutes.
- Le passage s'arrête si les prix du jour manquent.
