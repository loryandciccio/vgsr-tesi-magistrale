# Analisi aggiunte per la tesi (29 novembre 2026)

Quattro analisi aggiuntive del 29/11 sui risultati, per la tesi e la presentazione.
Tutte offline: nessuna chiamata a modelli, nessun uso del valutatore ufficiale come guida.

- **Script:** `scripts/thesis_figures/analisi_aggiuntive.py`
  (`python3 -I -B scripts/thesis_figures/analisi_aggiuntive.py`).
- **Dati:** `docs/reports/analisi_aggiuntive_20261129.metrics.json` (solo aggregati).
- **Tabelle:** `tesi/tabelle/{tp_effetti,trip_effetti,trip_limite_chiamate,costo_per_fase,confronto_letteratura}.tex`.
- **Figure:** `tesi/figure/grafici/{trip_limite_chiamate,costo_per_fase}.pdf`.

## 1. Quanto è grande l'effetto

Ogni confronto appaiato riporta ora la differenza in punti percentuali, con l'intervallo al 95% di Newcombe (1998, metodo 10).

- **Calcolo:** parte dagli intervalli di Wilson delle due quote e tiene conto della correlazione fra le richieste.
- **Copertura:** simulata con seme fisso alle dimensioni della tesi, sta fra 94% e 97%.

| Confronto | TravelPlanner, Qwen | TravelPlanner, GLM | Trip (120) |
|---|---|---|---|
| Struttura contro LLM da solo | +41,6 [34,7; 47,8] | +42,5 [35,3; 49,0] | +40,0 [29,8; 48,9] |
| Archi fra i giorni (GI → GC) | +63,6 [58,0; 68,8] | +67,9 [62,3; 72,8] | — |
| Candidati vincolanti e backtracking | — | — | +63,3 [53,5; 70,7] |
| Riparazione RBC sulla costruzione | +18,2 [13,9; 22,5] | +8,8 [5,6; 12,0] | 0,0 [−1,8; 1,8] |
| Riparazione RG sulla costruzione | +2,3 [0,6; 4,0] | +0,7 [−0,3; 1,7] | +1,7 [−1,1; 4,7] (backtracking) |
| RG sulla costruzione greedy | — | — | +25,8 [17,9; 33,6] |
| GM al posto di GC | −1,0 [−4,9; 3,0] | −1,9 [−6,5; 2,6] | — |
| Sistema intero | +59,7 [52,9; 65,6] | +51,3 [44,0; 57,7] | +41,7 [32,0; 50,0] |

**Da dire.**
- **I blocchi che contano.** Gli effetti sono di decine di punti, con intervalli lontani dallo zero: collegare le decisioni (+64–68 punti) e limitare le scelte (+63).
- **Il grafo scelto dal modello.** L'intervallo di GM contro GC comprende lo zero: al massimo 3 punti in più, al massimo 6,5 in meno.

## 2. Trip: quante chiamate servono davvero

La costruzione con backtracking si ferma a 40 chiamate. Le richieste al modello non dipendono dalle chiamate rimaste, con una sola eccezione: la seconda richiesta dopo una risposta fuori lista, consentita solo se restano almeno 2 chiamate. Controllato in `gplan/planner.py`. La ricerca si ferma al primo piano valido.

Con un limite k < 40, quindi, l'esecuzione sarebbe stata le prime k chiamate di quella registrata. Sopra 40 non si può dire nulla.

| Limite | Validi su 120 | 3–5 città | 6–7 città | 8–10 città | Chiamate di costruzione per piano valido |
|---:|---:|---:|---:|---:|---:|
| 10 | 75 (62%) | 92% | 74% | 26% | 9,4 |
| 20 | 88 (73%) | 96% | 91% | 40% | 11,6 |
| 30 | 95 (79%) | 96% | 96% | 53% | 12,9 |
| 40 | 95 (79%) | 96% | 96% | 53% | 14,8 |

**Da dire.**
- **Il piano valido più costoso** ha usato 27 chiamate. Un limite di 30 dà gli stessi 95 piani validi con il 13% di chiamate di costruzione in meno (1.227 contro 1.407).
- **I fallimenti.** Dei 25 record falliti, 18 hanno esaurito le 40 chiamate; gli altri 7 si sono fermati prima, perché la ricerca non aveva più alternative.
- **I viaggi lunghi non si risolvono con più chiamate.** Fra 30 e 40 chiamate non si aggiunge nessun piano valido. È un argomento per la ricerca deterministica sopra una certa dimensione, o per un limite proporzionale alla lunghezza.

## 3. Dove va il tempo

Medie per richiesta: secondi HTTP di attesa del modello.

| Configurazione | Lettura | Costruzione | Riparazione | Totale |
|---|---:|---:|---:|---:|
| TravelPlanner, Qwen, LLM da solo | — | 7 | — | 7 |
| TravelPlanner, Qwen, GC + RBC | 11 | 27 | 7 | 45 |
| TravelPlanner, Qwen, GC + RG | 11 | 27 | 19 | 57 |
| TravelPlanner, GLM, GC + RBC | 17 | 39 | 11 | 67 |
| Trip, backtracking | 2 | 12 | — | 14 |
| Trip, greedy + RG | 2 | 4 | 4 | 10 |
| Trip, ricerca deterministica | 2 | 0 | — | 2 |

**Da dire.**
- **Il costo è nella costruzione.** Su TravelPlanner è il 59% del tempo di GC + RBC, e il 71% dei token di input sta lì.
- **La riparazione selettiva è economica:** 7 secondi per richiesta contro i 19 della globale.
- **La lettura vale circa un quarto del tempo** (11 s su 45), ed è anche la fase in cui si perdono più richieste.

## 4. Confronto con i lavori pubblicati

Cifre lette sulle fonti il 29/11 (dettagli in `bibliografia.bib`).

| Lavoro | Modello | Insieme | Successo | Chiamate | Verifica nel ciclo |
|---|---|---|---:|---:|---|
| TravelPlanner, Direct | GPT-4-Turbo | test 1.000 | 4,4 | 1 | nessuna |
| Direct (da Hao et al.) | o1-preview | validation 180 | 10,0 | 1 | nessuna |
| LLM-Modulo | GPT-4-Turbo | validation 180 | 20,6 | ≤ 10 cicli | critici dei vincoli |
| Vincoli SMT (Hao et al.) | Claude-3 | test 1.000 | 93,9 | n.d. | risolutore SMT |
| Mind Evolution | Gemini 1.5 Flash | test 1.000 | 95,2 | 167 | funzione derivata dal codice ufficiale |
| Questa tesi, GC + RBC | Qwen3.8-Flash-Next | test, 3 giorni (308) | 81,8 (25,2 su 1.000) | 8,2 | verificatore proprio |
| NATURAL PLAN, 5 esempi | Gemini 1.5 Pro / GPT-4 | Trip 1.600 | 34,8 / 31,1 | 1 | nessuna |
| Mind Evolution | Gemini 1.5 Flash | Trip test 1.280 | 94,1 | 196 | funzione di valutazione |
| Questa tesi, backtracking | Qwen3.8-Flash-Next | Trip 120 | 78,3 (exact match) | 12,7 | verificatore proprio |

**Da dire, con cautela.** Il confronto non è alla pari: modelli diversi, insiemi diversi e budget diversi.

- **Rispetto all'LLM da solo,** con qualunque modello pubblicato, la struttura porta un modello medio e quantizzato molto più in alto.
- **I metodi che superano il 90%** usano un risolutore formale, oppure molte più chiamate (circa 170) con una funzione di valutazione derivata dal codice ufficiale.
- **Questa tesi** usa circa 8 chiamate e un verificatore indipendente dal valutatore ufficiale.
