# GLM 308: valutazione con l'evaluator ufficiale TravelPlanner, 21 novembre 2026

Domanda: dei piani prodotti dalla pipeline GLM (`lab-glm53-fast`) sulle 308
query di tre giorni, quanti sono corretti per l'evaluator ufficiale, e quanto
concorda il verificatore operativo locale?

Risposta breve:
- **Il miglior braccio è D-chain + R2, con 237 query su 308 (76,9%) promosse
  dall'evaluator ufficiale.** D-chain + R5 arriva a 236, R4 a 235. Il miglior
  braccio D-auto è R2 (o R4), con 225 (73,1%).
- **Senza repair, la costruzione DAG con contesto passa su 209 query (D-chain,
  67,9%) e 203 (D-auto, 65,9%).** Le catene fisse passano su zero query, con e
  senza contesto. La generazione diretta B0 passa su 78 (25,3%).
- **Il verificatore locale ha un solo falso positivo** (la query 371), dovuto
  all'estrazione dei vincoli e non al verificatore. Su tutti i piani DAG di
  costruzione e repair selettivo le altre 307 query coincidono.
- **Il limite è la consegna.** D-chain consegna 244 piani e D-auto 233: con il
  repair selettivo quasi tutti passano (237/244), ma 64 e 75 query restano
  senza piano.

La valutazione è **post hoc**. Tutti i piani erano congelati prima dello
scoring e nessun punteggio ufficiale è entrato in generazione o repair.
**Impostazione di input:** vincoli estratti dall'LLM dalla query in linguaggio
naturale. Le annotazioni strutturate ufficiali sono usate solo dall'evaluator.

## Ambiente e provenienza

È la stessa procedura usata per Qwen il 20 novembre
([report](qwen308_official_evaluation_20261120.md)).
- **Annotazioni:** `test.csv` di `osunlp/TravelPlanner`, revisione Hugging Face
  `c0edcef`, SHA-256 `841ad5d3…06ea`, in `build/travelplanner-test-c0edcef/`
  (ignorata da Git).
- **Evaluator:** `evaluation/eval.py` al commit `98f73a4` (SHA-256
  `8439d0f0…6040`), con `commonsense_constraint` e `hard_constraint` dello
  stesso runtime fissato `e52c87f` in `build/evaluator-env`. Gli hash sono
  verificati prima e dopo lo scoring; Python dell'ambiente evaluator,
  `datasets` 5.1.0.
- **Esecuzione:** `scripts/evaluate_glm308_official.py`, derivato da
  `evaluate_qwen308_official.py`; cambiano solo le sorgenti dei blocchi, i nomi
  degli export GLM e le etichette. `eval_score('test', …)` gira senza modifiche.
  L'unica sostituzione è `load_dataset`, che legge il CSV annotato locale. Rete
  bloccata.
- **Export valutati:** per ciascuno dei 16 export (sei condizioni iniziali e
  dieci bracci di repair) sono fuse sette parti disgiunte in un file da 1.000
  posizioni:
  - i blocchi 1–5;
  - il blocco 6, righe 1–16, dal rilancio `160ccb47`;
  - il blocco 6, righe 17–51, dal run `fa31f736`.

  Le righe 1–16 non avevano export, perché il run si era fermato: li ho
  rigenerati offline con la stessa `leaderboard_rows` degli analizzatori, senza
  la riga 420 parziale (`scripts/glm_offline/block6_combined/export_first16.py`).
- **Controlli:** la replica per istanza riproduce esattamente il Final Pass Rate
  ufficiale per ogni export. Gli esiti dei piani consegnati coincidono con il
  locale query per query.
- **Confronto con il locale:** `scripts/compare_glm308_local_official.py`
  (derivato da quello di Qwen).
- **Popolazione:** identica alle 308 query di Qwen, quindi i due modelli sono
  confrontabili query per query.

## Risultati sulle 308 query

Denominatore 308; metriche non ufficiali di sottoinsieme.

| Export | Consegnati | Commonsense macro | Hard macro | **Final Pass** | % | RECOVERED locale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B0 | 297 | 169 | 118 | **78** | 25,3 | 0 |
| D-fixed | 165 | 1 | 149 | **0** | 0,0 | 0 |
| D-chain | 244 | 241 | 209 | **209** | 67,9 | 210 |
| D-auto | 233 | 224 | 204 | **203** | 65,9 | 204 |
| D-fixed-nc | 140 | 1 | 33 | **0** | 0,0 | 0 |
| D-chain-nc | 185 | 148 | 34 | **34** | 11,0 | 34 |
| D-chain + R1 | 244 | 244 | 230 | **230** | 74,7 | 231 |
| D-chain + R2 | 244 | 244 | 237 | **237** | 76,9 | 238 |
| D-chain + R4 | 244 | 244 | 235 | **235** | 76,3 | 236 |
| D-chain + R5 | 244 | 244 | 236 | **236** | 76,6 | 237 |
| D-chain + globale | 244 | 240 | 213 | **211** | 68,5 | 210 |
| D-auto + R1 | 233 | 232 | 224 | **223** | 72,4 | 224 |
| D-auto + R2 | 233 | 233 | 225 | **225** | 73,1 | 226 |
| D-auto + R4 | 233 | 233 | 225 | **225** | 73,1 | 226 |
| D-auto + R5 | 233 | 232 | 222 | **221** | 71,8 | 222 |
| D-auto + globale | 233 | 226 | 206 | **205** | 66,6 | 205 |

Gli export di repair contengono il piano riparato per gli stati eleggibili e il
piano iniziale per gli altri: il loro Final Pass è l'esito complessivo sulla
query. Sull'intero test da 1.000 query il Final Pass Rate ufficiale è 0,237 per
D-chain + R2 e 0,078 per B0, con piani vuoti fuori dalle 308.

Micro rate sulle 308 query (2.464 controlli commonsense, 658 hard applicabili):
- D-chain + R5: commonsense 79,2%, hard 81,5%;
- D-auto + globale: 75,4% e 71,7%;
- B0: 90,7% e 60,6%.

Il micro commonsense dei bracci DAG è più basso di B0 solo perché i piani non
consegnati contano come falliti.

**Cosa resta dopo il repair.** Fra i piani consegnati i fallimenti residui sono
quasi solo di budget. Per D-chain + R2 restano 6 `valid_cost` e 1
`valid_cuisine`; per D-auto + R4, 4 e 4. La commonsense passa su tutti i 244
piani D-chain. Nella costruzione senza repair i fallimenti erano 31
`valid_cost` per D-chain e 18 per D-auto. Il repair selettivo li corregge quasi
tutti, il globale no: 27 restano in D-chain + globale.

**Il tetto è la consegna.** D-chain resta senza piano su 64 query: 52 sono
escluse dal prefisso conservativo prima della costruzione (37 per terminale
esplicito incompatibile con il ciclo chiuso del benchmark, 15 per
interpretazione incompleta) e 12 falliscono la costruzione. D-auto resta senza
piano su 75 query.

## Verificatore locale contro evaluator ufficiale

| Export | Locale RECOVERED e ufficiale PASS | Locale RECOVERED, ufficiale FAIL | Locale non RECOVERED, ufficiale PASS |
| --- | ---: | ---: | ---: |
| D-chain, D-auto e i bracci R1–R5 | Final Pass | **1** (query 371) | **0** |
| D-chain-nc, D-fixed, D-fixed-nc | uguali al Final Pass | 0 | 0 |
| D-chain + globale | 209 | 1 | 2 |
| D-auto + globale | 204 | 1 | 1 |
| B0 | 0 | 0 | 78 |

- **Un solo falso positivo, causato dall'estrazione.** La query 371 chiede
  cucina «native American and authentic Indian». L'LLM ha estratto solo
  `Indian` e il verificatore locale ha controllato un vincolo incompleto;
  l'ufficiale richiede anche `American` e boccia su `valid_cuisine`. Il
  verificatore ha applicato correttamente i vincoli che aveva; l'errore è a
  monte, nell'interpretazione della query. Lo stesso caso compare in ogni
  export D-chain e D-auto, perché tutti partono dalla stessa interpretazione.
- **Accordo sui piani DAG.** Sulla costruzione e sul repair selettivo i due
  giudizi coincidono sulle altre 307 query.
- **Discordanze nel verso opposto.** Riguardano solo i piani in formato intero.
  Dei 78 B0 promossi dall'ufficiale, 61 sono FAIL locali (59 solo per
  `activity`, 2 per `activity` più un altro controllo) e 17 non erano valutati.
  Anche i 3 globali promossi falliscono localmente solo su `activity`. È il
  limite noto del parser sul lookup delle liste di attrazioni nel formato
  intero, già visto con Qwen: gli zeri locali di B0 e del globale erano in parte
  artefatti di misura.

## Contrasti appaiati ufficiali (308 query, Final Pass)

| Contrasto | Vittorie | Sconfitte | Pareggi | p esatto |
| --- | ---: | ---: | ---: | ---: |
| D-auto R5 contro globale (primario) | 16 | 0 | 292 | 3,1·10⁻⁵ |
| D-chain R5 contro globale | 25 | 0 | 283 | 6,0·10⁻⁸ |
| D-chain R2 contro globale | 26 | 0 | 282 | 3,0·10⁻⁸ |
| D-auto R5 contro R4 | 0 | 4 | 304 | 0,125 |
| D-chain R5 contro R4 | 1 | 0 | 307 | 1,0 |
| D-chain R2 contro R5 | 1 | 0 | 307 | 1,0 |
| D-auto R2 contro R5 | 4 | 0 | 304 | 0,125 |
| D-chain R4 contro R1 | 6 | 1 | 301 | 0,125 |
| D-chain R5 contro costruzione | 27 | 0 | 281 | 1,5·10⁻⁸ |
| D-chain globale contro costruzione | 2 | 0 | 306 | 0,5 |
| D-chain contro D-fixed (costruzione) | 209 | 0 | 99 | 2·10⁻⁶³ |
| D-auto contro D-chain (costruzione) | 23 | 29 | 256 | 0,49 |
| D-chain contro B0 (costruzione) | 152 | 21 | 135 | 1·10⁻²⁵ |
| D-chain R5 contro B0 | 178 | 20 | 110 | 7·10⁻³³ |

## Conclusioni sulle 308 query GLM

1. **La pipeline DAG con contesto batte nettamente la generazione diretta.**
   D-chain vince 152 a 21 su B0 già nella costruzione e 178 a 20 con R5. Il
   vantaggio di B0 nei controlli commonsense dei soli piani consegnati non
   compensa i suoi fallimenti hard: 112 `valid_cost` su 297 piani.
2. **Il contesto fra nodi è decisivo.** D-chain supera D-fixed 209 a 0 e
   D-chain-nc 177 a 1 (contrasto locale, identico all'ufficiale salvo la query
   371). Le catene fisse non producono nessun piano valido, con e senza
   contesto.
3. **Il grafo generato dall'LLM non porta vantaggi.** D-auto contro D-chain fa
   23 a 29 (p = 0,49): nessun guadagno dimostrato, e consegna 11 piani in meno.
4. **Il repair selettivo funziona, il globale quasi per niente.** R5 contro il
   globale vince 16–0 su D-auto (primario) e 25–0 su D-chain. Il globale
   aggiunge appena 2 query alla costruzione su ciascun substrato.
5. **Fra i selettivi non emerge una graduatoria.** R2, R4 e R5 stanno entro
   due query su D-chain (235–237) ed entro quattro su D-auto (221–225). R1 è
   ultimo su D-chain (230). Nessun contrasto fra selettivi è significativo.
6. **Le metriche locali erano affidabili sui piani DAG.** Un solo falso
   positivo, dovuto all'estrazione. Per B0 e per il globale il locale è più
   severo dell'ufficiale, per il limite del parser.

## Confronto con Qwen sulle stesse 308 query

| Export | Qwen consegnati | Qwen Final Pass | GLM consegnati | GLM Final Pass |
| --- | ---: | ---: | ---: | ---: |
| B0 | 305 | 68 (22,1%) | 297 | 78 (25,3%) |
| D-chain | 267 | 196 (63,6%) | 244 | 209 (67,9%) |
| D-auto | 263 | 193 (62,7%) | 233 | 203 (65,9%) |
| D-chain-nc | 227 | 2 (0,6%) | 185 | 34 (11,0%) |
| D-chain + R2 | 267 | 248 (80,5%) | 244 | 237 (76,9%) |
| D-chain + R5 | 267 | 252 (81,8%) | 244 | 236 (76,6%) |
| D-auto + R5 | 263 | 243 (78,9%) | 233 | 221 (71,8%) |
| D-chain + globale | 267 | 203 (65,9%) | 244 | 211 (68,5%) |
| D-auto + globale | 263 | 199 (64,6%) | 233 | 205 (66,6%) |

- **GLM costruisce meglio, Qwen consegna di più.** Senza repair GLM passa su più
  query (209 contro 196 in D-chain), e i suoi piani consegnati sono più spesso
  corretti (86% contro 73%). Consegna però 23 piani in meno.
- **Con il repair selettivo Qwen recupera il distacco e supera GLM** (252
  contro 236–237). I piani di Qwen falliscono soprattutto sul budget, che il
  repair corregge. Quelli di GLM sono già corretti, ma ne mancano di più:
  conta il tetto di consegna.
- **Le conclusioni metodologiche sono le stesse per i due modelli.** Il
  contesto è il fattore dominante e il grafo LLM non batte la catena fissa. Il
  repair selettivo supera il globale. Il verificatore locale è affidabile sui
  piani DAG e troppo severo sul formato intero.
- **Il confronto è descrittivo.** I due modelli hanno avuto la stessa pipeline,
  ma su GLM è stata applicata la regola scoped ai `segments` e le scadenze
  lunghe di trasporto. Non è un confronto controllato fra modelli.

## Limiti

- **Post-test.** È sviluppo condotto dopo aver visto il test: le 308 query non
  sono più evidenza held-out indipendente.
- **Blocco 6 composito.** Le righe 1–16 vengono da un run poi fermato. Il
  protocollo è identico, ma l'esecuzione è avvenuta in due run diversi.
- **Un solo campione per query.** Temperatura 0, nessuna replica.
- **Il prefisso conservativo esclude il 16,9% delle query.** È il primo collo
  di bottiglia, fissato prima del test e non modificato.

## Artefatti

- **Risultati ufficiali:** `results/evaluation/glm308_official_20261121/`, che
  contiene `official-evaluation.json`, 16 `*.instances.json`,
  `merged-exports/` e `local-vs-official.json`. Locale, ignorato da Git perché
  contiene le query del test.
- **Metriche:** `docs/reports/glm308_official_evaluation_20261121.metrics.json`.
- **Script:** `scripts/evaluate_glm308_official.py` (ambiente evaluator),
  `scripts/compare_glm308_local_official.py`,
  `scripts/glm_offline/block6_combined/export_first16.py`.
- **Report collegati:** [blocco 6 e cumulativo 1–6](glm_scoped_block6_20261121.md),
  [blocco 5](glm_scoped_block5_20261121.md).
