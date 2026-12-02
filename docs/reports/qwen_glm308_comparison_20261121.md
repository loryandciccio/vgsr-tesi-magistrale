# Qwen e GLM sulle 308 query TravelPlanner: confronto finale, 21 novembre 2026

Questo report chiude la campagna TravelPlanner sole-planning sulle **308 query di
tre giorni del test**. Confronta i due backbone, Qwen (`lab-qwen38`) e GLM
(`lab-glm53-fast`), sulla stessa pipeline e con lo **stesso evaluator ufficiale**,
query per query.

**In breve**
- **Il miglior risultato ufficiale è di Qwen**: D-chain + R5 passa su **252
  query su 308 (81,8%)**. Il miglior braccio GLM, D-chain + R2, passa su **237
  (76,9%)**.
- **Il vantaggio di Qwen viene tutto dalla consegna, non dalla qualità dei
  piani.** Qwen consegna un piano D-chain su 267 query, GLM su 244. Sulle 237
  query in cui consegnano entrambi, GLM passa più spesso: 203 contro 171 senza
  repair, 230 contro 223 con R5.
- **La perdita di consegna di GLM nasce quasi tutta prima della
  pianificazione.** GLM legge come viaggio di sola andata 37 query che il
  benchmark considera ad anello (Qwen 28), e il controllo di ancoraggio rifiuta
  15 sue interpretazioni (Qwen 8).
- **Le conclusioni metodologiche valgono per entrambi i modelli.**
  - il contesto fra nodi è decisivo;
  - il grafo generato dall'LLM non batte la catena fissa;
  - il repair selettivo batte nettamente la rigenerazione globale;
  - fra i bracci selettivi non c'è una graduatoria;
  - il verificatore locale è affidabile sui piani DAG.

È un **confronto descrittivo fra due configurazioni**, non un esperimento
controllato fra modelli (vedi *Cosa differisce*). Tutti i risultati sono di
sviluppo post-test.

## Cosa è stato confrontato

| | Qwen | GLM |
| --- | --- | --- |
| Modello | `lab-qwen38` | `lab-glm53-fast` |
| Reasoning | thinking richiesto off | default (reasoning visibile in 9.279 risposte) |
| Prompt del nodo `segments` | originale | regola *scoped*, qualificata sul train prima del test |
| Blocchi | 3 (103 + 103 + 102) | 6 (52 + 52 + 51 + 51 + 51 + 51); blocco 6 composto da due run |
| Temperatura, concorrenza | 0, 1 | 0, 1 |
| Condizioni e bracci | B0, D-fixed, D-chain, D-auto, D-fixed-nc, D-chain-nc; R1, R2, R4, R5, globale | identici |
| Wallet repair | 24.576 token per braccio | identico |
| Verificatore locale | Operational Verifier congelato | identico |
| Valutazione ufficiale | `eval.py` `98f73a4`, annotazioni `c0edcef` | identica, stessi hash |

Le 308 posizioni coincidono una per una: lo script di confronto lo verifica, e
verifica anche che annotazioni ed evaluator abbiano gli stessi hash.

**Cosa differisce.**
- **Reasoning.** Qwen lavora senza thinking, GLM con il reasoning di default.
  Le due configurazioni non sono pari per calcolo per chiamata.
- **Regola scoped.** Per GLM il nodo `segments` ha una regola che ne restringe
  il perimetro. È stata introdotta perché, sul train, GLM marcava come
  `unknown` dei percorsi validi per motivi fuori dallo scope del nodo.
- **Trasporto.** GLM ha usato scadenze di trasporto lunghe; il blocco 1 di Qwen
  ha usato quelle originali.

Sono differenze di configurazione, decise prima del test, e non vengono
separate dall'effetto del backbone.

## Risultati ufficiali a confronto

Final Pass dell'evaluator ufficiale sulle 308 query (piani consegnati fra
parentesi).

| Export | Qwen | GLM | GLM meglio | Qwen meglio | p esatto |
| --- | ---: | ---: | ---: | ---: | ---: |
| B0 (generazione diretta) | 68 (305) | 78 (297) | 41 | 31 | 0,29 |
| D-fixed | 0 (267) | 0 (165) | 0 | 0 | — |
| D-chain | 196 (267) | **209** (244) | 43 | 30 | 0,16 |
| D-auto | 193 (263) | **203** (233) | 44 | 34 | 0,31 |
| D-fixed-nc | 0 (220) | 0 (140) | 0 | 0 | — |
| D-chain-nc | 2 (227) | **34** (185) | 34 | 2 | 2·10⁻⁸ |
| D-chain + R1 | **249** | 230 | 12 | 31 | 0,005 |
| D-chain + R2 | **248** | 237 | 18 | 29 | 0,14 |
| D-chain + R4 | **251** | 235 | 13 | 29 | 0,02 |
| D-chain + R5 | **252** | 236 | 15 | 31 | 0,03 |
| D-chain + globale | 203 | 211 | 39 | 31 | 0,40 |
| D-auto + R1 | **246** | 223 | 14 | 37 | 0,002 |
| D-auto + R2 | **246** | 225 | 14 | 35 | 0,004 |
| D-auto + R4 | **246** | 225 | 13 | 34 | 0,003 |
| D-auto + R5 | **243** | 221 | 16 | 38 | 0,004 |
| D-auto + globale | 199 | 205 | 39 | 33 | 0,56 |

Il p è del sign test esatto appaiato sulle 308 query. I contrasti sono
descrittivi, non corretti per molteplicità.

- **Senza repair GLM è avanti, con il repair selettivo Qwen è avanti.**
  - In costruzione GLM supera Qwen di 13 query (D-chain) e 10 (D-auto), ma la
    differenza non è significativa.
  - Dopo il repair selettivo Qwen supera GLM di 11–23 query; su D-auto la
    differenza è netta per tutti i bracci.
- **Senza contesto le catene GLM reggono meglio:** D-chain-nc fa 34 contro 2.
- **Il globale si comporta allo stesso modo nei due modelli.** Aggiunge poco
  alla costruzione: +7 / +6 query per Qwen, +2 / +2 per GLM.
- **L'unione dei due modelli** passerebbe su 267 query con D-chain + R5 (86,7%)
  e su 109 con B0.

## Da dove viene la differenza: consegna contro qualità

| D-chain | Qwen | GLM |
| --- | ---: | ---: |
| Query con piano consegnato | 267 | 244 |
| Promosse su piani consegnati, costruzione | 196 / 267 (73,4%) | 209 / 244 (85,7%) |
| Promosse su piani consegnati, + R5 | 252 / 267 (94,4%) | 236 / 244 (96,7%) |
| Query consegnate da entrambi | 237 | 237 |
| Promosse su queste 237, costruzione | 171 | **203** |
| Promosse su queste 237, + R5 | 223 | **230** |
| Consegnate solo da questo modello | 30 | 7 |

- **A parità di query, i piani GLM sono più spesso corretti**, già in
  costruzione (+32 query) e anche dopo il repair (+7). Qwen ha più piani da
  riparare: 71 stati eleggibili D-chain contro 34 di GLM. Il repair ne
  recupera la maggior parte, quasi tutti per budget.
- **Qwen vince perché consegna su 30 query in cui GLM non produce nessun
  piano**, contro 7 nel verso opposto. Il distacco finale di 16 query (252
  contro 236) è più piccolo del saldo di consegna (+23 per Qwen).

## Perché GLM consegna meno: l'estrazione dei vincoli

L'analisi di estrazione confronta l'interpretazione della query prodotta da
ciascun modello con le annotazioni ufficiali. È stata eseguita offline, dopo il
congelamento dei piani, con `scripts/analyze_glm308_extraction_accuracy.py`
(derivato da quello di Qwen).

| | Qwen | GLM |
| --- | ---: | ---: |
| Output grezzo corretto in tutti i campi | 276 | 260 |
| Corretto in tutti i campi esclusa la destinazione finale (`terminal`) | 301 | 293 |
| Vincoli locali corretti (camera, regole, trasporto, cucina) | 307 | 298 |
| `terminal` letto come sola andata | 28 | **37** |
| … con anche la destinazione mancante | 1 | **12** |
| Interpretazioni rifiutate dal controllo di ancoraggio | 8 | **15** |
| … con estrazione in realtà corretta | 3 | **13** |
| Prefissi rifiutati in totale | 38 | **52** |
| Costruzione fallita con estrazione corretta (D-chain) | 1 + 2 `segments` | **10** |

- **L'errore principale è lo stesso: il `terminal`.** Formule come «ends in X»
  vengono lette come viaggio di sola andata, mentre il benchmark richiede
  sempre il ritorno all'origine. GLM lo fa su 37 query, Qwen su 28. In 12 casi
  GLM sposta la destinazione nel `terminal` e lascia vuoto il campo
  destinazione.
- **GLM è punito di più dal controllo di ancoraggio.** Delle sue 15
  interpretazioni rifiutate, 13 erano corrette: il controllo non trova
  un'evidenza testuale che ritiene necessaria. I motivi segnalati sono 10
  `constraint_not_in_evidence` e 6 `value_not_in_evidence`, su 15 query. È
  plausibile che GLM parafrasi l'evidenza invece di citarla, ma non l'ho
  verificato caso per caso.
- **GLM aggiunge vincoli di trasporto non richiesti** (8 spuri nell'output
  grezzo), tutti neutralizzati dalla specifica effettiva.
- **Con estrazione corretta i due modelli si equivalgono quasi.** D-chain + R5
  passa su 251 / 272 per Qwen (92,3%) e su 236 / 266 per GLM (88,7%). Il resto
  della differenza viene dalle 23 query GLM non consegnate pur con estrazione
  corretta: 13 rifiutate dall'ancoraggio e 10 fallite in costruzione.
- **Dove l'estrazione sbaglia, B0 è meglio della pipeline per entrambi.**
  D-chain + R5 contro B0 perde 1–11 per Qwen e 0–13 per GLM, perché la
  pipeline non consegna. Dove l'estrazione è corretta vince 196–2 per Qwen e
  178–7 per GLM.

## Le conclusioni metodologiche valgono per entrambi

| Conclusione | Qwen | GLM |
| --- | --- | --- |
| Contesto fra nodi: D-chain contro D-chain-nc | 194–0 | 177–2 |
| Catena contro decomposizione fissa: D-chain contro D-fixed | 196–0 | 209–0 |
| Grafo LLM contro catena: D-auto contro D-chain | 18–21, p = 0,75 | 23–29, p = 0,49 |
| Repair primario: D-auto R5 contro globale | 44–0 | 16–0 |
| Repair: D-chain R5 contro globale | 49–0 | 25–0 |
| Selettivi fra loro: R5 contro R4 (D-auto / D-chain) | 3–6 / 5–4 | 0–4 / 1–0 |
| DAG contro diretta: D-chain + R5 contro B0 | 197–13 | 178–20 |
| Falsi positivi del verificatore locale | 0 | 1 (query 371, errore di estrazione) |
| Locale più severo dell'ufficiale | B0 e globale (lookup attrazioni) | B0 e globale (stessa causa) |

1. **La pipeline DAG con contesto è il risultato più solido.** Con entrambi i
   backbone porta la generazione da circa il 22–25% (B0) a circa il 64–68% già
   in costruzione, e oltre il 76% con il repair selettivo.
2. **La decomposizione fissa (D-fixed) fallisce sempre,** con e senza
   contesto: 0 su 308 per entrambi i modelli. Togliere il contesto alla catena
   la fa crollare (194–0 per Qwen, 177–2 per GLM).
3. **Il grafo generato dall'LLM non ha mostrato alcun vantaggio** su nessuno
   dei due modelli. Consegna anche meno piani.
4. **Il repair selettivo è nettamente migliore del globale** su entrambi i
   modelli. Il vantaggio è più ampio per Qwen perché Qwen ha più piani da
   riparare, quasi tutti per budget.
5. **Fra R1, R2, R4 e R5 nessuna differenza di recupero** è significativa in
   nessuno dei due modelli. Per Qwen R5 era il più economico.
6. **Il verificatore operativo locale è uno strumento affidabile per i piani
   DAG:** un solo falso positivo in 2 × 16 export, dovuto all'estrazione. Va
   invece corretto per i piani in formato intero, dove sottostima B0 e il
   globale.

## Costi

| Totale campagna | Qwen | GLM |
| --- | ---: | ---: |
| Risposte del modello | 13.759 | 10.656 |
| Token di input riportati | 95,3 M | 64,1 M |
| Token di output riportati | 2,71 M | 1,87 M |
| Somma latenze HTTP | 90.899 s (25,2 h) | 117.555 s (32,7 h) |
| Latenza media per risposta | 6,6 s | 11,0 s |
| Finish reason `length` | 43 | 8 |
| Fallimenti di trasporto | 0 | 2 (un 429, un timeout incerto) |

I totali GLM includono le 165 risposte dei due run interrotti del blocco 6.

- **GLM usa meno chiamate e meno token**, perché entrano nella pipeline meno
  query (più prefissi rifiutati) e ci sono meno stati da riparare (63 contro
  141).
- **GLM è più lento per chiamata**, coerente con il reasoning di default. I
  token di reasoning non sono riportati da nessuno dei due servizi: il dato
  manca, non vale zero.
- **I token sono quelli riportati dal servizio, non un costo monetario.**

## Limiti

- **Post-test.** Le 308 query sono state osservate durante lo sviluppo: i
  risultati non sono evidenza held-out.
- **Configurazioni, non modelli.** Reasoning, prompt `segments` e trasporto
  differiscono: il confronto non isola il backbone.
- **Un campione per query, temperatura 0.** Nessuna stima della variabilità
  fra esecuzioni.
- **Composizione dei blocchi.** I blocchi di Qwen e GLM hanno dimensioni
  diverse; il blocco 6 GLM è composto da due run, il blocco 2 Qwen è un rerun.
- **Il limite principale è a monte.** Il prefisso conservativo esclude il 12%
  (Qwen) e il 17% (GLM) delle query, quasi sempre per la lettura del
  `terminal`. È stato fissato prima del test e non è stato modificato.

## Cosa resta aperto

Le indicazioni seguenti nascono dall'aver osservato il test. Andrebbero
sviluppate e qualificate sul train, e verificate su dati nuovi, non sulle
stesse 308 query.
- Trattare il `terminal` coerentemente con il ciclo chiuso del benchmark
  eliminerebbe la causa più frequente di mancata consegna in entrambi i
  modelli.
- Il controllo di ancoraggio rifiuta 13 interpretazioni GLM che erano
  corrette (3 per Qwen).
- Il parser del formato intero va corretto sul lookup delle liste di
  attrazioni, per misurare B0 e il globale senza artefatti.

## Fonti e riproducibilità

- **Report di partenza.**
  - Qwen: [valutazione ufficiale](qwen308_official_evaluation_20261120.md),
    [aggregato dei blocchi](qwen308_pooled_20261120.md),
    [estrazione](qwen308_extraction_accuracy_20261120.md).
  - GLM: [valutazione ufficiale](glm308_official_evaluation_20261121.md),
    [blocco 6 e cumulativo](glm_scoped_block6_20261121.md).
- **Metriche:** `docs/reports/qwen_glm308_comparison_20261121.metrics.json` e `docs/reports/glm308_extraction_accuracy_20261121.metrics.json` (senza le righe per query).
- **Script** (offline, nessuna chiamata a modelli):
  - `scripts/compare_qwen_glm308.py` produce il confronto;
  - `scripts/analyze_glm308_extraction_accuracy.py` produce l'estrazione GLM.
- **Output locali** in `results/evaluation/`, ignorati da Git perché
  contengono le query del test:
  - `qwen_glm308_comparison_20261121.json`;
  - `glm308_official_20261121/extraction-accuracy.json`.
