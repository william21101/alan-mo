# DESIGN SYSTEM REFERENCE

> **Audience:** any AI agent that builds or edits UI in this repo.
> **Status:** the official company design system cannot be shared. The screenshots in `design-system-reference/screens/` are the **only** source of truth for how the UI looks. This file describes what those screenshots show.
> **Colours:** values below are read by eye from the screenshots and marked `~`. Measure them from the images before relying on an exact value.

## 1. Rule for agents (read this first)

1. **Use only what the screenshots show.** Every button, card, background, input, icon style, tab bar and illustration you build must match a component in section 4.
2. **Do not invent.** If you need a button, card, background, chip, modal, toggle or any other element that has no example in the screenshots, **stop and ask the user for a reference screen**. Do not design a similar-looking one.
3. **Reuse before you compose.** Build new screens by combining the listed components. Never restyle one.
4. **Ignore debug overlays.** The orange tag "Acceptance" and the labels `HealthTab`, `TodayTab`, `ShopTab`, `InsuranceTab`, `MoConversationScreen` in the screenshots are developer overlays. They are not UI. Never reproduce them.
5. **Do not copy the people or content shown.** The screens contain sample users, names, health notes and photos. Use neutral placeholder data in anything you build, never the names or health content from the screenshots.
6. **When two screenshots disagree, say so** and ask. Do not average them.
7. **Brand mascot:** the blue-violet bear "Mo" is shown as 3D illustrations. Do not redraw it. Use the supplied illustration assets only, or leave a clearly marked placeholder.

## 2. Screens (reference images)

Some areas of screens `02`, `03` and `06` are **blurred or pixelated on purpose** (names, health notes, chat messages, a photo). They are not components and carry no design information. Ignore them, and never try to recover or invent their content.

| File | Screen | What it demonstrates |
|---|---|---|
| `screens/01-consulter.png` | Consulter tab | Top bar, segmented switch, hero illustration, message input, action cards, section title, bottom navigation |
| `screens/02-chat-mo.png` | Conversation with Mo | Chat bubbles, read receipt, date separator, composer with attachment and microphone |
| `screens/03-profil-sante.png` | Health profile sheet | Close button, grabber, promo card with primary button, profile avatars with progress, list rows, folder card, add card |
| `screens/04-aujourdhui.png` | Aujourd'hui tab | Warm background, counter pill, large stat heading, info card with secondary button, programme card |
| `screens/05-sequiper.png` | S'équiper tab | Underline tabs, info strip, filter button, product cards, floating "Chat" pill |
| `screens/06-assurance.png` | Assurance tab | Insurance card, quick-action tiles, alert cards with primary button, filter chips |

## 3. Foundations (read from the screenshots)

### 3.1 Colour

| Role | Looks like | Where seen |
|---|---|---|
| Primary action | Saturated indigo-violet `~#5B5BE6`, white text | "Parler à Mo", "Mettre à jour", send button, full-width programme button |
| Primary gradient | Violet to indigo, slight vertical gradient | User chat bubble, send button |
| Accent text and icons | Same indigo-violet | Selected tab label, "Mo" segment, links, icons, "Filtrer", "Ajouter le widget" |
| Text strong | Near-black, slightly blue `~#1F2340` | Titles, card labels |
| Text muted | Grey-violet `~#8A8FB0` | Placeholders, secondary text, unselected segment |
| Card surface | White or near-white `~#FBFCFF` | Cards, bubbles, inputs |
| Alert surface | Cream-peach `~#FDF1E4`, orange warning icon `~#EE6C3A` | Alert cards on Assurance |
| Notification dot | Red `~#E5484D` | Badge on the "S'équiper" icon, avatar badges |

### 3.2 Backgrounds

Each tab has a **soft vertical gradient that fades to white**, with a **curved white edge** under the hero illustration. Do not use flat colours for tab backgrounds.

| Screen | Background |
|---|---|
| Consulter | Pale sky blue at the top, fading to white |
| Aujourd'hui | Warm peach-cream at the top, fading to white |
| S'équiper, Assurance | Pale lavender-periwinkle at the top, fading to white |
| Chat, profile sheet | Very pale lavender-white, almost flat |

### 3.3 Shape, depth, typography

- **Radius:** large and soft everywhere. Cards roughly 24–32 px, inputs and buttons fully pill-shaped, avatars rounded squares. No sharp corners.
- **Depth:** very light, diffuse shadows or a 1 px pale border. No hard drop shadows.
- **Type:** a rounded geometric sans-serif, regular and semi-bold weights. Large friendly titles, generous line spacing. Sentence case, no all-caps except the small overline above a card title ("MAL DE DOS").
- **Language of labels:** French, informal "tu" in chat, formal "vous" in cards.
- **Illustrations:** soft 3D renders (Mo, medical team, objects). Icons inside cards are also 3D renders. Small UI icons are simple rounded line or filled glyphs in the accent colour.

## 4. Components

For each component, the screenshot where it appears. If a component is not in this list, it is not allowed (rule 2).

### 4.1 Top bar (`01`, `04`, `05`, `06`)
Left: rounded-square avatar (cartoon on orange) or a hamburger button on the shop screen. Centre: **search pill** ("Rechercher", magnifier icon, pale translucent fill). Right: one or two **round icon buttons** (Mo face icon; berries counter pill "50" with berry icon; heart and bag on the shop).

### 4.2 Segmented switch (`01`)
Two options, "Mo" and "Équipe médicale". Selected: white pill with accent-colour text. Unselected: plain muted text with no background.

### 4.3 Hero (`01`, `04`)
Large 3D illustration (Mo with the medical team, or Mo alone) on the gradient, ending on the curved white edge.

### 4.4 Message input with send button (`01`)
White pill input with a thin pale border and muted placeholder ("Explique ma prise de sang"). To its right, a **round violet-gradient button** with a white paper-plane icon.

### 4.5 Action card (`01`)
White rounded card, a **3D icon on top**, a bold dark label below ("Consulter en vidéo", "Créer un rappel"). Used in a **horizontally scrolling row** (cards cut at the edge) and in a **two-column grid**.

### 4.6 Section title (`01`)
Bold, large, dark: "Agissez sur votre santé". Followed by large image cards.

### 4.7 Bottom navigation (`01`, `04`, `05`, `06`)
A **floating glass pill** with four tabs: Aujourd'hui, Consulter, Assurance, S'équiper. Icon above a label. Selected tab: a **tinted rounded background** and an accent-colour label. A **red dot** can sit on an icon. To the right, a separate **round Mo avatar button**.

### 4.8 Chat bubbles (`02`)
- **User:** right-aligned, violet gradient, white text, large radius.
- **Assistant (Mo):** left-aligned, white, dark text, large radius, several bubbles can stack.
- **Read receipt:** "lu" with a double check, muted, under the user bubble, right-aligned.
- **Date separator:** muted text ("Aujourd'hui à 14:01") centred between two wavy lines.

### 4.9 Chat composer (`02`)
Left: a violet "+" icon. Centre: white pill input "Ton message". Right: a violet microphone icon. Above it, small attachment thumbnails can show with a red recording dot.

### 4.10 Sheet header (`03`)
Square white close button with an "X" at the left. A short grey **grabber bar** centred below the header. Mo avatar centred at the top.

### 4.11 Promo card with primary button (`03`)
White card, a 3D heart at the top right, one line of muted text ("Parlez à Mo 3x pour débloquer l'historique"), then a **filled violet pill button** with white text ("Parler à Mo").

### 4.12 Profile card with avatars and list rows (`03`)
White card titled "Profils de santé". Avatars are **rounded squares** with a red badge and a thin **progress bar** under them. Below, **list rows**: a coloured round-square icon, a title, the member name at the right in muted text, a chevron.

### 4.13 Folder card and add card (`03`)
A white folder-shaped card with a thumbnail tucked at the top right, a bold title ("Fichiers et images") and a muted count. Next to it, a square card filled with pale lavender and a violet "+" at its centre.

### 4.14 Stat heading and subtitle (`04`)
Very large bold heading ("0 berries aujourd'hui") with a muted one-line subtitle below.

### 4.15 Info card with secondary button (`04`)
Pale blue rounded card. Bold title, short muted paragraph, an illustration on the right. **Secondary button:** white pill with accent-colour text ("Ajouter le widget").

### 4.16 Programme card (`04`)
Pale blue rounded card. Small caps overline ("MAL DE DOS"), bold title, muted paragraph, Mo illustration at the left, then a **full-width violet primary button** below.

### 4.17 Underline tabs (`05`)
Text tabs in a row (Lunettes, Lentilles, Bien-être, Lunettes de soleil). Selected: accent colour with a 2–3 px accent underline. The row scrolls horizontally.

### 4.18 Info strip (`05`)
A single horizontal row of small icon-and-text items ("0 € à payer", "Retour gratuit sous 14 jours"), muted, scrolls sideways.

### 4.19 Filter button (`05`)
Full-width white pill with a thin border, a sliders icon and an accent-colour label "Filtrer".

### 4.20 Product card (`05`)
Large rounded image area on a warm cream background, a **heart outline** top right, product name below ("Alan · Muguet") and a muted line ("4 coloris"). One full-width variant with a **secondary pill button** ("Essayez-les") and a two-column variant with a small face-scan icon button.

### 4.21 Floating chat pill (`05`)
White pill floating above the content, bottom right, with a violet filled chat icon and the label "Chat" in accent colour.

### 4.22 Insurance card (`06`)
Peach-gradient rounded card, title "Carte de Tiers-Payant", the member name and coverage line, a Mo illustration on the right, and a **white pill button with an eye icon** ("Détails").

### 4.23 Quick-action tiles (`06`)
Three equal white rounded tiles in a row. Accent-colour icon at the top, bold label below ("Envoyer un document", "Voir mes garanties", "Séjour à l'hôpital").

### 4.24 Alert card (`06`)
Cream-peach rounded card, an orange warning triangle at the left of a bold title, a muted paragraph below. Optionally a **violet primary pill button** ("Mettre à jour").

### 4.25 Filter chips (`06`)
A row of text chips at the bottom ("Tous", "Victor", "Junior"), the selected one with a tinted background. Partly visible in the screenshot.

## 5. Buttons: complete list

Only these exist. Any other button needs a new reference screen.

| Type | Look | Seen in |
|---|---|---|
| Primary | Filled violet pill, white bold text | "Parler à Mo", "Mettre à jour", programme button |
| Primary round (send) | Round violet gradient, white icon | Send in `01` |
| Secondary | White pill, accent-colour text | "Ajouter le widget", "Essayez-les", "Détails" (with icon) |
| Outline | White pill, thin border, icon and accent text | "Filtrer" |
| Icon button | White or translucent round or rounded-square, accent icon | Top bar, close "X", back arrow, heart |
| Floating pill | White pill with icon and label | "Chat" |
| Text tab | Text only, underline when selected | Shop tabs |
| Chip | Text, tinted when selected | Insurance filter chips |

## 6. What to do when something is missing

If the task needs a component that is not above, for example a modal dialog, a toggle, a date picker, a checkbox or a toast, then:
1. Say which component is missing and where you would use it.
2. Ask the user to supply a reference screenshot.
3. Do not ship a guess. A clearly marked placeholder is acceptable.

For the Camille flows, the end-of-appointment confirmation window (During) and the "à vérifier" labels (After) are **not shown** in the screenshots. They need a reference screen before they are built.
