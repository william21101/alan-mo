# User flow : During (pendant la consultation)

**Persona :** Camille, patiente couverte par la mutuelle Alan.
**Phase :** During, deuxième des trois phases (Before, During, After).
**Statut :** à valider.

## Objectif

Mo écoute la consultation avec l'accord du médecin. Il compare ce qui se dit aux points que Camille voulait aborder et lui signale ceux qui ne sont pas couverts. À la fin, Camille peut demander à Mo : « ai-je oublié quelque chose ? ». Mo ne diagnostique jamais.

## Décisions retenues

- **Alerte :** récap de fin par défaut, plus **un seul** signal discret en direct pour un point prioritaire non couvert.
- **Checklist :** issue du brief Before (ses mots et les champs `not_specified`).
- **Démo :** une transcription scriptée sert de secours si le micro ou le réseau pose problème.
- **Question finale à Mo :** Camille peut demander « ai-je oublié quelque chose ? » à la fin, et Mo répond à partir de la transcription. Elle reste possible une fois Camille sortie du cabinet, avec ajout du point au follow-up du médecin.
- **Fin de l'écoute :** le rendez-vous a une heure de fin connue d'Alan. À cette heure, une fenêtre demande à Camille de confirmer si le rendez-vous est toujours en cours ou terminé. L'écoute ne continue jamais au-delà sans cette confirmation.
- **Priorité des points :** règles fixes (durées longues, points que Camille a marqués importants).

## Ce que le dépôt Mo fait déjà

- Écoute via la Web Speech API du navigateur (EN/FR), transcription modifiable, indicateur de consentement.
- Le traitement (`summarize_doctor_visit`) ne se fait qu'à la fin.
- **Nouveau pour cette phase :** la comparaison en direct avec la checklist, le signal discret, et la réponse à « ai-je oublié quelque chose ? ».
- Règle du dépôt à respecter : « evidence only, never advice ». Les signaux ne citent que les points de Camille.

## Vue d'ensemble

```mermaid
flowchart LR
    S1["1. Choisir During"] --> S2["2. Obtenir le consentement"]
    S2 --> S3["3. Écouter"]
    S3 --> S4["4. Mettre en correspondance"]
    S4 --> S5["5. Signaler en direct"]
    S5 --> S6["6. Terminer et récap"]
    S4 --> S6
    S6 --> S7["7. Demander à Mo"]
    S7 --> AFTER(["Phase After"])

    S2 -. "le médecin refuse" .-> S6
    S3 -. "heure de fin du rendez-vous" .-> S6
    S6 -. "toujours en cours" .-> S3
    S4 -. "sujet sensible" .-> S6
    S5 -. "elle pose la question" .-> S4
    S7 -. "mise à jour du point" .-> S4
    S7 -. "elle a quitté le cabinet" .-> AFTER
```

Trait plein : chemin nominal. Pointillés : edge cases qui renvoient vers une autre étape ou sortent du flow.

## Étapes, frictions et edge cases

### 1. Choisir During

Onboarding : Camille choisit During. Mo charge la checklist issue de son brief Before.

**Friction**
- Elle ne se souvient plus des points qu'elle voulait aborder.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Aucun brief Before n'existe | 3 questions rapides sur le motif, puis la checklist est construite | Continue |
| Elle choisit During trop tôt, avant la consultation | Aucun micro n'est actif, Mo attend son feu vert | Reste à l'étape 1 |
| Plusieurs rendez-vous à venir | Elle choisit lequel concerne cette consultation | Reste à l'étape 1 |

### 2. Obtenir le consentement

Camille demande l'accord du médecin. L'indicateur de consentement s'affiche.

**Friction**
- Elle a peur de gêner. Un refus du médecin peut casser la relation.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Le médecin refuse l'écoute | Mode sans audio : elle dicte ses points après coup, Mo ne fait que structurer | Saute à l'étape 6 |
| Micro refusé ou non supporté par le navigateur | Saisie manuelle de la conversation, ou transcription scriptée en démo | Continue |

### 3. Écouter

La transcription défile en français ou en anglais. Le téléphone reste posé.

**Friction**
- Elle garde le téléphone à portée, ce qui coupe le contact visuel.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| La reconnaissance vocale s'arrête toute seule (silence, onglet en arrière-plan) | Relance automatique et indicateur « écoute interrompue » | Reste à l'étape 3 |
| Audio dégradé (bruit, masque, accent, voix basse) | Confiance faible : Mo n'alerte pas et note « à vérifier » | Continue |
| Réseau coupé, batterie faible ou écran verrouillé | Bascule en saisie manuelle, rattrapage à la fin | Continue |
| Visio ou présentiel | En visio l'audio vient de l'appel, en présentiel du micro. Un seul micro : pas de séparation des voix | Continue |

### 4. Mettre en correspondance

À chaque pause, chaque point est marqué couvert, partiel ou non abordé, avec sa citation.

**Friction**
- Trop d'alertes et elle coupe l'app. Pas assez et l'app ne sert à rien.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Faux positif : le sujet a déjà été traité autrement | Vérification avant alerte, avec seuil de confiance | Reste à l'étape 4 |
| Ce qui se dit contredit le brief préparé | Le live prime, la contradiction est notée pour le récap | Continue |
| Une dose, un médicament ou une valeur de labo est en jeu | Jamais d'alerte : la reconnaissance vocale déforme ces mots. Ils sont confirmés plus tard par Camille | Continue |
| Sujet sensible (annonce grave, violences, sexualité) | Mo reste volontairement silencieux, le point est reporté à la fin | Saute à l'étape 6 |

### 5. Signaler en direct

Un seul signal discret (vibration et une ligne), pour un point prioritaire non couvert.

**Frictions**
- Mauvais timing : le médecin est en plein examen.
- Elle n'ose pas dire « mon app m'a rappelé que… ».

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Pas de moment pour regarder l'écran | Le signal attend, puis rejoint le récap de fin | Passe à l'étape 6 |
| Elle ignore le signal | Le point reste dans le récap | Passe à l'étape 6 |
| Elle pose la question au médecin | Mo marque le point comme couvert | Retour étape 4 |
| Le signal ressemble à un avis médical | Formules limitées à « pense à demander / mentionner », jamais d'interprétation | Garde-fou |

### 6. Terminer et récap

Camille appuie sur Terminer, ou confirme la fin dans la fenêtre affichée à l'heure de fin du rendez-vous (Alan connaît cette heure). Le micro s'arrête. Mo montre 2 ou 3 points non couverts.

**Friction**
- Fatigue ou émotion en fin de consultation : elle ne lira pas une longue liste.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Consultation écourtée ou interrompue | Le récap est généré à partir de ce qui a été capté | Continue |
| L'heure de fin du rendez-vous est atteinte | Une fenêtre demande : « Votre rendez-vous est-il toujours en cours, ou terminé ? ». Silencieuse, elle n'interrompt personne | Terminé : étape 7 |
| Elle répond « toujours en cours » | L'écoute continue, la fenêtre revient 10 minutes plus tard | Retour étape 3 |
| Elle ne répond pas à la fenêtre | Au bout de 5 minutes, l'écoute se met en pause, la transcription est conservée, et elle peut reprendre | Reste à l'étape 6 |
| Elle a déjà appuyé sur Terminer | Aucune fenêtre n'apparaît | Continue |
| Le rendez-vous finit bien avant l'heure prévue | Le bouton Terminer reste disponible à tout moment | Continue |

### 7. Demander à Mo

Avant de partir ou juste après, Camille demande à Mo : « ai-je oublié quelque chose ? ». Mo répond à partir de la transcription.

**Frictions**
- Elle ne sait pas qu'elle peut le demander.
- Elle attend une réassurance que Mo n'a pas le droit de donner.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Des points ne sont pas couverts | Mo en liste 3 au plus, chacun avec sa source : son brief, une question du médecin restée sans réponse, un champ d'historique vide | Elle peut encore le dire |
| Rien ne semble oublié | Mo dit ce qu'il a vérifié et ses limites (« d'après ce que j'ai entendu »). Jamais « tout va bien » | Continue |
| La transcription a des trous (écoute interrompue) | Mo le dit, donne l'intervalle manquant, et ne conclut pas à l'exhaustivité | Continue |
| Elle pose une question médicale (« c'est grave ? ») | Pas de diagnostic. Mo la renvoie vers le médecin, ou escalade si c'est urgent | Garde-fou |
| Elle ajoute elle-même un point oublié | Le point entre dans la checklist et dans le follow-up au médecin | Passe en phase After |
| Elle dit « il en a parlé » alors que Mo l'avait marqué non couvert | Mo le marque couvert par Camille | Mise à jour étape 4 |
| Elle a déjà quitté le cabinet | Mo ne peut plus l'aider à poser la question en direct, il ajoute le point au follow-up du médecin | Passe en phase After |
| Question trop vague (« j'ai oublié un truc ») | Mo pose une seule question de clarification | Reste à l'étape 7 |

## Garde-fous qui s'appliquent à ce flow

- **A. Consentement** : l'accord du médecin pour l'écoute (étape 2) et celui de Camille pour le traitement de ses données.
- **B. Garde-fou médical** : aucune sortie de Mo ne ressemble à un diagnostic, une prescription ou une réassurance. Un signal d'urgence suspend le flow.
- **C. Panne de l'IA** : relance de l'écoute, saisie manuelle, brouillon conservé.
- **D. Parcours incomplet** : pas de brief Before, ou écoute oubliée.
- **E. Confiance** : chaque point signalé ou cité renvoie à l'extrait d'origine.

## Questions ouvertes

1. Délai sans réponse à la fenêtre de fin : 5 minutes avant la pause de l'écoute, c'est une valeur proposée à confirmer.
2. Intervalle de rappel quand Camille répond « toujours en cours » : 10 minutes, valeur proposée à confirmer.
3. Format de l'heure de fin : lue dans les données du rendez-vous d'Alan, ou simulée pour la démo ?
