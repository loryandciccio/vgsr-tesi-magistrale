# Qwen 308: valutazione con l'evaluator ufficiale TravelPlanner, 20 novembre 2026

Domanda: dei piani prodotti dalla pipeline sulle 308 query di tre giorni, quanti sono davvero corretti secondo l'evaluator ufficiale, e quanto concorda il verificatore operativo locale?
Risposta breve:
- Il miglior braccio, **D-chain + R5, supera l'evaluator ufficiale su 252 query su 308 (81,8%)**. D-auto + R5 arriva a 243 (78,9%).
- **Ogni piano che il verificatore locale giudica RECOVERED è promosso anche dall'evaluator ufficiale**: nessun falso positivo in nessuno dei 16 export.
- Le sole discordanze vanno nel verso opposto e riguardano i piani a formato intero, cioè B0 e la rigenerazione globale. Lì il verificatore locale è più severo per un limite noto del parser.

La valutazione è **post hoc**: tutti i piani erano congelati prima di scaricare le annotazioni, e nessun punteggio ufficiale è entrato in generazione o repair.
**Impostazione di input:** vincoli estratti dall'LLM dalla query in linguaggio naturale. Le annotazioni strutturate ufficiali sono usate solo dall'evaluator, mai per pianificare o riparare.

## Ambiente e provenienza

- **Annotazioni:** `test.csv` di `osunlp/TravelPlanner` alla revisione Hugging Face `c0edcef` (rilascio del 19/11/2026), 26.854.207 byte, SHA-256 `841ad5d3…06ea`, uguale al valore LFS dichiarato. Rispetto al nostro `test.csv` aggiunge `visiting_city_number`, `people_number`, `local_constraint` e `budget`. Su query, ordine e `reference_information` è identico, con le stesse 308 query da tre giorni. Il file è salvato localmente in `build/travelplanner-test-c0edcef/`, ignorato da Git.
- **Evaluator:** `evaluation/eval.py` al commit GitHub `98f73a4` (SHA-256 `8439d0f0…6040`). Rispetto al commit bloccato `e52c87f` aggiunge solo il caricamento dello split `test`. Le funzioni di controllo `commonsense_constraint` e `hard_constraint` sono quelle già bloccate in `build/evaluator-env`, con database ufficiale, Python 3.10 e `datasets` 5.1.0. I loro hash sono verificati prima e dopo lo scoring.
- **Esecuzione:** `scripts/evaluate_qwen308_official.py` esegue `eval_score('test', …)` senza modifiche. L'unica sostituzione è `load_dataset`, che legge il CSV annotato locale con lo stesso builder CSV invece di scaricarlo; la rete è bloccata.
- **Export valutati:** per ciascuno dei 16 export (sei condizioni iniziali e dieci bracci di repair) i tre export di blocco sono fusi in un file da 1.000 posizioni, con piani vuoti per le 692 query non eseguite.
- **Controlli di coerenza:** gli esiti per istanza sono catturati dalle stesse chiamate dell'evaluator, e la replica per istanza riproduce esattamente il Final Pass Rate ufficiale.
- **Confronto con il locale:** `scripts/compare_qwen308_local_official.py` confronta l'esito ufficiale con il RECOVERED del verificatore operativo, query per query.

## Risultati sulle 308 query (denominatore 308, metriche non ufficiali di sottoinsieme)

| Export | Consegnati | Commonsense macro | Hard macro | **Final Pass** | % | RECOVERED locale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B0 | 305 | 158 | 133 | **68** | 22,1 | 0 |
| D-fixed | 267 | 0 | 196 | **0** | 0,0 | 0 |
| D-chain | 267 | 223 | 197 | **196** | 63,6 | 196 |
| D-auto | 263 | 232 | 194 | **193** | 62,7 | 193 |
| D-fixed-nc | 220 | 0 | 2 | **0** | 0,0 | 0 |
| D-chain-nc | 227 | 7 | 3 | **2** | 0,6 | 2 |
| D-chain + R1 | 267 | 267 | 249 | **249** | 80,8 | 249 |
| D-chain + R2 | 267 | 267 | 248 | **248** | 80,5 | 248 |
| D-chain + R4 | 267 | 267 | 251 | **251** | 81,5 | 251 |
| D-chain + R5 | 267 | 267 | 252 | **252** | 81,8 | 252 |
| D-chain + globale | 267 | 237 | 205 | **203** | 65,9 | 197 |
| D-auto + R1 | 263 | 262 | 246 | **246** | 79,9 | 246 |
| D-auto + R2 | 263 | 263 | 246 | **246** | 79,9 | 246 |
| D-auto + R4 | 263 | 262 | 246 | **246** | 79,9 | 246 |
| D-auto + R5 | 263 | 263 | 243 | **243** | 78,9 | 243 |
| D-auto + globale | 263 | 243 | 201 | **199** | 64,6 | 193 |

Gli export di repair contengono il piano riparato per gli stati eleggibili e il piano iniziale per gli altri. Il Final Pass del repair è quindi l'esito complessivo sulla query.
Micro rate sulle 308 query, rispetto a 2.464 controlli commonsense e 658 hard applicabili:
- D-chain + R5: commonsense 86,7%, hard 85,9%;
- D-auto + globale: 84,6% e 71,3%;
- B0: 91,2% e 58,8%.

Dopo il repair selettivo i fallimenti residui fra i piani consegnati sono quasi solo di **budget**. Per D-chain + R5 sono 14 `valid_cost` e 1 `valid_cuisine`, e la commonsense passa su tutti i 267 piani consegnati. Il limite principale resta la **consegna**: 41 query D-chain e 45 D-auto non producono un piano, e da sole fissano il tetto a 267 e 263.

## Verificatore locale contro evaluator ufficiale

| Export | Locale RECOVERED e ufficiale PASS | Locale RECOVERED, ufficiale FAIL | Locale non RECOVERED, ufficiale PASS |
| --- | ---: | ---: | ---: |
| D-chain, D-auto, nc e i bracci R1–R5 | uguali al Final Pass | **0** | **0** |
| D-chain + globale | 197 | 0 | 6 |
| D-auto + globale | 193 | 0 | 6 |
| B0 | 0 | 0 | 68 |

- **Nessun falso positivo:** in tutti i 16 export, ogni RECOVERED locale è un PASS ufficiale.
- **Accordo perfetto:** sui piani prodotti dalla pipeline DAG (costruzione e repair selettivo) i due giudizi coincidono su tutte le 308 query.
- **Discordanze:** le 80 discordanze riguardano solo piani in formato intero (B0 e globale), che il verificatore locale scarta e l'ufficiale promuove.
  - In 55 casi B0 su 56 e in 5 globali su 6, il locale segnala `activity:02` FAIL e lascia UNKNOWN timing e copertura dei costi.
  - È il limite documentato del parser sul lookup delle liste di attrazioni nel formato intero.
  - Altri 12 casi B0 non erano valutati localmente.
- **Conseguenza:** gli zeri di B0 e del globale nel verificatore locale erano in parte artefatti di misura. Con l'evaluator ufficiale B0 vale 22,1% e il globale circa 65%.

## Contrasti appaiati ufficiali (308 query, Final Pass)

| Contrasto | Vittorie | Sconfitte | Pareggi | p esatto |
| --- | ---: | ---: | ---: | ---: |
| D-auto R5 contro globale (primario) | 44 | 0 | 264 | 1,1·10⁻¹³ |
| D-chain R5 contro globale | 49 | 0 | 259 | 3,6·10⁻¹⁵ |
| D-auto R5 contro R4 | 3 | 6 | 299 | 0,51 |
| D-chain R5 contro R4 | 5 | 4 | 299 | 1,0 |
| D-chain contro D-fixed (costruzione) | 196 | 0 | 112 | 2·10⁻⁵⁹ |
| D-auto contro D-chain (costruzione) | 18 | 21 | 269 | 0,75 |
| D-chain contro B0 (costruzione) | 144 | 16 | 148 | 6·10⁻²⁷ |
| D-chain R5 contro B0 | 197 | 13 | 98 | 2·10⁻⁴³ |

Con l'evaluator ufficiale le conclusioni principali restano:
- il repair selettivo supera nettamente la rigenerazione globale;
- fra R1, R2, R4 e R5 non c'è differenza di correttezza;
- il grafo generato non migliora la catena.

Rispetto al verificatore locale, B0 ottiene 13–16 vittorie appaiate contro le condizioni DAG. Il contrasto primario passa da 50/0 a 44/0, perché la rigenerazione globale recupera 6 casi che il verificatore locale non riconosceva.

## Final Pass Rate ufficiale sul test completo (denominatore 1.000)

Seguendo la regola del benchmark (una riga per istanza, `"plan": []` per le non eseguite), il miglior export ottiene **Final Pass Rate 25,2%** (D-chain + R5). Seguono D-chain + R4 al 25,1%, D-auto + R5 al 24,3%, D-chain iniziale al 19,6%, globale al 19,9–20,3% e B0 al 6,8%. Il numero è basso perché 692 query non sono state eseguite e contano come fallite.
Questo è il solo valore confrontabile con la leaderboard, ma sottostima il metodo. Il valore sul sottoinsieme di 308 query è informativo ma **non è un risultato ufficiale TravelPlanner**, e va dichiarato come tale.

## Limiti

- **Osservazione post-sviluppo:** il test è stato osservato dopo lo sviluppo del metodo, e il blocco 2 è un rerun dopo un'osservazione parziale. I risultati sono descrittivi.
- **Copertura:** solo query da tre giorni. Le query da 5 e 7 giorni non sono state eseguite e il metodo non è stato verificato su di esse.
- **Indipendenza:** i due substrati della stessa query non sono indipendenti.
- **Uso delle annotazioni:** sono pubbliche ma restano escluse da ogni sviluppo futuro di parser, prompt o repair. Se un'ablazione le usasse come input, andrebbe dichiarata come impostazione diversa.
- **Database e provenienza:** l'evaluator usa il database ufficiale già bloccato. Upstream non pubblica checksum attesi, quindi l'identità con il database del paper non è provata.

## File

- [Metriche JSON](qwen308_official_evaluation_20261120.metrics.json): metriche ufficiali e di sottoinsieme per export e per blocco, regole fallite, matrici di accordo con l'elenco delle discordanze, contrasti appaiati, hash.
- Script: `scripts/evaluate_qwen308_official.py` (ambiente evaluator) e `scripts/compare_qwen308_local_official.py`.
- File locali, non versionati, in `results/evaluation/qwen308_official_20261120/`:
  - i 16 export fusi da 1.000 righe;
  - gli esiti per istanza;
  - `official-evaluation.json` e `local-vs-official.json`.
