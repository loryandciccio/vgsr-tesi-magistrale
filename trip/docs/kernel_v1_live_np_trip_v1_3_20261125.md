# Run live NATURAL PLAN Trip v1.3 (25/11/2026)

Esperimento live preregistrato del kernel di verifica su NATURAL PLAN Trip con Qwen del laboratorio, su 60 record di
test nuovi, mai usati prima. Le varianti sono main, A_greedy e S_search, con le condizioni direct (B0 strutturato),
guards e chain e con i bracci Global, R4-P0 e R5-P1 sullo stesso S0. R4/R5 usano il profilo di riparazione v3.4.
È un risultato su piccola scala (60 istanze), non una stima sul benchmark intero.

## Identità della run

| Voce | Valore |
|---|---|
| Protocollo | `generalization/protocols/kernel_v1/protocol_live_np_trip_v1_3.frozen.json` |
| sha256 canonico (nominato dall'autorizzazione) | `956f31057ae57d565bf9b6e6963103060435f142097c36e3352f75565ae01b0c` |
| sha256 dei byte del file | `e1ce8d36f377bda5c25cc67e3e87d7f9ee8750e44599103b33aaa8d020688dac` |
| code_sha256 | `b5ff8d0a7910de58f74b942ff5f816b1cf0a73beb52a955c0344890b252db73f` |
| Commit | `a85dfaf` (branch `meeting-objective`), vedi sotto |
| Dati di test | 60 record, sha256 `89972f01…` (uguale a `split.test_sha256`) |
| Modello | `lab-qwen38`, temperatura 0, thinking disattivato, concorrenza 1 |
| Autorizzazione | Lorenzo Cozzolino, 2026-11-25, prima del lancio |
| Cartella | `results/kernel_v1_live_np_trip_v1_3/` (non versionata) |
| Durata | lancio 09:49:17, ultima richiesta 12:39:05, `report.json` 13:09:55 (circa 3 h 20 min) |

Controlli offline prima del lancio:
- `code_sha256` e sha256 canonico del protocollo uguali a quelli autorizzati;
- nessuna altra `run_live` in corso;
- cartella dei risultati inesistente.

**Scostamento dalle istruzioni di lancio.** Le istruzioni attendevano il commit `b2c1c7b` con quattro file non
tracciati (benchmark, script dello split, protocollo e protocollo congelato). Il worktree era invece a `a85dfaf`,
un commit che sta sopra `b2c1c7b` e contiene soltanto quei quattro file; `git status` era pulito. Gli hash
coincidevano. La run è partita dopo una conferma esplicita.

## Infrastruttura

- `status: completed`, `replay_identical: true`, `halted: null`.
- 4.947 chiamate logiche (tetto 20.000; stima circa 5.500), 5.069 tentativi fisici, 4.947 risposte riuscite.
- `uncertain: 0`, `attempts_without_outcome: 0`, `attested_not_sent: 0`.
- 122 tentativi falliti, tutti HTTP 429 (rate limit), su 107 chiamate:
  - 92 chiamate con un fallimento;
  - 15 chiamate con due fallimenti, riuscite al terzo tentativo.

  Il protocollo descrive "un tentativo più un solo ritentativo prima dell'invio". Va controllato nel codice di
  `live/` come vengono contati i ritentativi dopo un 429. Qui il fatto è solo riportato.
- Unità di input 3.997.013, di output 75.448: sono campi del server, non token verificati.
- Ripartizione delle chiamate (somma 4.947):

  | Voce | Chiamate |
  |---|---:|
  | Estrazione condivisa (60 per variante) | 180 |
  | main: costruzione direct / guards / chain | 60 / 587 / 587 |
  | main: riparazione (tutti i bracci) | 552 |
  | A_greedy: costruzione guards / chain | 259 / 256 |
  | A_greedy: riparazione (tutti i bracci) | 2.466 |
  | S_search: costruzione e riparazione | 0 |

- Estrazione: 0 fallite su 60 in ogni variante.

## Successo consegnato (primario)

Successo consegnato: `kernel_pass` dello stato finale ed `export_roundtrip.ok` (gate di consegna). Per R4-P0 e
R5-P1 ogni successo è anche `CERTIFIED_UNDER_ASSUMPTIONS`. Le assunzioni sono sempre le stesse:
`requirement_grounding_weak:cities` e `requirement_grounding_weak:days`. Global non certifica (`OPERATIONAL_PASS`).

| Variante | Condizione | S0 | Global | R4-P0 | R5-P1 |
|---|---|---:|---:|---:|---:|
| main | direct (B0) | 28/60 | 30/60 | n/a | n/a |
| main | guards | 50/60 | 51/60 | 50/60 | 50/60 |
| main | chain | 50/60 | 51/60 | 50/60 | 50/60 |
| A_greedy | guards | 7/60 | 23/60 | 7/60 | 7/60 |
| A_greedy | chain | 7/60 | 22/60 | 11/60 | 11/60 |
| S_search | guards | 60/60 | 60/60 | 60/60 | 60/60 |
| S_search | chain | 60/60 | 60/60 | 60/60 | 60/60 |

- **direct con R4/R5:** stato `unsupported_untracked_direct` su 60/60, 0 chiamate. Il piano direct non ha un DAG
  tracciato su cui localizzare la riparazione. Sono casi non applicabili, non fallimenti.
- **direct in A_greedy e S_search:** non previsto dal protocollo (`not_attempted`): le ablazioni hanno solo guards
  e chain.
- **Episodi INCONCLUSIVE:** nessuno. Ogni stato finale tentato è `OPERATIONAL_PASS`,
  `CERTIFIED_UNDER_ASSUMPTIONS` o `REJECTED`.
- **Consegna:** nessun episodio con `kernel_pass` vero è stato bloccato dal gate. Gli `export_roundtrip.ok` falsi
  (fino a 5 per braccio) riguardano solo stati già `REJECTED`.

### Salvati dalla riparazione (stato finale valido con S0 non valido)

| Variante / condizione | S0 falliti | Global | R4-P0 | R5-P1 |
|---|---:|---:|---:|---:|
| main / direct | 32 | 2 | n/a | n/a |
| main / guards | 10 | 1 | 0 | 0 |
| main / chain | 10 | 1 | 0 | 0 |
| A_greedy / guards | 53 | 16 | 0 | 0 |
| A_greedy / chain | 53 | 15 | 4 | 4 |

Chiamate di riparazione per braccio:

| Variante / condizione | Global | R4-P0 | R5-P1 |
|---|---:|---:|---:|
| main / guards | 22 | 120 | 120 |
| main / chain | 22 | 114 | 115 |
| main / direct | 39 | 0 | 0 |
| A_greedy / guards | 95 | 579 | 579 |
| A_greedy / chain | 91 | 562 | 560 |

Su questi 60 record la riparazione selettiva con il profilo v3.4 non salva niente su main (0/10) né su A_greedy
guards (0/53). Su A_greedy chain salva 4/53. Global salva di più con molte meno chiamate: 16/53 su A_greedy guards
con 95 chiamate, contro 0/53 con 579.

Esiti di R4/R5 sugli episodi non riusciti (stato `REJECTED`):

| Variante / condizione / braccio | call_budget_exhausted | wallet_insufficient_for_candidates | no_localizable_target | candidates_exhausted |
|---|---:|---:|---:|---:|
| main / guards / R4-P0 | 10 | 0 | 0 | 0 |
| main / guards / R5-P1 | 10 | 0 | 0 | 0 |
| main / chain / R4-P0 | 8 | 2 | 0 | 0 |
| main / chain / R5-P1 | 5 | 5 | 0 | 0 |
| A_greedy / guards / R4-P0 | 41 | 0 | 10 | 2 |
| A_greedy / guards / R5-P1 | 39 | 0 | 12 | 2 |
| A_greedy / chain / R4-P0 | 32 | 11 | 4 | 2 |
| A_greedy / chain / R5-P1 | 26 | 17 | 4 | 2 |

I FAIL residui più frequenti sono `event_window` e `direct_flight`, spesso insieme. Il dettaglio per episodio è
nell'output dello script (`not_successful`).

### Costruzione (S0)

- **main guards e chain:** S0 identici su 60/60 (stesse esportazioni), quindi chain non cambia nulla su main.
  Esiti della ricerca: 50 `complete`, 6 `budget_exhausted`, 4 `no_alternative`.
- **A_greedy:** 4 esportazioni di S0 diverse tra guards e chain, stesso successo (7/60).
- **S_search:** 60 `complete` senza chiamate al modello. L'unico contributo di Qwen è l'estrazione condivisa.

## Exact match ufficiale di NATURAL PLAN (secondario)

L'exact match è calcolato offline dopo tutti gli episodi, sulle esportazioni degli stati finali (e degli S0), con
`experiments/analyze_np_trip_live_v1_3.py`. Il calcolo è verificato riga per riga con
`parity/natural_plan_check.py:official_score` e non è mai stato usato come feedback.

- In ogni riga tentata (variante × condizione × braccio × episodio) l'exact match coincide con il successo
  consegnato: 0 casi `kernel_pass` senza exact match, 0 casi exact match senza `kernel_pass`.
- I valori della tabella primaria valgono quindi anche come exact match. Per esempio B0 28/60, main guards Global
  51/60, S_search 60/60.

Successo consegnato per numero di città (uguale all'exact match):

| Città | n | main direct Global | main guards Global | main guards R4-P0 | A_greedy guards Global | A_greedy chain R4-P0 | S_search guards |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 3 | 8 | 8 | 8 | 8 | 8 | 5 | 8 |
| 4 | 7 | 6 | 7 | 7 | 4 | 4 | 7 |
| 5 | 14 | 8 | 12 | 12 | 5 | 2 | 14 |
| 6 | 6 | 4 | 6 | 6 | 3 | 0 | 6 |
| 7 | 6 | 2 | 6 | 5 | 1 | 0 | 6 |
| 8 | 7 | 2 | 5 | 5 | 2 | 0 | 7 |
| 9 | 6 | 0 | 3 | 3 | 0 | 0 | 6 |
| 10 | 6 | 0 | 4 | 4 | 0 | 0 | 6 |

## Confronti a coppie per episodio (`metrics.paired`)

Test dei segni esatto a due code sugli episodi discordanti. "Solo A" e "Solo B" sono gli episodi riusciti in una sola
delle due configurazioni. I conteggi valgono sia per il successo consegnato sia per l'exact match: i due esiti sono
identici in ogni episodio.

**(a) B0 (S0 di main/direct) contro main guards e chain**

| Confronto | Entrambi | Solo B0 | Solo struttura | Nessuno | p |
|---|---:|---:|---:|---:|---:|
| B0 vs guards S0 | 27 | 1 | 23 | 9 | 2,98·10⁻⁶ |
| B0 vs guards Global finale | 28 | 0 | 23 | 9 | 2,38·10⁻⁷ |
| B0 vs guards R4-P0 finale | 27 | 1 | 23 | 9 | 2,98·10⁻⁶ |
| B0 vs guards R5-P1 finale | 27 | 1 | 23 | 9 | 2,98·10⁻⁶ |
| B0 vs chain S0 | 27 | 1 | 23 | 9 | 2,98·10⁻⁶ |
| B0 vs chain Global finale | 28 | 0 | 23 | 9 | 2,38·10⁻⁷ |
| B0 vs chain R4-P0 finale | 27 | 1 | 23 | 9 | 2,98·10⁻⁶ |
| B0 vs chain R5-P1 finale | 27 | 1 | 23 | 9 | 2,98·10⁻⁶ |

**(b) chain contro guards, per variante e braccio**

| Variante / stato | Entrambi | Solo chain | Solo guards | Nessuno | p |
|---|---:|---:|---:|---:|---:|
| main S0 | 50 | 0 | 0 | 10 | 1 |
| main Global | 51 | 0 | 0 | 9 | 1 |
| main R4-P0 | 50 | 0 | 0 | 10 | 1 |
| main R5-P1 | 50 | 0 | 0 | 10 | 1 |
| A_greedy S0 | 7 | 0 | 0 | 53 | 1 |
| A_greedy Global | 22 | 0 | 1 | 37 | 1 |
| A_greedy R4-P0 | 7 | 4 | 0 | 49 | 0,125 |
| A_greedy R5-P1 | 7 | 4 | 0 | 49 | 0,125 |
| S_search (S0 e tutti i bracci) | 60 | 0 | 0 | 0 | 1 |

## Lettura (solo quello che i numeri sostengono)

- **Struttura contro Qwen da solo:** sugli stessi 60 record la costruzione strutturata di main (guards o chain)
  batte il B0 direct, 50 contro 28 su S0. Gli episodi discordanti sono 23 contro 1 (p ≈ 3·10⁻⁶). Il vantaggio cresce
  con il numero di città: con 9–10 città B0 è 0/12, main guards Global 7/12.
- **Chain contro guards:** nessuna differenza su main e su S_search. Su A_greedy R4/R5 chain salva 4 episodi in più
  (4 a 0, p = 0,125, non significativo su questa scala).
- **Bracci di riparazione:** sugli S0 di main ogni braccio aggiunge al massimo 1 episodio. Su A_greedy Global salva
  15–16 episodi; R4/R5 con il profilo v3.4 ne salvano 0 (guards) o 4 (chain) e spendono circa sei volte le chiamate
  di Global, finendo soprattutto per `call_budget_exhausted`.
- **S_search:** risolve 60/60 con la sola estrazione del modello. Il risultato misura la qualità dell'estrazione e
  della ricerca deterministica, non la pianificazione del modello.

## Diagnosi offline: perché R4/R5 non salvano su A_greedy

Analisi a posteriori di tracce, ledger e richieste in `audit/`, fatta con interrogazioni puntuali e non con lo
script di analisi. Nessuna chiamata live e nessuna modifica al codice. È una spiegazione dei dati, non un
risultato preregistrato.

**Struttura del problema.** Su Trip l'unica decisione del modello è la città di ogni tappa. Durate, giorni di
inizio e fine e voli sono derivati. Il piano è quindi una permutazione: ogni città compare una sola volta.

**Scelta forzata.** Nel prompt di riparazione il modello vede tutte le città come candidate, ma le altre posizioni
restano fisse nel contesto. Sulle richieste `decide` di riparazione di A_greedy:

| Condizione / braccio | Richieste | Una sola città libera | Due | Tre o più | Risposta duplicata |
|---|---:|---:|---:|---:|---:|
| guards / R4-P0 | 579 | 312 | 200 | 67 | 3 |
| guards / R5-P1 | 579 | 306 | 211 | 62 | 2 |
| chain / R4-P0 | 562 | 121 | 121 | 320 | 4 |
| chain / R5-P1 | 560 | 187 | 170 | 203 | 7 |

"Città libera" vuol dire che non è già usata da un'altra tappa nel contesto. Con una sola città libera l'unico
valore senza duplicati è quello attuale.

**Tentativi invariati.** Esito dei tentativi di riparazione sugli episodi con S0 non valido, per numero di bersagli:

| Variante / condizione / braccio | 1 bersaglio: tentativi | invariati | accettati | 2 bersagli: tentativi | invariati | accettati |
|---|---:|---:|---:|---:|---:|---:|
| A_greedy / guards / R4-P0 | 144 | 139 | 5 | 218 | 106 | 76 |
| A_greedy / guards / R5-P1 | 337 | 236 | 75 | 121 | 74 | 26 |
| A_greedy / chain / R4-P0 | 171 | 94 | 53 | 6 | 6 | 0 |
| A_greedy / chain / R5-P1 | 252 | 146 | 58 | 16 | 6 | 0 |
| main / guards / R4-P0 | 10 | 10 | 0 | 55 | 14 | 36 |
| main / guards / R5-P1 | 66 | 46 | 18 | 27 | 2 | 24 |

- I bersagli sono sempre celle `city`.
- Con guards la chiusura invalidata contiene una o due celle `city`.
- Con chain, a parità di bersaglio, ne contiene spesso quattro o più, perché gli archi di accoppiamento allargano la
  chiusura. Il modello ha quindi più libertà, e questo è coerente con i 4 salvataggi in più di chain su A_greedy.
- `retire_unchanged` mette da parte la chiusura invariata, ma la successiva ha lo stesso vincolo.

**Bersaglio e causa.** La localizzazione punta alla cella in cui compare il FAIL, non alla sua causa. Esempio
(`trip_planning_example_1059`, A_greedy guards R4-P0):
- Budapest alla tappa 7 inizia il giorno 13, con la fiera nei giorni 12–13;
- il bersaglio è `city[7]`;
- la causa è l'ordine delle tappe precedenti, che fissa i giorni accumulati.

Per correggerlo bisogna spostare una città di più posizioni, cosa che una chiusura di una o due celle non permette.

**Effetto sugli stati finali.** Le riparazioni accettate riducono i FAIL: lo stato finale ha punteggio migliore di
S0 in 42 episodi su 53 (guards) e in 47 su 53 (chain), ma su guards nessuno arriva a zero.

**Global.** Global riscrive l'intero ordine con il feedback (`replan`), quindi può permutare liberamente: salva 16 e
15 episodi su 53.

**Lettura.** Su TravelPlanner la v3.4 riparava celle quasi indipendenti con domini ampi (hotel, ristoranti per
giorno). Su un dominio a permutazione la riparazione per singole celle è vincolata dalla regola di unicità. Lo
stand-in offline della v1.2 (`faulty_gold_repair`) ripara con la soluzione nota e aggira questo vincolo: su questo
punto non era un buon predittore della run live.

Interventi possibili, da valutare in un protocollo nuovo perché cambiano il codice:
- operatori di scambio o spostamento di una città;
- riapertura di tutte le tappe dal primo punto colpevole in poi;
- localizzazione a monte per i FAIL su `event_window`.

## Riproduzione (offline)

```
cd generalization
python3 -I -B experiments/analyze_np_trip_live_v1_3.py ../results/kernel_v1_live_np_trip_v1_3 > /tmp/np_trip_v1_3.json
```

Lo script legge solo `out/` e `results/kernel_v1_live_np_trip_fresh/test.json`. Non fa chiamate di rete e non usa
il modello.

## Verifica delle ipotesi fissate prima del lancio

Ipotesi in `docs/ipotesi_np_trip_v1_3_20261125.md` (repository principale, commit `e033fc4`), scritte prima del
lancio. Regole di lettura applicate come scritte: H1–H2 confermative (test dei segni, Holm su 2 test), le altre
esplorative a conteggio. Calcolo offline dall'output dello script di analisi, senza chiamate.

| Ipotesi | Esito | Dati |
|---|---|---|
| H1 struttura > modello da solo | **confermata** | S0 guards e chain contro B0: 23 a 1 in entrambi, p = 2,98·10⁻⁶ (Holm: 5,96·10⁻⁶) |
| H2 main > A_greedy, ≥ 25 episodi, A_greedy ⊂ main (≤ 2 eccezioni) | **confermata** | differenza minima 28 (guards Global 51 vs 23); solo-main/solo-A_greedy: 29/1, 43/0, 43/0 (guards), 30/1, 39/0, 39/0 (chain); p massimo 5,8·10⁻⁸; 1 sola eccezione per braccio Global, 0 per R4/R5 |
| H3 in main la riparazione ha poco margine (≤ 3 salvati) | **confermata** | salvati: Global 1, R4-P0 0, R5-P1 0 in guards e in chain |
| H4 in A_greedy 0–15 salvati per braccio, Global ≥ R4/R5 | **smentita sul primo punto** (intervallo), confermata sul secondo | Global salva 16 su guards (fuori di 1 dall'intervallo), 15 su chain; R4/R5 0 (guards) e 4 (chain); Global ≥ R4/R5 sempre, con differenza a favore di Global |
| H5 chain ≥ guards ovunque, differenza ≤ 5 | **smentita sul primo punto**, confermata sul secondo | A_greedy Global: chain 22, guards 23 (1 episodio, p = 1); altrove chain = guards o chain +4 (A_greedy R4/R5, p = 0,125); l'effetto c'è solo in A_greedy, come atteso |
| H6 S_search ≥ 58/60, exact match ≤ kernel_pass | **confermata** | 60/60, exact match 60/60 |
| H7 nessun exact match senza kernel_pass | **confermata** | 0 discordanze in ogni riga tentata; nessun piano da controllare a mano |
| H8 ≥ 2/3 dei fallimenti di main con ≥ 8 città, causa prevalente il budget | **confermata** | 7/9 (Global) e 7/10 (R4/R5) con ≥ 8 città; S0 non riusciti: 6 `budget_exhausted`, 4 `no_alternative` |
| H9 run pulita, 4.000–8.500 chiamate, 3–4 ore | **confermata** | replay identico, 0 incerti, 4.947 chiamate, circa 3 h 20 min |

I due esiti sfavorevoli (H4, H5) si riportano come smentite secondo le regole, senza riformularli. Entrambi sono
scarti di un episodio e non cambiano la lettura: la riparazione selettiva non si trasferisce a un dominio a
permutazione, chain non cambia main.

Ritentativi dopo HTTP 429: il trasporto prevede fino a 3 ritentativi per rate limit
(`live/transport.py`, `rate_limit_retries=3`), perché un 429 non è un POST elaborato; il comportamento è nel codice
autorizzato (`code_sha256`). Il protocollo descrive solo il ritentativo prima dell'invio: la descrizione era
incompleta, non c'è scostamento dal codice congelato.
