# User flow : After (après la consultation)

**Persona :** Camille, patiente couverte par la mutuelle Alan.
**Phase :** After, troisième des trois phases (Before, During, After).
**Statut :** à valider.

## Objectif

À la fin du rendez-vous, Mo prépare un résumé de ce qui s'est dit et envoie deux follow-ups : un au médecin, un à Camille. Camille ne relit rien. Elle confirme seulement que le rendez-vous est terminé, tout le reste est automatique.

## Décisions retenues

- **Pas de relecture par Camille.** Le résumé est une reconstitution neutre de ce qui s'est dit, appuyée sur la transcription.
- **Une seule action pour Camille :** confirmer la fin du rendez-vous. Si elle l'a déjà fait pendant la consultation (fenêtre de fin de la phase During), l'étape est sautée.
- **Rien n'est envoyé avant cette confirmation.**
- **Doses, médicaments et valeurs de labo :** marqués « à vérifier », jamais présentés comme prescrits. Le médecin les confirme dans sa version, puisque personne ne les relit côté Camille.
- **Envoi automatique** au médecin et à Camille, une fois la fin confirmée (hypothèse à confirmer, voir plus bas).
- **Historique :** résumé structuré, avec la transcription accessible à la demande (à confirmer).

## Ce que le dépôt Mo fait déjà

- `summarize_doctor_visit` produit un résumé ancré dans la transcription et le range dans la timeline à la date du rendez-vous.
- Les faits cliniques (médicament, dose, fréquence, examen, valeur de labo, intervalle) passent par une confirmation (`propose_clinical_fact`, `resolve_confirmation`). **Ce choix change :** la confirmation par le membre devient facultative, les faits restent « à vérifier » et le médecin confirme.
- Deux follow-ups sont déjà construits (`build_followup_payloads`), et les engagements pris en visite sont suivis par `record_commitment` et `due_commitments`.
- **Nouveau pour cette phase :** la confirmation de fin comme seul geste de Camille, l'envoi automatique, le marquage « à vérifier » dans les deux versions, le partage à un tiers et l'effacement.

## Vue d'ensemble

```mermaid
flowchart LR
    S1["1. Générer le résumé"] --> S2["2. Extraire les actions"]
    S2 --> S3["3. Confirmer la fin"]
    S3 --> S4["4. Préparer deux versions"]
    S4 --> S5["5. Envoyer"]
    S5 --> S6["6. Alimenter l'historique"]
    S6 --> S7["7. Rappels et suivi"]

    S3 -. "fin déjà confirmée" .-> S4
    S3 -. "fin non confirmée" .-> S3
    S6 -. "effacement demandé" .-> OUT(["Sortie du flow"])
    S7 -. "prochain rendez-vous" .-> BEFORE(["Phase Before"])
```

Trait plein : chemin nominal. Pointillés : edge cases qui renvoient vers une autre étape ou sortent du flow.

## Étapes, frictions et edge cases

### 1. Générer le résumé

À la fin de l'écoute, Mo produit un compte rendu à partir de la transcription.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Consultation sans aucune action | Résumé court et utile, sans invention d'actions | Continue |
| La transcription a des trous (écoute interrompue) | Le résumé le dit et ne prétend pas être complet | Continue |

### 2. Extraire les actions

Traitements, examens, prochains rendez-vous.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Erreur de transcription sur un dosage, une durée ou un nom de médicament | La donnée est marquée « à vérifier », exclue du plan présenté comme décidé, et confirmée par le médecin | Continue |
| Désaccord entre l'agent et ce que le médecin dit avoir demandé | Le médecin fait foi : la ligne est marquée « à confirmer » | Continue |
| Un traitement est seulement évoqué (« on pourrait essayer… ») | Enregistré comme évoqué, jamais comme prescrit | Continue |

### 3. Confirmer la fin

Camille indique seulement que le rendez-vous est terminé. Elle ne relit rien : le résumé est une reconstitution neutre de ce qui s'est dit.

**Frictions**
- Sans relecture, une erreur de transcription peut partir sans que personne ne la voie.
- Elle peut oublier de confirmer la fin du rendez-vous.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Elle a déjà confirmé la fin pendant la consultation | Cette étape est sautée | Passe à l'étape 4 |
| Elle ne confirme pas la fin | Rappel à l'heure de fin prévue. Le résumé est préparé mais rien n'est envoyé tant que la fin n'est pas confirmée | Reste à l'étape 3 |
| Dose, médicament ou valeur de labo mal reconnus | Marqués « à vérifier », jamais présentés comme prescrits. Le médecin les confirme dans sa version | Continue |
| Mauvaise nouvelle (diagnostic grave) | Ton neutre, envoi différé, renvoi vers le médecin | Reste à l'étape 3 |
| Accessibilité : lecture difficile, français non principal | Version simple, taille ajustable, langue au choix | Continue |

### 4. Préparer deux versions

Une version simple pour Camille, une version technique pour le médecin. Les deux contiennent les mêmes faits.

**Friction**
- Deux textes à garder cohérents. Le médecin veut du court, Camille veut de l'actionnable.

### 5. Envoyer

Envoi automatique au médecin et à Camille, une fois la fin du rendez-vous confirmée.

**Friction**
- Le médecin peut y voir une intrusion, ou une responsabilité qu'il n'a pas choisie.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Le médecin ne répond pas ou n'utilise pas l'app | Le follow-up part en lecture seule, sans attente de réponse | Continue |
| Partage à un tiers (conjoint, autre spécialiste, mutuelle) | Partage granulaire, jamais par défaut | Reste à l'étape 5 |

### 6. Alimenter l'historique

Le meeting rejoint l'historique de Camille, daté du rendez-vous.

**Friction**
- Si l'historique reste un silo de plus, il se perd. Il faut un export.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Camille demande l'effacement alors que le médecin a déjà reçu | Suppression de sa copie, et information claire sur ce qui reste chez le médecin | Sortie du flow |
| Incohérence avec une consultation précédente (traitement changé, symptôme qui revient) | L'app le signale à Camille et au médecin | Continue |

### 7. Rappels et suivi

Prise de médicament, examen à refaire, prochain rendez-vous.

**Friction**
- Sans rappel ni lien avec son agenda, le follow-up n'est pas lu.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Prochain rendez-vous à prendre | Camille repart vers la phase Before | Boucle vers Before |
| L'intervalle donné est ambigu (« avant la prochaine fois ») | Le rappel reste sans date plutôt que d'en inventer une | Continue |

## Garde-fous qui s'appliquent à ce flow

- **A. Consentement** : celui de Camille pour le traitement de ses données, et un accord séparé pour chaque tiers.
- **B. Garde-fou médical** : le résumé rapporte ce qui a été dit, sans conseil, sans interprétation, sans réassurance.
- **C. Panne de l'IA** : le brouillon est conservé, l'envoi peut être relancé.
- **D. Parcours incomplet** : Camille choisit After sans avoir fait During.
- **E. Confiance** : chaque fait renvoie à l'extrait d'origine, et elle peut tout supprimer.

## Questions ouvertes

1. **L'envoi au médecin est-il bien automatique ?** J'ai supposé oui, puisque Camille ne valide rien. Alternative : une validation pour l'envoi au médecin seulement.
2. **Comment le médecin reçoit-il le follow-up et confirme-t-il les faits « à vérifier » ?** Canal Alan, mail, ou autre.
3. **Durée de l'envoi différé pour une mauvaise nouvelle.** 30 minutes est une valeur proposée, à confirmer.
4. **La confirmation par le membre dans le dépôt** (`resolve_confirmation`) reste-t-elle disponible en option, ou disparaît-elle ?
