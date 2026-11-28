# User flow : Before (avant la consultation)

**Persona :** Camille, patiente couverte par la mutuelle Alan.
**Phase :** Before, première des trois phases (Before, During, After).
**Statut :** validé, en attente du flow During.

## Objectif

Camille raconte ses symptômes avec ses mots. L'app les traduit en langage médical et envoie un mail clair à son spécialiste avant le rendez-vous.

## Hypothèses confirmées

- Camille arrive sur une **page d'onboarding** et choisit sa phase : Before, During ou After. Le user flow ne démarre qu'à ce choix.
- Le spécialiste est **toujours agréé par Alan**. Son adresse est déjà connue : Camille n'a qu'à le sélectionner.
- Le spécialiste a **déjà donné son consentement RGPD** en amont.
- Alan **connaît le rendez-vous** (spécialiste et date), ce qui permet de préremplir le choix du spécialiste.
- Camille peut **revenir à l'onboarding** à tout moment. Son brouillon est conservé.

## Vue d'ensemble

```mermaid
flowchart LR
    S1["1. Choisir sa phase<br/>(onboarding)"] --> S2["2. Raconter"]
    S2 --> S3["3. Clarifier"]
    S3 --> S4["4. Traduire"]
    S4 --> S5["5. Relire et valider"]
    S5 --> S6["6. Choisir le spécialiste"]
    S6 --> S7["7. Confirmer"]

    S1 -. "consultation déjà commencée" .-> DURING(["Bascule vers During"])
    S2 -. "signal d'urgence" .-> URG(["Sortie : 15 / 3114"])
    S3 -. "symptômes flous" .-> S2
    S5 -. "version refusée" .-> S4
    S7 -. "rendez-vous modifié" .-> S6
```

Trait plein : chemin nominal. Pointillés : edge cases qui renvoient vers une autre étape ou sortent du flow.

## Étapes, frictions et edge cases

### 1. Choisir sa phase

Page d'onboarding : Camille choisit Before, During ou After. Le flow démarre à ce choix.

**Friction**
- Elle ne sait pas dans quelle phase elle est, ou hésite entre deux.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Elle choisit Before alors que la consultation a déjà commencé | L'app propose de passer à During | Bascule vers During |
| Elle revient à l'onboarding en cours de route | Le brouillon est conservé, reprise à l'étape où elle s'est arrêtée | Reprise de l'étape en cours |

### 2. Raconter

Texte ou voix, en langage naturel.

**Friction**
- Elle ne sait pas ce qui est pertinent. Elle oublie traitements et antécédents.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Signal d'urgence (douleur thoracique, idées suicidaires) | Le mail ne convient pas. L'app oriente vers le 15 ou le 3114 | Sortie du flow |
| Langue ou écriture non standard (anglais, fautes, argot) | L'agent reformule et fait confirmer | Reste à l'étape 3 |

### 3. Clarifier

L'agent pose des questions courtes sur la durée, la localisation et l'intensité.

**Friction**
- Trop de questions et elle abandonne.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Symptômes flous (« je me sens pas bien ») | Questions ciblées, jamais d'invention | Retour étape 2 |
| Réponses contradictoires entre elles | L'agent demande à Camille de trancher | Reste à l'étape 3 |
| Plusieurs motifs de consultation | Un motif principal, le reste en secondaire | Continue |

### 4. Traduire

Le récit devient un texte médical structuré.

**Friction**
- Le texte perd sa voix. Les nuances (« fatiguée comme jamais ») disparaissent.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Hallucination : un terme plus grave que ce qu'elle a dit | Chaque terme médical est relié à sa phrase source. Sans confirmation de Camille, il est retiré | Contrôle avant l'étape 5 |

### 5. Relire et valider

Vue côte à côte : « mes mots / ce que le spécialiste recevra ».

**Friction**
- Elle ne comprend pas le texte médical. Elle valide sans vérifier, ou n'ose pas envoyer.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Elle refuse la version proposée | Elle édite elle-même ou demande une reformulation | Retour étape 4 |

### 6. Choisir le spécialiste

Elle sélectionne son spécialiste dans la liste des médecins agréés Alan. Comme Alan connaît le rendez-vous, le spécialiste est prérempli. Son adresse est déjà connue.

**Friction**
- Elle a du mal à retrouver son spécialiste dans la liste (noms proches, plusieurs lieux d'exercice), quand il n'est pas prérempli.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Homonymes ou plusieurs lieux d'exercice | Spécialité et ville affichées, confirmation avant envoi | Reste à l'étape 6 |
| Elle choisit le mauvais spécialiste | Récap « le mail ira à Dr X, cardiologue, Lyon » avant l'envoi, annulation possible | Reste à l'étape 6 |
| Plusieurs rendez-vous à venir | Elle choisit lequel concerne ce mail | Reste à l'étape 6 |
| Le rendez-vous prérempli est erroné ou absent | Sélection manuelle dans la liste des spécialistes agréés | Reste à l'étape 6 |
| Camille n'a pas encore consenti au traitement de ses données par l'IA | Envoi bloqué tant qu'elle n'a pas accepté. Le consentement du spécialiste est acquis en amont | Reste à l'étape 6 |

### 7. Confirmer

Statut d'envoi, puis résumé à emporter.

**Friction**
- Rien ne garantit que le spécialiste lira le mail. Camille croit l'avoir prévenu.

**Edge cases**
| Cas | Réponse prévue | Renvoie vers |
|---|---|---|
| Rendez-vous annulé ou décalé après l'envoi | Le mail est mis à jour ou retiré, et Camille est prévenue | Retour étape 6 |
| Le spécialiste ne lit pas | Camille emporte un résumé de 3 lignes à montrer en consultation | Passe en phase During |

## Garde-fous qui s'appliquent à ce flow

Ces flows transversaux se déclenchent quand leur condition apparaît, dans toutes les phases.

- **A. Consentement et données de santé** : consentement de Camille avant tout traitement.
- **B. Garde-fou médical** : aucune sortie de l'IA ne ressemble à un diagnostic ou une prescription. Un signal d'urgence suspend le flow.
- **C. Erreur ou panne de l'IA** : état d'erreur lisible, brouillon conservé si l'envoi échoue.
- **D. Parcours incomplet** : l'onboarding permet de choisir n'importe quelle phase, même sans avoir fait la précédente.
- **E. Confiance et transparence** : Camille peut voir la source d'une phrase, corriger, ou tout supprimer.

## Décision à confirmer

Camille valide-t-elle toujours avant l'envoi ? Recommandation : oui, avec la vue côte à côte de l'étape 5. Alternative : l'app prépare seulement un brouillon.

## Pour la démo du hackathon

- Montrer le garde-fou d'urgence (étape 2) et le consentement de Camille (étape 6).
- Montrer le contrôle de l'hallucination (étape 4) : un terme médical relié à la phrase de Camille.
