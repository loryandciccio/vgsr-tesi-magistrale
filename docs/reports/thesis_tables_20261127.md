# Tabelle per la tesi: costo e successo della riparazione, Trip aggregato, costo della struttura, affidabilità del verificatore

**Analisi del 27 novembre 2026, offline, sulle run già salvate. Nessuna chiamata a modelli, nessun uso dell'evaluator ufficiale.**

Sono le analisi A1, A3, A6 e A7, fissate il 27/11.

**File:**
- Script: `scripts/analyze_thesis_tables.py`, che scrive `thesis_tables_20261127.metrics.json` (solo aggregati, nessun testo o identificativo di record).
- Figura: `scripts/plot_repair_curves.py`, che legge solo quel JSON e scrive `figures/repair_curves_20261127.png`.

Entrambi danno lo stesso output a ogni esecuzione.

**Definizioni:**
- **Successo su Trip:** `kernel_pass` dello stato finale ed esportazione rileggibile, come nei report delle run.
- **Stato finale quando S0 è già valido:** è S0, perché la riparazione non parte.
- **Successo su TravelPlanner:** in A1 è il verificatore operativo, perché è l'unico disponibile round per round. In A6 è lo score ufficiale già pubblicato.

Tutti i conteggi di Trip coincidono con le tabelle dei report v1.1, v1.3 e v1.4.

## In breve

1. **La figura che riassume la tesi (A1).**
   - Su TravelPlanner la riparazione selettiva salva il 60% degli episodi entro 3 chiamate e il 79% entro 12. La globale ne salva l'1% per il verificatore locale (10% per l'evaluator ufficiale).
   - Su Trip è il contrario. La globale salva il 20% alla prima chiamata e si ferma al 31%. La selettiva resta all'1% anche dopo 48 chiamate.
2. **Costo per piano salvato dalla riparazione (A1).**
   - TravelPlanner: selettiva circa 6 chiamate, globale circa 60.
   - Trip: globale circa 6 chiamate, selettiva circa 570.
   - Il vincitore costa lo stesso nei due benchmark. Il perdente costa da 10 a 100 volte di più.
3. **Con 120 record Trip le conclusioni diventano nette (A3).**
   - Struttura contro LLM da solo: 51 record risolti solo dalla struttura contro 3 solo dall'LLM, p ≈ 3·10⁻¹².
   - Globale contro selettiva su A_greedy: 29–0 e 30–0, p ≈ 10⁻⁹.
   - In nessun record la selettiva salva un piano che la globale non salva. Su TravelPlanner il contrasto primario operativo era 50–0 nella direzione opposta.
4. **La struttura costa di più per query ma è conveniente (A6).**
   - TravelPlanner: 7 chiamate a query contro 1 dell'LLM da solo, ma 196 piani validi contro 68. Con R5 servono 9,9 chiamate per piano valido; con la sola globale 12,7.
   - Trip: la struttura costa 3–4 volte le chiamate di B0 per piano valido. Il costo vero di main sono i viaggi lunghi.
5. **Il verificatore non dà mai un via libera sbagliato sui piani della pipeline Qwen (A7).**
   - Ogni disaccordo con l'evaluator ufficiale va nella direzione prudente: il verificatore dice FAIL dove l'evaluator dice PASS.
   - L'unico falso via libera (GLM, 1 query) nasce da un errore di estrazione, non del verificatore.
   - Su Trip il kernel non ha mai rifiutato un piano che l'evaluator accettava.

## A1. Piani salvati in funzione delle chiamate spese



**Percentuale di episodi da riparare salvati entro N chiamate di riparazione:**

| N chiamate | 1 | 2 | 3 | 4 | 6 | 8 | 12 | 24 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **TP D-chain, R5** (71) | 17% | 20% | 61% | 70% | 72% | 73% | **79%** | 79% |
| TP D-chain, R4 (71) | 0 | 0 | 0 | 0 | 59% | 59% | 77% | 77% |
| TP D-chain, R1 (71) | 0 | 0 | 38% | 38% | 62% | 69% | 75% | 75% |
| TP D-chain, globale (71) | 0 | 1% | 1% | 1% | 1% | 1% | 1% | 1% |
| **Trip A_greedy guards, Global** (101) | 20% | 29% | 30% | **31%** | 31% | 31% | 31% | 31% |
| Trip A_greedy guards, R4-P0 (101) | 0 | 0 | 0 | 0 | 2% | 2% | 2% | 2% |
| Trip A_greedy guards, R5-P1 (101) | 0 | 0 | 0 | 0 | 1% | 1% | 1% | 1% |
| Trip A_greedy chain, Global (101) | 20% | 28% | 29% | 29% | 29% | 29% | 29% | 29% |
| Trip A_greedy chain, R4-P0 / R5-P1 (101) | 0 / 0 | 0 / 4% | 4% | 4% | 4% | 4% | 6% | 6% |
| Trip main guards, Global (25) | 8% | 8% | 8% | 8% | 8% | 8% | 8% | 8% |
| Trip main guards, R4-P0 / R5-P1 (25) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Trip = v1.3 + v1.4 insieme. Fra parentesi gli episodi con S0 non valido.

**Chiamate spese in totale per ogni piano salvato:**

| | Selettiva | Globale |
|---|---:|---:|
| TP D-chain | R5 6,3 · R4 9,7 · R1 7,8 | 422 chiamate per 1 salvato (60 per salvato con i 7 dell'evaluator ufficiale) |
| TP D-auto | R5 6,8 · R4 10,2 · R1 7,0 | 420 chiamate, 0 salvati per il verificatore locale |
| Trip A_greedy guards (v1.3 + v1.4) | R4-P0 571 · R5-P1 1.147 | **6,1** |
| Trip A_greedy chain (v1.3 + v1.4) | R4-P0 187 · R5-P1 187 | **6,4** |
| Trip main guards (v1.3 + v1.4) | 300 chiamate, 0 salvati | 26 |

**Commento.**
- **Le due curve sono quasi speculari.** Nel benchmark in cui vince, ogni metodo salva quasi tutto quello che salverà entro le prime 3–4 chiamate (TP R5: 50 dei 56 salvataggi entro 4; Trip Global: 31 su 31 entro 4). Dopo, la curva è piatta. Il perdente invece spende tutto il budget senza risultato.
- **Una forma regolare.** Quando un metodo è adatto alla struttura dell'errore, funziona subito. Quando non lo è, più chiamate non aiutano. Su Trip, R4/R5 su main finiscono il budget in tutti gli episodi (`call_budget_exhausted`): non è un problema di budget piccolo.
- **R4 e R2 su TravelPlanner partono da 6 chiamate.** Il primo round rigenera insieme molti nodi (23 su 28 per R4, vedi `repair_locality_20261126.md`). R5 e R1 invece possono riuscire già alla prima o terza chiamata.
- **Limite su TravelPlanner.** Il globale è misurato con il verificatore operativo, che sui piani del globale è prudente: 6 casi FAIL contro PASS dell'evaluator ufficiale (vedi A7). Anche con i 7 salvati ufficiali il globale resta al 10%, lontano dal 79% di R5.

## A3. Trip v1.3 + v1.4 insieme (120 record)

**Si possono unire.** I due protocolli congelati hanno la stessa spec (hash `04e747bb…`), gli stessi budget e la stessa pipeline di costruzione. Cambiano solo le mosse di riparazione F1/F2, accese nella v1.4. I record di test sono disgiunti: lo split della v1.4 esclude quelli della v1.3. Per S0 e Global l'unione è quindi omogenea. Per R4/R5 unisce due configurazioni vicine ma non identiche.

**Piani validi su 120, con intervallo di Wilson al 95%:**

| Variante / condizione | S0 | Global | R4-P0 | R5-P1 |
|---|---|---|---|---|
| B0 (main / direct) | 47 (39%, 31–48) | 53 (44%, 36–53) | n/a | n/a |
| main / guards | 95 (79%, 71–86) | 97 (81%, 73–87) | 95 (79%) | 95 (79%) |
| main / chain | 95 (79%, 71–86) | 97 (81%, 73–87) | 95 (79%) | 95 (79%) |
| A_greedy / guards | 19 (16%, 10–23) | **50 (42%, 33–51)** | 21 (18%, 12–25) | 20 (17%, 11–24) |
| A_greedy / chain | 19 (16%, 10–23) | **48 (40%, 32–49)** | 25 (21%, 15–29) | 25 (21%, 15–29) |
| S_search (senza LLM) | 120 (100%, 97–100) | — | — | — |

**Confronti appaiati per record** (test dei segni esatto a due code sui discordanti):

| Confronto | Entrambi | Solo il primo | Solo il secondo | Nessuno | p |
|---|---:|---:|---:|---:|---:|
| B0 S0 contro main guards S0 | 44 | 3 | **51** | 22 | 2,9·10⁻¹² |
| B0 contro main guards Global | 46 | 1 | **51** | 22 | 2,4·10⁻¹⁴ |
| B0 + Global contro main guards + Global | 51 | 2 | **46** | 21 | 8,4·10⁻¹² |
| main guards: Global contro R4-P0 (e R5-P1) | 95 | 2 | 0 | 23 | 0,5 |
| A_greedy guards: Global contro R4-P0 | 21 | **29** | 0 | 70 | 3,7·10⁻⁹ |
| A_greedy guards: Global contro R5-P1 | 20 | **30** | 0 | 70 | 1,9·10⁻⁹ |
| A_greedy chain: Global contro R4-P0 (e R5-P1) | 25 | **23** | 0 | 72 | 2,4·10⁻⁷ |
| main guards contro main chain, S0 | 95 | 0 | 0 | 25 | 1 |
| main guards S0 contro S_search S0 | 95 | 0 | **25** | 0 | 6,0·10⁻⁸ |

**Commento.**
- **La struttura contro l'LLM da solo** passa da 39% a 79%. Gli intervalli non si toccano.
- **La riparazione globale non chiude il divario dell'LLM da solo:** B0 + Global arriva al 44%.
- **Globale contro selettiva** su S0 debole: 29–0, 30–0, 23–0. **In nessun record la selettiva salva un piano che la globale non salva.**
  - È lo specchio esatto di TravelPlanner, dove il contrasto primario operativo selettiva contro globale era 50–0–20 (`revisione_complessiva_vgsr_20261124.md`).
  - In ogni benchmark il metodo che vince domina l'altro record per record, non solo in media.
- **Su main** (S0 forte) la differenza Global–selettiva è 2–0: troppo piccola per un test. La riparazione conta poco quando la costruzione è buona.
- **Guards e chain** danno gli stessi risultati su tutti i 120 record. Il grafo derivato dai vincoli non cambia nulla rispetto alla catena: è coerente con TravelPlanner (D-auto ≈ D-chain).
- **S_search** risolve i 25 record che main non risolve. Il limite di main è il budget di chiamate, non la difficoltà dei vincoli.

## A6. Quanto costa la struttura

### TravelPlanner, Qwen, 308 query (piani validi: score ufficiale)

| Configurazione | Chiamate totali | Per query | Piani validi | Chiamate per piano valido | HTTP (ore) |
|---|---:|---:|---:|---:|---:|
| B0 (LLM da solo) | 308 | 1,0 | 68 | 4,5 | 0,6 |
| D-chain | 2.148 | 7,0 | 196 | 11,0 | 3,2 |
| D-chain + R5 | 2.499 | 8,1 | **252** | **9,9** | 3,8 |
| D-chain + globale | 2.570 | 8,3 | 203 | 12,7 | 4,8 |
| D-auto | 2.594 | 8,4 | 193 | 13,4 | 5,0 |
| D-auto + R5 | 2.932 | 9,5 | 243 | 12,1 | 5,7 |

Costo marginale della riparazione su D-chain:
- **R5:** +351 chiamate per +56 piani, cioè 6,3 per piano in più, e +0,6 ore di HTTP;
- **globale:** +422 chiamate per +7 piani, cioè 60 per piano in più, e +1,6 ore.

### Trip, 60 record per run (piani validi: kernel)

Chiamate di costruzione più estrazione (60 per run). Unità di input: campi del server, non token verificati.

| Run | Configurazione | Chiamate | Piani validi | Chiamate per piano valido | Unità di input (milioni) |
|---|---|---:|---:|---:|---:|
| v1.3 | B0 (direct) | 120 | 28 | 4,3 | 0,32 |
| v1.3 | main guards | 647 | 50 | 12,9 | 1,54 |
| v1.3 | main guards + Global | 669 | 51 | 13,1 | — |
| v1.3 | main guards + R5-P1 | 767 | 50 | 15,3 | — |
| v1.3 | S_search | 60 | 60 | 1,0 | 0,09 |
| v1.4 | B0 (direct) | 120 | 19 | 6,3 | 0,36 |
| v1.4 | main guards | 880 | 45 | 19,6 | 2,21 |
| v1.4 | main guards + Global | 910 | 46 | 19,8 | — |
| v1.4 | main guards + R5-P1 | 1.060 | 45 | 23,6 | — |
| v1.4 | A_greedy guards | 330 | 12 | 27,5 | 0,72 |
| v1.4 | A_greedy guards + Global | 423 | 27 | 15,7 | — |
| v1.4 | A_greedy guards + R5-P1 | 898 | 13 | 69,1 | — |
| v1.4 | S_search | 60 | 60 | 1,0 | 0,10 |

**Commento.**
- **TravelPlanner.** La struttura moltiplica per 7 le chiamate a query e per 2,4 quelle per piano valido. In cambio quasi quadruplica i piani validi (68 → 252). La riparazione selettiva **abbassa** il costo per piano valido (11,0 → 9,9). La globale lo alza (→ 12,7).
- **Trip.** main costa 3–4 volte le chiamate di B0 per piano valido. La v1.4, con più viaggi lunghi, costa più della v1.3 (19,6 contro 12,9): la ricerca con backtracking spende di più proprio dove fallisce. Qui la riparazione globale è quasi gratis (+30 chiamate su 880), la selettiva no (+180 per 0 piani).
- **S_search** risolve tutto con la sola chiamata di estrazione. È il riferimento che mostra il limite: su Trip, una volta estratti i dati, il lavoro di pianificazione non richiede l'LLM. Su TravelPlanner un riferimento simile non esiste: la ricerca deterministica non conosce le preferenze implicite della richiesta.
- **Token.** Su TravelPlanner la selettiva rimanda il contesto e consuma più input (`qwen308_pooled_20261120.md`: +16.611 token di input in media per stato, ma −4.235 di output). Senza un prezzo per token non si può dire se costi di più in denaro. In chiamate e tempo costa meno.

## A7. Affidabilità del verificatore

| | Piani controllati | Accordo con l'evaluator ufficiale | Falsi via libera (verificatore PASS, ufficiale FAIL) | Falsi rifiuti (verificatore FAIL, ufficiale PASS) |
|---|---|---|---:|---:|
| TP Qwen, costruzione DAG e riparazione selettiva (10 export) | 308 per export | **100%** | 0 | 0 |
| TP Qwen, globale (D-chain e D-auto) | 308 per export | 98,1% | 0 | 6 |
| TP Qwen, B0 | 308 | 77,9% | 0 | 56 (limiti noti del parser sul formato in una chiamata) |
| TP GLM, costruzione DAG e selettiva | 308 per export | 99,7% | 1 (stessa query in ogni export) | 0 |
| TP GLM, globale | 308 per export | 99,0–99,4% | 1 | 1–2 altri disaccordi (direzione non registrata nel file) |
| TP GLM, B0 | 308 | 74,7% | — | 78 disaccordi |
| Trip, soluzioni gold | 1.600 | 100% | 0 | 0 |
| Trip v1.1, piani delle run | 30 per braccio | 1 disaccordo (S_search) | 0 | 1 piano valido diverso dal gold |
| Trip v1.3, piani delle run | 60 per riga | 100% | 0 | 0 |
| Trip v1.4, piani delle run | 60 per riga | 1 disaccordo su main, 3 su S_search | 0 | 4 piani validi diversi dal gold |

**Fonti:**
- TravelPlanner: calcolato dallo script sui file `qwen308_official_evaluation_20261120.metrics.json` e `glm308_official_evaluation_20261121.metrics.json`.
- Trip: i report delle run (sezioni "exact match") e `generalization/docs/kernel_invariants.md` per i 1.600 gold.

**Su Trip l'evaluator è l'exact match.** Un piano valido diverso dal gold risulta "sbagliato" per l'evaluator ma corretto per il kernel. Quei casi sono stati controllati a mano sul prompt.

**Commento.**
- **Il verificatore sbaglia solo per prudenza.** Su tutti i piani prodotti dalla pipeline Qwen, in TravelPlanner e in Trip, non c'è nessun falso via libera. È la proprietà che conta per la riparazione: un falso via libera fermerebbe la riparazione su un piano sbagliato.
- **L'unico falso via libera** (GLM, una query) nasce dall'estrazione: il modello ha perso un tipo di cucina richiesto, e il verificatore ha controllato correttamente un vincolo incompleto. È la stessa debolezza della sezione 3.5 del documento di stato: dopo la struttura, l'errore che resta su TravelPlanner è la lettura della richiesta.
- **I disaccordi su B0 e sul globale di TravelPlanner** vengono dal formato: il parser del verificatore operativo legge male alcuni piani scritti in una sola chiamata. Per questo la tesi usa lo score ufficiale per i numeri finali e il verificatore solo come segnale di riparazione.

## Limiti

- Tutte le analisi sono post hoc su run già osservate, con Qwen a temperatura 0 e una sola esecuzione per record: niente varianza tra ripetizioni.
- In A1 su TravelPlanner il successo è del verificatore operativo. Per il globale sottostima i salvati (1 contro 7 ufficiali).
- In A1 su Trip, per un piano salvato, le chiamate contate sono quelle totali del braccio, che si ferma al primo piano valido.
- Le chiamate di Trip e TravelPlanner non hanno lo stesso peso: un nodo di TravelPlanner chiede molto più testo in uscita di una città di Trip. I confronti tra benchmark vanno letti come ordini di grandezza.
- L'unione v1.3 + v1.4 per R4/R5 unisce due configurazioni (con e senza F1/F2). Le conclusioni non cambiano guardando le run separate (report v1.3 e v1.4).
