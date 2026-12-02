# GLM scoped — blocco 6 e cumulativo dei blocchi 1–6, 21 novembre 2026

Il blocco 6 è **completo: 51/51 query**, ottenute in due run. Le righe 1–16
vengono dal rilancio `160ccb47…9860`, fermato da un timeout incerto sulla riga
420, la cui query parziale è esclusa. Le righe 17–51 vengono dal run
`fa31f736…eb28` (exit 0). Con il blocco 6 sono coperte tutte le **308 query**
del test GLM. Esiti dell'Operational Verifier, mai l'Official Evaluator:
risultati descrittivi di sviluppo post-test.

## Come è stato ottenuto il blocco

| Run | Manifest | Esito | Query tenute |
| --- | --- | --- | --- |
| Primo avvio | `f0f0d9da…9ed1` | HTTP 429 alla riga 98 (05:09) | nessuna (4 complete, scartate e rigenerate) |
| Rilancio completo | `160ccb47…9860` | timeout incerto alla riga 420 (13:21) | righe 1–16 |
| Righe rimanenti | `fa31f736…eb28` | completo, 13:29–16:26 | righe 17–51 |

Report degli arresti: 429,
[timeout](glm_scoped_block6_relaunch_stopped_20261121.md).

Il manifest delle righe rimanenti
(`protocols/glm308_scoped_resilient_v1_seed42/block_6_35_remaining.json`)
congela prima l'intero blocco 6 di riferimento `82bc77f6…f866`, con gli stessi
controlli dei blocchi precedenti, e ne prende le righe 17–51 nello stesso
ordine, con offset 273. I massimi sono quelli del blocco 6 per riga, moltiplicati
per 35: 5.005 chiamate, 10.010 tentativi, 10.536.960 token output riservati.
Il wallet repair resta di 24.576 token. Rispetto al rilancio cambiano solo righe,
offset, massimi, versione, hash degli script e il campo `continuation`. La riga
420 è stata rigenerata da zero, senza riusare nulla del run fermato.

Prima dell'avvio:
- uno smoke GLM (`OK`, 1,40 s);
- 72 test offline superati;
- verifica del manifest superata;
- lock libero e nessun altro run attivo.

## Trasporto e costi

Le 35 righe rimanenti hanno richiesto 1.034 chiamate, tutte riuscite. Finish
reason `stop` in tutte. Nessun retry, nessun esito incerto, nessuna failure.
Tempo HTTP 10.575 s, risposta più lenta 56,6 s. Le 16 righe tenute dal rilancio
ne avevano richieste 617, quindi il blocco 6 conta **1.651 chiamate** sulle
righe tenute. Le chiamate spese in tutto sono **1.818**: 134 del primo avvio,
33 della riga 420 parziale e le 1.651 tenute.

## Risultati del blocco 6

| Condizione | RECOVERED / 51 | Piani consegnati |
| --- | ---: | ---: |
| B0 | 0 | 48 |
| D-fixed | 0 | 31 |
| D-chain | **39** (76,5%) | 42 |
| D-auto | **36** (70,6%) | 42 |
| D-fixed-nc | 0 | 22 |
| D-chain-nc | 5 | 31 |

| Repair, stati recuperati / eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-auto (6) | 5 | 6 | 6 | 5 | **1** |
| D-chain (3) | 3 | 3 | 3 | 3 | 0 |

Prefissi rifiutati: 8, di cui 6 per terminale esplicito incompatibile e 2 per
interpretazione incompleta.

- **D-chain e D-auto risalgono vicino al blocco 1.** D-chain fa 39, secondo
  solo al blocco 1 (40). D-auto fa 36, pari al blocco 3 e sotto il blocco 1
  (40). È coerente con una composizione favorevole: 8 prefissi rifiutati
  contro 13 nel blocco 5, e solo 9 stati da riparare. Non è un effetto del
  protocollo, che è rimasto lo stesso.
- **Per la prima volta il globale recupera uno stato.** È la riga 398, D-auto,
  con un fallimento iniziale di trasporto (`transport:03`, non di budget),
  recuperato in una sola chiamata. Gli altri cinque stati D-auto e i tre D-chain
  non vengono recuperati dal globale. Nelle 35 righe rimanenti 12 dei 19
  candidati globali sono rifiutati dal parser e uno solo è accettato. Per le 16
  righe del rilancio la diagnostica del parser non è disponibile: il run era
  fermato e l'analizzatore derivato non l'ha elaborato.
- **D-auto e D-chain restano indistinguibili:** 1 vittoria, 4 sconfitte e 46
  pareggi (p = 0,375).
- **Il contesto resta il fattore dominante:** D-chain batte D-chain-nc 34–0
  (17 pareggi).
- **B0** consegna 48 piani su 51 ma nessuno passa. Nelle 35 righe rimanenti,
  49 dei 52 finding activity FAIL cadono su liste le cui voci, prese
  singolarmente, hanno un lookup pubblico unico.

## Analisi del blocco 6

### Valutazione ufficiale del blocco

Questi numeri sono stati aggiunti dopo il run: Official Evaluator post hoc, con
i dettagli nel [report ufficiale sulle 308 query](glm308_official_evaluation_20261121.md).
Final Pass sulle 51 query del blocco:

| Export | Final Pass / 51 | RECOVERED locale |
| --- | ---: | ---: |
| B0 | 12 | 0 |
| D-chain | 39 | 39 |
| D-auto | 36 | 36 |
| D-chain-nc | 5 | 5 |
| D-fixed, D-fixed-nc | 0 | 0 |
| D-chain + R1 / R2 / R4 / R5 | 42 / 42 / 42 / 42 | uguali |
| D-auto + R1 / R2 / R4 / R5 | 41 / 42 / 42 / 41 | uguali |
| D-chain + globale | 39 | 39 |
| D-auto + globale | 37 | 37 |

Nel blocco 6 verificatore locale ed evaluator ufficiale coincidono su tutti gli
export DAG. L'unico falso positivo delle 308 query (la riga 371) è nel blocco 5.
Il miglior braccio raggiunge 42/51 (82,4%), il valore più alto dei sei blocchi
dopo il blocco 1 (44/52). B0 passa su 12 query: un solo piano nelle 16 righe
del rilancio, 11 nelle 35 rimanenti.

### Diagnostica delle 35 righe rimanenti

La diagnostica derivata esiste solo per le 35 righe del run completo. Il
confronto per query con i blocchi precedenti:

| Blocco | Chiamate / query | Token output / query | HTTP s / query | Errori JSON nelle risposte |
| --- | ---: | ---: | ---: | ---: |
| 1 | 35,0 | 5.913 | 382 | 10 |
| 2 | 30,8 | 4.949 | 325 | 7 |
| 3 | 34,6 | 5.845 | 381 | 9 |
| 4 | 40,1 | 8.141 | 480 | 10 |
| 5 | 31,6 | 6.043 | 361 | 3 |
| 6 (righe 17–51) | **29,5** | **4.497** | **302** | **0** |

- **È il blocco più economico per query**, coerente con pochi stati da riparare
  (4 nelle 35 righe) e con nessuna risposta da rigenerare per JSON malformato.
- **Restano due motivi di fallimento in costruzione:** 19 `ungrounded_entity`
  (entità assenti dai dati di riferimento, soprattutto nelle condizioni senza
  contesto: 8 in D-chain-nc e 7 in D-fixed-nc) e 12 `bundle_day_partition`
  (ripartizione dei giorni errata, quasi tutti in D-fixed e D-fixed-nc).
  D-chain e D-auto hanno un solo fallimento ciascuno.
- **Repair globale:** dei 19 candidati, 12 sono rifiutati dal parser e 6 dal
  verificatore; 1 è accettato. È la riga 398, recuperata anche
  dall'ufficiale.
- **Le 8 query escluse dal prefisso** (6 per terminale esplicito, 2 per
  interpretazione incompleta) restano il primo limite di copertura, come nei
  blocchi precedenti.

## Cumulativo dei blocchi 1–6 (308 query)

Il cumulativo è ricalcolato dai summary salvati con
`scripts/glm_offline/block6_combined/aggregate_blocks_1_6.py` (offline, socket
bloccate). Il parziale dei blocchi 1–5 riproduce esattamente le cifre del
[report del blocco 5](glm_scoped_block5_20261121.md): 171 / 168 / 29, repair
23 e 31 stati, 8.840 chiamate. È un aggregato descrittivo, senza pooling
inferenziale formale.

| Condizione | B1 | B2 | B3 | B4 | B5 | B6 | Totale / 308 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| D-chain | 40 | 37 | 35 | 28 | 31 | 39 | **210** (68,2%) |
| D-auto | 40 | 35 | 36 | 27 | 30 | 36 | **204** (66,2%) |
| D-chain-nc | 6 | 6 | 7 | 3 | 7 | 5 | **34** (11,0%) |
| B0, D-fixed, D-fixed-nc | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

| Repair cumulativo | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-auto (29 stati) | 20 | 22 | 22 | 18 | 1 |
| D-chain (34 stati) | 21 | 28 | 26 | 27 | 0 |

| Confronto appaiato (308) | Vittorie | Sconfitte | Pareggi | p esatto |
| --- | ---: | ---: | ---: | ---: |
| D-auto vs D-chain | 23 | 29 | 256 | 0,49 |
| D-chain vs D-chain-nc | 177 | 1 | 130 | < 10⁻⁵⁰ |
| D-chain vs D-fixed | 210 | 0 | 98 | < 10⁻⁶⁰ |
| D-chain-nc vs D-fixed-nc | 34 | 0 | 274 | 1,2 × 10⁻¹⁰ |

Prefissi rifiutati in tutto: 52, di cui 37 per terminale esplicito e 15 per
interpretazione incompleta. Chiamate sulle righe tenute: **10.491**, a cui si
aggiungono le 167 dei due run interrotti del blocco 6. B0 consegna 297 piani
su 308 senza nessun RECOVERED.

1. **Sul test GLM completo la pipeline DAG con contesto recupera circa due
   query su tre.** D-chain arriva a 68,2% e D-auto a 66,2%. Il primo collo di
   bottiglia resta il prefisso conservativo: 52 query su 308 (16,9%) sono
   escluse prima della costruzione.
2. **Non c'è un vantaggio del grafo generato dall'LLM.** D-auto vs D-chain
   segna −6 stati su 308 (p = 0,49). I dati non lo mostrano migliore della
   catena fissa, ma non provano neppure l'equivalenza.
3. **Il contesto fra nodi è il fattore dominante osservato** (177–1). Le catene
   fisse restano a zero con e senza contesto. Il disegno non isola il
   meccanismo causale.
4. **Repair selettivo molto più efficace del globale, con un confondente.** Su
   63 stati eleggibili i selettivi recuperano 18–22 stati D-auto e 21–28
   D-chain; il globale uno solo. Una parte dello svantaggio del globale dipende
   dal parser e dal verificatore congelati, non solo dalla strategia.
5. **Nessuna graduatoria fra i selettivi.** R2 è primo o pari primo su entrambi
   i substrati (22/29 e 28/34), R4 lo eguaglia su D-auto. R5 è ultimo su D-auto
   (18/29), R1 ultimo su D-chain (21/34). Non era stato fissato un confronto
   primario fra selettivi e le differenze sono di pochi stati.
6. **Trasporto.** Sulle chiamate dei blocchi 1–5 e delle 35 righe rimanenti:
   zero retry e zero esiti incerti. Le uniche due interruzioni del test GLM
   (un 429 e un timeout di 900 s senza byte ricevuti) sono avvenute nel blocco
   6 e sono state gestite fermando il run, senza ritentare.

## Conservazione

- **Raw:** `results/rq0/glm308_scoped_resilient_v1_seed42/fa31f736…eb28/`, con
  l'inventario SHA-256 identico prima e dopo l'analisi.
- **Analisi delle 35 righe** in
  `results/rq0/glm308_scoped_resilient_analysis/fa31f736…eb28/`:
  `operational-analysis.json`, `audit-and-metrics.json`, `diagnostics.json`,
  inventario, provenienza, 16 export validati (16.000 record).
- **Aggregato:** `results/rq0/glm308_scoped_resilient_analysis/block6_combined/`.
- **Metriche:** `docs/reports/glm_scoped_block6_20261121.metrics.json`.
- **Archivio di script ed evidenze:**
  `scripts/glm_offline/block6_remaining_supervision/` e
  `scripts/glm_offline/block6_combined/`.

Raw, ledger ed export restano fuori dalla repository.
