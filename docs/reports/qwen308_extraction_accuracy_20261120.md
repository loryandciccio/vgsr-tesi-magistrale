# Qwen 308: accuratezza dell'estrazione dei vincoli rispetto alle annotazioni ufficiali, 20 novembre 2026

**Domanda.** Quanto è accurata l'estrazione LLM dei vincoli dalle query in linguaggio naturale? E quanta parte dei fallimenti della pipeline nasce dall'estrazione e quanta dalla pianificazione?

**Risposta breve.**
- **Il modello estrae i valori in modo molto accurato.** Esclusa la destinazione finale del viaggio (`terminal`), l'output grezzo di lab-qwen38 è corretto in tutti i campi in **300 query su 308 (97,4%)**. Sui vincoli locali (camera, regole della casa, trasporto, cucina) sbaglia **1 vincolo su 350** annotati.
- **L'unico errore sistematico è il `terminal`.** In 28 query (9,1%) formule come "ends in X" o "culminating in X" vengono lette come viaggio di sola andata. Il benchmark invece richiede sempre il ritorno all'origine.
- **I fallimenti per estrazione sono tutti di consegna.** Su 36 query con un errore di estrazione effettivo, la pipeline DAG non consegna un piano in 35. Con estrazione corretta (272 query), D-chain + R5 passa l'evaluator ufficiale in **251 casi (92,3%)**.
- **Peso relativo.** Dopo il repair con D-chain + R5 non passano 56 query.
  - 38 cadono a monte della pianificazione: 35 hanno un errore di estrazione effettivo, 3 sono corrette ma rifiutate dal controllo di ancoraggio.
  - 15 sono piani consegnati ma bocciati, quasi solo per budget.
  - 3 sono piani non consegnati per errori di generazione.

L'analisi è **post hoc e offline**. Le annotazioni sono state lette dopo il congelamento di tutti i piani, non sono entrate in pianificazione o repair e non hanno richiesto chiamate a modelli. Le metriche descrivono il comportamento sul test già osservato e **non** autorizzano modifiche a parser o prompt valutate sullo stesso test.

## Cosa si confronta

- **Gold:** colonne strutturate di `test.csv`, revisione Hugging Face `c0edcef`, SHA-256 `841ad5d3…06ea` (verificato dallo script). Le colonne usate sono `org`, `dest`, `visiting_city_number`, `days`, `date`, `people_number`, `budget` e `local_constraint` (`room type`, `house rule`, `transportation`, `cuisine`).
- **Output grezzo:** l'oggetto JSON restituito da lab-qwen38 nella chiamata di interpretazione, una per query, condivisa da tutte le condizioni DAG.
- **Specifica effettiva:** la specifica che la pipeline ha usato davvero (`campaign_corrections_v2.build_spec`), ricalcolata offline. Lo script verifica che le correzioni ricalcolate coincidano con quelle registrate nel run.
  - Questa fase controlla che ogni valore sia ancorato a un'evidenza testuale della query.
  - Se un valore non è ancorato, la specifica diventa `unknown` e la query non è pianificata.
- **Corrispondenze:**
  - camera `entire`, `private`, `shared` → `entire room`, `private room`, `shared room`; `shared` con polarità `forbid` → `not shared room`;
  - `avoid_flying` → `no flight`, `avoid_self_driving` → `no self-driving`;
  - cucine confrontate come insiemi;
  - città confrontate senza maiuscole;
  - la modalità (preferenza o obbligo) è ignorata, perché le annotazioni non la codificano;
  - un `terminal` diverso da null conta come divergenza, perché nel benchmark il ritorno all'origine è implicito.
- **Esiti:** gli esiti ufficiali per istanza vengono da [la valutazione ufficiale](qwen308_official_evaluation_20261120.md).

## Accuratezza per campo (308 query)

| Campo | Output grezzo | Specifica effettiva |
| --- | ---: | ---: |
| Origine | 307 | 307 |
| Destinazione | 306 | 306 |
| Numero di città | 305 | 308 |
| Giorni | 308 | 308 |
| Date | 308 | 308 |
| Persone | 307 | 305 |
| Budget | 308 | 308 |
| **Terminal (ritorno all'origine)** | **280** | **280** |
| Tipo di camera | 307 | 307 |
| Regole della casa | 308 | 306 |
| Trasporto | 308 | 307 |
| Cucina | 308 | 308 |
| **Tutti i campi** | **276 (89,6%)** | **272 (88,3%)** |
| Tutti i campi tranne terminal | 300 (97,4%) | 298 (96,8%) |

Vincoli locali, considerando solo le query che li hanno nelle annotazioni:

| Vincolo | Annotati | Esatti nel grezzo | Esatti nella specifica | Errori della specifica |
| --- | ---: | ---: | ---: | --- |
| Tipo di camera | 94 | 93 | 93 | 1 valore diverso |
| Regole della casa | 111 | 111 | 109 | 2 persi |
| Trasporto | 73 | 73 | 72 | 1 perso |
| Cucina | 72 | 72 | 72 | nessuno |
| **Totale** | **350** | **349** | **346** | |

Il modello non ha mai inventato un vincolo assente dalle annotazioni: zero falsi positivi su tutti e quattro i tipi.
- **L'unico valore diverso nel grezzo:** query 755, "private (not shared) rooms" estratto come `private room` invece di `not shared room`. È più restrittivo, e il piano passa comunque l'evaluator.
- **I tre vincoli persi nella specifica:** il modello li aveva estratti correttamente. Li ha scartati il controllo di ancoraggio, perché l'evidenza citata non era una sottostringa esatta della query (`constraint_not_in_evidence`).

Per livello di difficoltà, la specifica è interamente corretta in 106 query facili su 122, 92 medie su 104 e 74 difficili su 82. I vincoli in più delle query difficili non peggiorano l'estrazione: gli errori stanno nei campi di percorso.

## Da dove vengono le 41 mancate consegne di D-chain

| Causa | Query | Estrazione rispetto al gold |
| --- | ---: | --- |
| Conflitto `terminal` con il ritorno obbligato del benchmark | 28 | `terminal` uguale alla destinazione in tutte e 28; in 2 anche un altro errore (persone, destinazione) |
| Interpretazione incompleta (controllo di ancoraggio) | 8 | 7 su 8 con output grezzo corretto; 5 perdono un valore (2 persone, 3 vincoli), 3 sono corrette ma marcate `unknown` |
| Output dei nodi non valido | 3 | 2 alias di città (`Washington, DC`, `New York City`), 1 con estrazione corretta |
| Segmenti non utilizzabili | 2 | estrazione corretta |

- **Effetto dell'estrazione:** 38 delle 41 mancate consegne nascono a monte della pianificazione. 36 query sono fermate dall'interpretazione o dalla sua validazione prima che parta qualsiasi generazione; 2 falliscono per un alias di città. Solo 3 sono fallimenti di generazione con estrazione corretta.
- **D-auto:** ha le stesse 38 cause a monte e 7 fallimenti di generazione invece di 3, per un totale di 45 mancate consegne.

### Il caso `terminal`

Nelle 28 query il testo dice ad esempio "begins in Huntsville and ends in Indianapolis". Il modello lo interpreta come viaggio di sola andata. È una lettura linguisticamente plausibile, ma diversa dalla convenzione del benchmark, che verifica sempre il ritorno all'origine (`is_reasonable_visiting_city`).
- **Scelta della pipeline:** per progetto (`rq0_v11_dag.with_benchmark_policy`), quando l'intento esplicito dell'utente contraddice la regola del benchmark, la pipeline lo segnala e non lo sovrascrive.
- **Effetto:** la query viene dichiarata incompatibile e non pianificata.
- **Distribuzione:** 14 query facili, 9 medie e 5 difficili.
- **Confronto con B0:** B0 non usa l'estrazione e su queste 28 query supera l'evaluator ufficiale 8 volte; D-chain + R5 nessuna.

Il termine corretto per la tesi è **ambiguità fra intento utente e convenzione del benchmark**, non errore di estrazione in senso stretto. La scelta di non sovrascrivere l'intento è difendibile, ma costa 28 query, il 9,1% della popolazione.

## Estrazione e correttezza dei piani

Esito ufficiale per stato dell'estrazione (specifica effettiva, 308 query):

| Export | Estrazione corretta: pass | Corretta: consegnato ma bocciato | Corretta: non consegnato | Errata: pass | Errata: non consegnato o bocciato |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-chain iniziale | 195 | 71 | 6 | 1 | 35 |
| D-chain + R5 | **251** | 15 | 6 | 1 | 35 |
| D-auto + R5 | 242 | 20 | 10 | 1 | 35 |
| D-chain + globale | 202 | 64 | 6 | 1 | 35 |
| B0 (senza estrazione) | 57 | 212 | 3 | 11 | 25 |

- **Il repair agisce solo sulla pianificazione.** Fra le 272 query estratte correttamente, i piani bocciati scendono da 71 a 15 con R5, e solo a 64 con la rigenerazione globale.
- **Le query con estrazione errata non sono recuperabili dal repair.** Nella maggior parte dei casi non c'è un piano da riparare.
- **Dopo il repair, la pianificazione residua è un problema di budget.** Sui vincoli locali correttamente estratti l'evaluator boccia una sola regola: una `valid_cuisine` su D-chain + R5. I 14 fallimenti restanti sono `valid_cost`.

Confronto appaiato D-chain + R5 contro B0 (Final Pass ufficiale):

| Sottoinsieme | Vittorie | Sconfitte | Pareggi | p esatto |
| --- | ---: | ---: | ---: | ---: |
| Estrazione corretta (272) | 196 | 2 | 74 | 9,8·10⁻⁵⁶ |
| Estrazione errata (36) | 1 | 11 | 24 | 0,006 |

Dove l'estrazione è corretta la pipeline DAG domina B0. Dove è errata, B0 è migliore perché non dipende dall'interpretazione. Questo localizza il punto debole della pipeline nell'interfaccia fra interpretazione e benchmark, non nella pianificazione.

## Cosa si può dire in tesi

- **Impostazione dichiarata a Jian:** è confermata, l'estrazione LLM dalla query in linguaggio naturale. Rispetto alle annotazioni ufficiali i valori estratti sono corretti nel 97,4% delle query (escluso il `terminal`) e su 349 vincoli locali su 350.
- **Collo di bottiglia:** non è l'accuratezza del modello, ma due scelte conservative della pipeline.
  - Non sovrascrivere un intento di sola andata: 28 query.
  - Rifiutare valori non ancorati a un'evidenza esatta: 8 query, 7 delle quali avevano un output grezzo corretto.
  - Insieme spiegano 36 delle 56 query che non passano dopo il repair.
- **Ipotesi da non presentare come risultato:** una politica che applicasse il ritorno all'origine del benchmark e un ancoraggio meno rigido potrebbe recuperare buona parte di queste query. Va verificata solo su train o validation, o su un test nuovo, mai ottimizzandola su queste 308 query.

## Limiti

- **Analisi post hoc:** query già osservate, nessun valore confermativo.
- **Confronto meccanico:** il gold codifica la convenzione del benchmark, non sempre l'unica lettura del testo, come mostrano il `terminal` e gli alias di città. Per questo gli errori sono classificati per tipo e non solo contati.
- **Modalità ignorata:** "prefer" e "must" sono trattati allo stesso modo perché le annotazioni non li distinguono.
- **Popolazione limitata:** solo query da tre giorni, con una città di destinazione. L'estrazione su query multi-città (5 e 7 giorni) non è misurata.
- **Una sola estrazione per query:** temperatura zero, nessuna stima di variabilità.

## Riproducibilità

```bash
PYTHONPATH=src .venv/bin/python scripts/analyze_qwen308_extraction_accuracy.py \
  --annotations build/travelplanner-test-c0edcef/test.csv \
  --official-dir results/evaluation/qwen308_official_20261120 \
  --output <nuovo-file>.json
```

Lo script legge solo file locali: interpretazioni registrate nei tre run, annotazioni con hash verificato ed esiti ufficiali per istanza. Non contatta modelli e non sovrascrive file esistenti. [Metriche JSON](qwen308_extraction_accuracy_20261120.metrics.json): accuratezza per campo e per vincolo (grezzo ed effettivo), cause di mancata consegna, tabelle esito per estrazione, contrasti appaiati ed errori per query, con posizione, campo, valore estratto e valore gold.
