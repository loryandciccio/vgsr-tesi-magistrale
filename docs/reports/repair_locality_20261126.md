# Località degli errori: perché la riparazione selettiva vince su TravelPlanner e perde su Trip

**Analisi del 26 novembre 2026, offline, sulle run già salvate. Nessuna chiamata a modelli.**

- **Script:** `scripts/analyze_repair_locality.py`.
- **Numeri completi:** `docs/reports/repair_locality_20261126.metrics.json`, con soli aggregati e nessun identificativo di record.
- **Dati letti:**
  - **TravelPlanner:** i tre blocchi Qwen 308 (`results/rq0/final_test/<sha>`), condizioni D-chain e D-auto, bracci R4 e R5 contro global.
  - **Trip:** le run kernel v1.1, v1.3 e v1.4 (`trip/results/kernel_v1_live_np_trip_v1_*`), varianti main e A_greedy, bracci R4-P0 e R5-P1 contro Global.

La domanda viene dalla riunione con il professore: misurare la differenza tra i due benchmark e spiegarla.

## In breve

1. **Non conta quanto è grande la parte riparata.** Su TravelPlanner la riparazione selettiva rigenera spesso gran parte del piano, eppure funziona.
2. **Conta cosa succede a ogni round.**
   - Su TravelPlanner un round selettivo viene accettato nel 61% dei casi e aumenta gli errori solo nell'1,4%.
   - Su Trip viene accettato nel 30% dei casi, aumenta gli errori nel 7,2% e nel 58% non cambia il numero di errori.
3. **Su Trip la causa sta prima del sintomo.** In più di metà delle riparazioni globali riuscite (37 su 68), il piano corretto cambia una tappa *precedente* alla prima tappa in cui il kernel vede l'errore. La riparazione selettiva lavora su ciò che il vincolo fallito ha letto, quindi sul sintomo, e quasi mai risale alla causa: 1 sola volta su 16 successi.

La definizione giusta di "errore locale" quindi non è "piccolo". È questa: **le caselle lette dal vincolo fallito contengono anche la causa dell'errore.** Su TravelPlanner è quasi sempre vero: il budget sforato si corregge cambiando proprio i nodi che il controllo del budget legge. Su Trip spesso no: una finestra evento mancata alla tappa 6 dipende dall'ordine delle tappe 1–5.

## 1. Esito per episodio

Gli episodi considerati sono quelli in cui S0 non è valido e la riparazione parte.

| | Episodi | Selettiva valida | Global valido |
|---|---|---|---|
| TravelPlanner, D-chain, R4 | 71 | 55 (77%) | 1 (1%) |
| TravelPlanner, D-chain, R5 | 71 | 56 (79%) | 1 (1%) |
| Trip, tutte le run (righe R4 + R5) | 562 righe su 281 episodi | 16 righe (3%) | 68 episodi su 281 (24%) |

**Esiti di TravelPlanner.** Sono quelli del verificatore operativo sui 71 episodi D-chain riparabili, non gli score ufficiali sulle 308 query. Lo score ufficiale (252 contro 203) conta anche le query che non arrivano a questo insieme. La direzione è la stessa: la selettiva vince nettamente.

## 2. Quanta parte del piano riscrive il primo round selettivo

La frazione è calcolata così:
- **TravelPlanner:** nodi rigenerati diviso nodi del piano (28 per un viaggio di 3 giorni);
- **Trip:** caselle invalidate diviso caselle del piano (6 per tappa).

| | Mediana | Media |
|---|---|---|
| TravelPlanner, D-chain, R4 | 82% | 82% |
| TravelPlanner, D-chain, R5 | 68% | 52% |
| TravelPlanner, D-auto, R5 | 36% | 41% |
| Trip, tutte le run | 50% | 55% |
| Trip v1.4, A_greedy, R5-P1 | 35% | 36% |

Su TravelPlanner R4 rigenera sempre gli stessi 23 nodi su 28 (minimo = massimo = 82%). In pratica riscrive quasi tutto il piano, ma nodo per nodo e con il contesto: è proprio questo che lo distingue dal global, che riscrive il piano in un colpo solo. R4 ripara comunque il 77% degli episodi. Su Trip R5-P1 riscrive circa un terzo del piano e ripara quasi niente. Anche dentro Trip, il successo non cresce al diminuire della frazione: nella fascia 0–25% ci sono 0 successi su 74.

La grandezza della chiusura quindi **non** spiega la differenza. L'ipotesi iniziale ("in Trip la chiusura è quasi tutto il viaggio") è sbagliata così com'era formulata. La correggo con i punti 3 e 4.

## 3. Cosa fa ogni round selettivo

| | Round | Accettati | Errori in calo | Errori invariati | Errori in aumento |
|---|---|---|---|---|---|
| TravelPlanner (R4+R5, D-chain e D-auto) | 562 | 345 (61%) | 262 (47%) | 292 (52%) | 8 (1,4%) |
| Trip R4-P0 | 1.314 | 433 (33%) | 499 (38%) | 729 (55%) | 86 (6,5%) |
| Trip R5-P1 | 1.756 | 474 (27%) | 568 (32%) | 1.052 (60%) | 136 (7,7%) |

Su Trip i round in cui gli errori aumentano sono circa cinque volte più frequenti. Più della metà dei round non cambia il numero di errori: l'LLM riceve il feedback e propone un'altra città, ma il vincolo resta violato, perché con il resto del piano fisso nessuna scelta in quella tappa può soddisfarlo.

TravelPlanner non è privo di effetti collaterali: in 82 round su 562 un controllo passa da PASS a FAIL, per esempio il budget. Nel totale però quasi mai il numero di errori sale.

## 4. Dove cambia il piano quando la riparazione riesce (solo Trip)

Per ogni riparazione riuscita confronto l'ordine delle città del piano finale con quello di S0, letto dalle esportazioni congelate. Guardo in quale tappa compare la prima differenza rispetto alla prima tappa in cui il kernel trova un FAIL.

| Riparazioni riuscite (condizioni guards e chain) | Cambia prima della tappa fallita | Cambia dalla tappa fallita in poi |
|---|---|---|
| Global | 37 (54%) | 31 |
| R4-P0 | 1 | 8 |
| R5-P1 | 0 | 7 |

Global riesce soprattutto perché può cambiare **l'inizio** del viaggio. La selettiva parte dalle decisioni lette dal vincolo fallito, che in Trip sono quelle della tappa in cui l'errore si manifesta, e il prefisso resta fisso. Le mosse aggiunte nella v1.4 cercavano proprio di allargare l'area riparata: F1 scambia due tappe, F2 rifà il suffisso. Restano però a valle del sintomo, e questo spiega perché hanno aiutato poco.

## 5. Cosa dire nella tesi

- **Conclusione:** la riparazione selettiva conviene quando il vincolo fallito legge le decisioni che causano l'errore (TravelPlanner: budget, alloggio, pasti). Non conviene quando l'errore si manifesta lontano dalla sua causa, per esempio dopo una catena di date cumulative (Trip: finestre evento, giorni totali, voli consecutivi).
- **Non è** una questione di quanto si riscrive. Su TravelPlanner la selettiva riscrive anche l'80% del piano e funziona.
- **Parte del vantaggio su TravelPlanner viene dal modo di rigenerare.** Il global riscrive il piano in un colpo solo e perde la struttura nodo per nodo; R4 riscrive quasi tutto, ma un nodo alla volta e con il contesto. Su Trip questo vantaggio non c'è: la decisione di ogni tappa è una sola città, e una riscrittura in blocco della lista è facile per l'LLM.
- **Future work suggerito dai dati:**
  - una colpa che risalga alla causa, non al sintomo, seguendo le dipendenze dei valori calcolati fino alle decisioni che li determinano (per esempio da `start[6]` a tutte le città precedenti);
  - oppure scegliere tra selettiva e globale in base alla struttura dei vincoli, che è leggibile dalla spec prima di partire.

## Limiti

- Le unità non sono identiche. I nodi di TravelPlanner sono grossi (un nodo può essere tutti i pasti di un giorno); le caselle di Trip sono piccole, comprese quelle calcolate. Le frazioni del punto 2 si confrontano solo come ordine di grandezza.
- Gli esiti di TravelPlanner sono del verificatore operativo, non dell'evaluator ufficiale.
- Su Trip i successi selettivi sono pochi (16), quindi il punto 4 per la selettiva è descrittivo.
- A_greedy è volutamente debole. Molti episodi di Trip vengono da lì.
- È un'analisi post hoc su run già osservate: spiega i risultati, non è un test preregistrato.
- Il punto 4 confronta solo l'ordine delle città. Una differenza prima della tappa fallita mostra che la riparazione ha toccato il prefisso, non che fosse l'unica correzione possibile.
