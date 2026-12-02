# Categorie dei fallimenti: TravelPlanner e Trip

**Analisi del 26 novembre 2026, offline, sulle run già salvate. Nessuna chiamata a modelli.**

Lo script è `scripts/analyze_failure_categories.py`. Gli aggregati completi sono in `docs/reports/failure_categories_20261126.metrics.json`, senza testo né identificativi dei record.

La domanda viene dalla riunione con il professore: analizzare anche i casi in cui l'output non è ideale, organizzando gli errori per categoria.

**Fonti dei dati:**
- **TravelPlanner:** i tre blocchi Qwen sulle 308 query, con gli esiti del verificatore operativo.
- **Trip:** le run kernel v1.1, v1.3 e v1.4, con gli esiti del kernel.

Un episodio fallito può rientrare in più famiglie di vincoli, quindi le colonne non si sommano.

## In breve

1. **Dopo la struttura, gli errori rimasti sono di tipo diverso nei due benchmark.**
   - **TravelPlanner:** quasi tre errori su quattro nascono a monte, nella lettura della richiesta (41 query su 56 perse). Il resto è budget (14).
   - **Trip:** la lettura non sbaglia mai (0 estrazioni fallite). Tutti i fallimenti di main sono **piani incompleti** su viaggi da 8 o più città: la ricerca finisce il budget di chiamate prima di riempire le tappe.
2. **L'LLM da solo sbaglia soprattutto le date.** Su Trip, nei piani scritti in una sola chiamata, il vincolo violato più spesso è la finestra dell'evento: 34 fallimenti su 41 nella v1.4 e 28 su 32 nella v1.3. Segue il volo diretto mancante. La struttura toglie questi errori perché le date le calcola il codice e i voli sono candidati vincolanti.
3. **Dopo la riparazione globale resta soprattutto la finestra dell'evento.** È il vincolo che dipende da tutte le tappe precedenti. È coerente con l'analisi della località (`repair_locality_20261126.md`): la causa sta prima del sintomo.
4. **La lunghezza del viaggio pesa molto su Trip.** Nella v1.4 B0 fallisce l'89% dei viaggi da 8 o più città e il 38% di quelli da 3–5 città. Main fallisce solo sui viaggi da 8 o più città, il 54% di quei viaggi.

## 1. TravelPlanner: dove si ferma ogni query (Qwen, D-chain + R5)

| Esito | Query |
|---|---|
| Valida già a S0 | 196 |
| Riparata da R5 | 56 |
| **Non consegnata** (problema a monte) | **41** |
| Riparazione R5 non riuscita | 15 |
| **Totale** | 308 (252 valide) |

**Le 41 query non consegnate:**
- **28:** l'LLM legge la meta come viaggio di sola andata, mentre il benchmark prevede il ritorno alla città di partenza (ciclo chiuso);
- **8:** l'interpretazione della richiesta è incompleta;
- **3:** risposta del modello non valida;
- **2:** segmenti del viaggio non utilizzabili.

**Le 15 riparazioni non riuscite:**
- **14 per budget** e 1 per un requisito;
- tutte si fermano perché le chiamate rimaste non bastano per un nuovo candidato.

**Errori di S0 su D-chain, sui 71 episodi che passano alla riparazione:**
- alloggio assente o non valido (`present_accommodation`): 42;
- budget: 29;
- altri: 3.

R5 ripara quasi tutti i problemi di alloggio. Resta il budget, che è un vincolo sull'intero piano.

**Confronto con GLM**, dal report del 21 novembre: GLM perde più query a monte di Qwen. Legge più spesso l'arrivo come sola andata (37 contro 28), e il controllo di ancoraggio respinge 13 sue interpretazioni corrette (3 per Qwen). Anche lì il collo di bottiglia è la lettura della richiesta.

## 2. Trip: vincoli violati per condizione

### v1.4 (60 record: 28 da 8 o più città, 11 da 6–7, 21 da 3–5)

| | Valide a S0 | Vincoli violati a S0 | Valide dopo Global | Vincoli ancora violati dopo Global |
|---|---|---|---|---|
| B0 (direct) | 19 | finestra evento 34, volo diretto 26, città non in lista 3, città ripetuta 2, giorni totali 1 | 23 | finestra evento 32, volo diretto 19 |
| main guards | 45 | città non in lista 15, volo diretto 15 (**tappe vuote**) | 46 | finestra evento 14, volo diretto 9 |
| A_greedy guards | 12 | volo diretto 48, città non in lista 45, finestra evento 17 | 27 | finestra evento 27, volo diretto 20 |

### v1.3 (60 record: 19 da 8 o più città, 12 da 6–7, 29 da 3–5)

| | Valide a S0 | Vincoli violati a S0 | Valide dopo Global | Vincoli ancora violati dopo Global |
|---|---|---|---|---|
| B0 (direct) | 28 | finestra evento 28, volo diretto 23, città non in lista 3, città ripetuta 1, giorni totali 1 | 30 | finestra evento 27, volo diretto 18 |
| main guards | 50 | città non in lista 10, volo diretto 10 (**tappe vuote**) | 51 | finestra evento 8, volo diretto 4 |
| A_greedy guards | 7 | volo diretto 50, città non in lista 42, finestra evento 20 | 23 | finestra evento 33, volo diretto 25 |

La condizione chain dà quasi esattamente gli stessi numeri di guards, ed è nel file JSON. Nella v1.1 main ha solo 2 fallimenti, tutti e due per budget esaurito.

**Come leggere i fallimenti di main.** Quando la ricerca con backtracking non trova una città per una tappa, la tappa resta vuota. Il kernel allora segnala "città non in lista" e "nessun volo diretto" su quella tappa. Non sono città sbagliate scelte dall'LLM, sono **piani incompleti**:
- v1.4: 12 per budget di 40 chiamate esaurito, 3 senza alternative;
- v1.3: 6 per budget esaurito, 4 senza alternative.

**Come leggere A_greedy.** I candidati sono solo consigliati, quindi l'LLM sceglie spesso città senza volo diretto dalla precedente, o fuori dalla lista. È il tipo di errore che i candidati vincolanti di main eliminano.

## 3. Trip: fallimenti per lunghezza del viaggio

Fallimenti a S0 sul totale dei record di quella lunghezza.

| | 3–5 città | 6–7 città | 8+ città |
|---|---|---|---|
| v1.4 B0 | 8/21 (38%) | 8/11 (73%) | 25/28 (89%) |
| v1.4 main | 0/21 | 0/11 | 15/28 (54%) |
| v1.3 B0 | 7/29 (24%) | 7/12 (58%) | 18/19 (95%) |
| v1.3 main | 2/29 (7%) | 1/12 (8%) | 7/19 (37%) |

La struttura risolve quasi tutti i viaggi corti e medi. Sui viaggi lunghi dimezza gli errori dell'LLM da solo, ma lo spazio di ricerca cresce più del budget di chiamate. Per questo in Meeting il budget di main era stato portato a 80. S_search, la ricerca senza LLM, li risolve tutti: il problema è il numero di chiamate, non la difficoltà dei vincoli.

## 4. Cosa dire nella tesi

- **Prima della struttura** l'LLM sbaglia in tutti e due i benchmark i calcoli e i vincoli che legano parti lontane del piano: date cumulative ed eventi su Trip, budget su TravelPlanner. La struttura li sposta nel codice, nelle date calcolate e nei candidati ammessi, e li elimina quasi tutti.
- **Dopo la struttura** restano due colli di bottiglia diversi:
  - su TravelPlanner, **la lettura della richiesta**: 41 query perse a monte contro 15 perse in riparazione;
  - su Trip, **il budget di ricerca sui viaggi lunghi**, mentre la lettura non sbaglia mai.
- **Future work per i due casi:**
  - su TravelPlanner, migliorare l'interpretazione: il ciclo chiuso del benchmark e il controllo di ancoraggio;
  - su Trip, un budget di chiamate legato alla lunghezza del viaggio, o la ricerca deterministica una volta estratti i dati.

## Limiti

- **Esiti di TravelPlanner:** sono del verificatore operativo. Per D-chain + R5 coincidono con lo score ufficiale (252), ma non è garantito per ogni categoria.
- **B0 di TravelPlanner non è analizzato qui.** Il verificatore operativo lo boccia quasi sempre per limiti noti del parser sul formato in un'unica chiamata: le attività risultano fallite in 265 casi su 308. Lo score ufficiale di B0 è 68 su 308. Le sue categorie non sono affidabili e restano solo nel file JSON.
- **"Città non in lista" su main** indica tappe vuote. Il conteggio è per famiglia di vincolo, non per singola tappa.
- **I campioni Trip sono piccoli** (30 + 60 + 60 record), e la v1.4 ha più viaggi lunghi della v1.3.
- **È un'analisi descrittiva post hoc** su run già osservate.
