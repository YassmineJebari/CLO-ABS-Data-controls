# Fiche de préparation à l'entretien (FR)

## 1. Le pitch en 60 secondes
« J'ai construit un outil qui charge trois fichiers Excel, applique 24 contrôles identifiés (POS/PRC/CF) pilotés par un fichier YAML,
et restitue les résultats dans Streamlit et dans un Excel automatique. Chaque exception remonte à sa ligne source, sa règle et sa
sévérité. Les tests comparent le moteur à un registre d'anomalies écrit indépendamment du code : aucune anomalie ratée, aucun faux
positif. J'ai utilisé l'IA pour accélérer, mais chaque erreur qu'elle a produite a été détectée par un test ou une vérification. »

## 2. Lien avec l'offre
| Attente de l'offre | Où le montrer |
|---|---|
| Automatiser collecte/contrôle/restitution | Pipeline complet + bouton Excel |
| Qualité et gouvernance des données | Scorecard (contrôles à 0 anomalie visibles), réconciliation, ISIN Luhn |
| Outils d'aide à la décision | Classement par impact en valeur de marché, RAG, messages clés |
| Interface IT Quant, documentation | Règles = fonctions isolées, YAML, tests, README |
| IA responsable | `AI_USAGE.md`, erreurs réelles corrigées, oracle indépendant |

## 3. Les décisions à savoir défendre
- **Date de référence = ValuationDate, pas `today()`** : résultats reproductibles, registre d'attendus stable.
- **Seuil strict (`>`)** : exactement 5,00 % n'est pas une alerte ; paramétrable (`strict_inequality`). Arrondi à 8 décimales pour éviter les artefacts flottants.
- **Seuil 15 % pour CLO Equity** : tranche subordonnée, plus volatile, prix plus bas et plus sensible aux flux de la structure.
- **Escalade Critical à 2× le seuil** : un gérant veut distinguer 6 % de 12 %.
- **Doublons : on signale toutes les occurrences, on n'en garde qu'une dans les agrégats** : traçabilité sans double comptage.
- **Pas de somme de nominaux entre devises** (pas de taux de change) : piège classique.
- **Un seul exception par cause racine** (précédence du statut de prix) : pas de double comptage d'un même défaut.
- **Rating vide sur CLO Equity = Information** : les tranches equity sont généralement non notées.
- **Prix en % du pair** : valeur de marché = nominal × prix / 100.
- **Variation par ISIN** : le fichier des prix précédents n'a pas de portefeuille.
- **Exception avec `SourceRow`** : numéro de ligne Excel d'origine, pour l'auditabilité.

## 4. Trois regards
- **Gérant** : « Qu'est-ce qui demande mon attention ? » → statut RAG, top 5 impacts, cashflows 30j par devise.
- **IT Quant** : fonctions pures, config externe, tests, pas de logique dans `app.py`, une règle qui plante est visible (`ERROR`).
- **Data Quality** : ID de règle, sévérité justifiée, scorecard complet, réconciliation, hash des fichiers et de la config.

## 5. Modifications en direct : s'entraîner
1. **Changer un seuil** : `config/rules.yaml` → `thresholds_pct: CLO Debt: 3.0`, relancer (ou sidebar).
2. **Seuil inclusif** : `strict_inequality: false` (le cas D19 à 5,00 % devient une alerte).
3. **Changer une sévérité** : `POS-006: {severity: Critical}`.
4. **Désactiver une règle** : `enabled: false` → statut « Disabled » dans le scorecard.
5. **Ajouter une règle** (ex. « nominal > 50 M »), dans `rules.py` :
```python
@rule("POS-014", "Very large nominal", "positions.xlsx", "positions", "Concentration signal.")
def pos_large_nominal(ctx):
    p = ctx.positions
    r = p[p["Nominal"] > 50_000_000]
    return _build(ctx, "POS-014", r, [f"{v:,.0f}" for v in r["Nominal"]], "Nominal above 50M.", threshold="<= 50M")
```
puis ajouter `POS-014: {enabled: true, severity: Information}` dans le YAML. Attention : le test oracle échouera si la règle produit
des exceptions non enregistrées : c'est voulu, il faut alors mettre à jour le registre.
6. **Expliquer le code** : lire dans l'ordre `ingestion.py` → `analytics.build_price_table` → une règle → `engine.run_pipeline`.

## 6. Questions probables
- *Comment sais-tu que tes contrôles ne ratent rien ?* Registre indépendant + test par cas + test « jeu propre = 0 exception » + mutation `>`/`>=` qui fait échouer le test.
- *Qu'est-ce que l'IA a mal fait ?* Voir `AI_USAGE.md` (formules Excel parasites, rating modifié, mauvaise ligne source, bug de filtre). Ne cite que ce que tu comprends.
- *Que fais-tu d'un ISIN manquant ?* Critical, exclu du contrôle de prix, compté dans la réconciliation.
- *Pourquoi pas de ML ?* Pas demandé, règles explicables et auditables ; piste future.
- *Limites ?* Pas de FX, pas de calendrier de jours ouvrés, pas d'historique des runs, un seul prix précédent par ISIN.
- *Et en production ?* Source SQL, historisation, CI, droits d'accès, alertes.

## 7. Mini-glossaire CLO / ABS
- **CLO** : véhicule détenant des prêts d'entreprises à effet de levier, financé par des tranches (AAA → BB) et une tranche **equity** (subordonnée, non notée en général, première à absorber les pertes).
- **ABS** : titres adossés à des créances (auto, cartes, crédit conso, RMBS...), souvent amortissables (flux de **principal** mensuels).
- **Coupon** : intérêts, souvent flottants (Euribor + marge) pour les CLO. **Fee** : frais, flux sortant.
- **Prix** : exprimé en % du pair (100 = pair). **Nominal** : montant détenu.
- **Rating** : AAA (meilleur) → D ; NR = non noté.

## 8. Checklist de livraison (avant mer. 02/12 18h)
- [ ] Dépôt GitHub public, dossier complet, **URL Streamlit** testée en navigation privée
- [ ] Remplacer l'URL dans README, relire `AI_USAGE.md` et l'adapter à ta réalité
- [ ] `pytest` vert en local, rapport Excel ouvert dans Excel (pas seulement LibreOffice)
- [ ] Mail : 3 fichiers d'entrée, code (zip), rapport Excel, README, note IA, registre d'anomalies, URL
- [ ] Répéter la démo 2 fois + 2 modifications en direct
