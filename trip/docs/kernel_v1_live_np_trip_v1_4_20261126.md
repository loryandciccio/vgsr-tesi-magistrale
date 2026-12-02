# Run live NATURAL PLAN Trip v1.4 (25–26/11/2026)

Esperimento live preregistrato del kernel di verifica su NATURAL PLAN Trip con Qwen del laboratorio, su 60 record di
test nuovi. Configurazione della v1.3 (main, A_greedy, S_search; direct, guards, chain; Global, R4-P0, R5-P1; profilo
v3.4) con due mosse nuove accese in R4/R5: lo scambio in caso di collisione (F1, `swap_on_collision`) e l'escalation
per suffisso (F2, `suffix_escalation`). Il profilo vecchio non è stato rieseguito: il confronto con la v1.3 è tra
campioni diversi. È un risultato su piccola scala (60 istanze), non una stima sul benchmark intero.

## Identità della run

| Voce | Valore |
|---|---|
| Protocollo | `generalization/protocols/kernel_v1/protocol_live_np_trip_v1_4.frozen.json` |
| sha256 canonico (nominato dall'autorizzazione) | `490d6b4daecc58a09cd50a2c0e94c56720dceec06f57cc188e3c259c5fe30645` |
| sha256 dei byte del file | `d3ab9dfd9d88a5aae6466fb165e1f0673d2b59b33788170edb015176c76b103c` |
| code_sha256 | `e8415b373cdeaf45453e6568fa8b5fff8a67746b33a7b0d6588fa0ad9f4f070c` |
| Commit | `6226659` (branch `repair-permutations`) |
| Dati di test | 60 record, sha256 `affa012f…` (uguale a `split.data_sha256`) |
| Modello | `lab-qwen38`, temperatura 0, thinking disattivato, concorrenza 1 |
| Autorizzazione | Lorenzo Cozzolino, 2026-11-25, prima del lancio |
| Cartella | `results/kernel_v1_live_np_trip_v1_4/` (non versionata) |
| Durata | lancio 22:44:45, ultima risposta 01:44:13, `report.json` 02:03:50 (circa 3 h 19 min) |

Prima del lancio:
- una GET `/v1/models` con lo script revisionato `scripts/probe_lab_models.py`: HTTP 200,
  0,17 s, nessuna generazione;
- controlli offline: worktree pulito al commit congelato, nessuna altra `run_live`, hash uguali a quelli
  autorizzati, cartella dei risultati inesistente.

**Prova offline prima del freeze, ridotta.** La prova della bozza è stata fatta solo con lo stand-in `oracle`
(6.419 chiamate, replay identico). Gli altri stand-in sono stati fermati: servivano solo a
contare chiamate meccaniche. Il tetto viene dal caso peggiore per episodio.

## Infrastruttura

- `status: completed`, `replay_identical: true`, `halted: null`.
- 5.679 chiamate logiche (tetto 20.000; stima 5.000–6.000), 5.794 tentativi fisici, 5.679 risposte riuscite.
- `uncertain: 0`, `attempts_without_outcome: 0`, `attested_not_sent: 0`.
- 115 tentativi falliti, tutti HTTP 429 (rate limit), su 110 chiamate:
  - 105 chiamate con un fallimento;
  - 5 con due.

  Tutte riuscite dopo una pausa di 20 s (trasporto v2). Nei primi minuti il 429 arrivava esattamente ogni 40
  chiamate: sembra una finestra fissa del server.
- Unità di input 5.266.630, di output 88.128: campi del server, non token verificati.
- Ripartizione delle chiamate (somma 5.679):

  | Voce | Chiamate |
  |---|---:|
  | Estrazione condivisa (60 per variante) | 180 |
  | main: costruzione direct / guards / chain | 60 / 820 / 819 |
  | main: riparazione (tutti i bracci) | 823 |
  | A_greedy: costruzione guards / chain | 270 / 272 |
  | A_greedy: riparazione (tutti i bracci) | 2.435 |
  | S_search: costruzione e riparazione | 0 |

- Estrazione: 0 fallite su 60 in ogni variante.

## Il campione

I 60 record della v1.4 hanno più viaggi lunghi della v1.3: 28 con 8 o più città, contro 19.

| Città | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| v1.4 | 6 | 10 | 5 | 5 | 6 | 13 | 4 | 11 |
| v1.3 | 8 | 7 | 14 | 6 | 6 | 7 | 6 | 6 |

Per questo gli S0 cambiano tra le due run anche dove il codice è lo stesso: main guards scende da 50 a 45, A_greedy
sale da 7 a 12, B0 scende da 28 a 19.

## Successo consegnato (primario)

Successo consegnato: `kernel_pass` dello stato finale ed `export_roundtrip.ok`. Per R4-P0 e R5-P1 ogni successo è
anche `CERTIFIED_UNDER_ASSUMPTIONS`; Global non certifica (`OPERATIONAL_PASS`).

| Variante | Condizione | S0 | Global | R4-P0 | R5-P1 |
|---|---|---:|---:|---:|---:|
| main | direct (B0) | 19/60 | 23/60 | n/a | n/a |
| main | guards | 45/60 | 46/60 | 45/60 | 45/60 |
| main | chain | 45/60 | 46/60 | 45/60 | 45/60 |
| A_greedy | guards | 12/60 | 27/60 | 14/60 | 13/60 |
| A_greedy | chain | 12/60 | 26/60 | 14/60 | 14/60 |
| S_search | guards | 60/60 | 60/60 | 60/60 | 60/60 |
| S_search | chain | 60/60 | 60/60 | 60/60 | 60/60 |

- **direct con R4/R5:** `unsupported_untracked_direct` su 60/60, 0 chiamate (casi non applicabili).
- Nessun episodio INCONCLUSIVE; nessun `kernel_pass` bloccato dal gate di consegna.

### Salvati dalla riparazione (S0 non valido, stato finale valido)

| Variante / condizione | Da riparare | Global | R4-P0 | R5-P1 |
|---|---:|---:|---:|---:|
| main / direct | 41 | 4 | n/a | n/a |
| main / guards | 15 | 1 | 0 | 0 |
| main / chain | 15 | 1 | 0 | 0 |
| A_greedy / guards | 48 | 15 | 2 | 1 |
| A_greedy / chain | 48 | 14 | 2 | 2 |

Chiamate di riparazione:

| Variante / condizione | Global | R4-P0 | R5-P1 |
|---|---:|---:|---:|
| main / guards | 30 | 180 | 180 |
| main / chain | 32 | 175 | 177 |
| main / direct | 49 | 0 | 0 |
| A_greedy / guards | 93 | 562 | 568 |
| A_greedy / chain | 94 | 558 | 560 |

Esiti di R4/R5 sugli episodi da riparare:

| Variante / condizione / braccio | salvati | call_budget_exhausted | wallet_insufficient_for_candidates | no_localizable_target |
|---|---:|---:|---:|---:|
| main / guards / R4-P0 | 0 | 15 | 0 | 0 |
| main / guards / R5-P1 | 0 | 15 | 0 | 0 |
| main / chain / R4-P0 | 0 | 13 | 2 | 0 |
| main / chain / R5-P1 | 0 | 12 | 3 | 0 |
| A_greedy / guards / R4-P0 | 2 | 45 | 0 | 1 |
| A_greedy / guards / R5-P1 | 1 | 45 | 0 | 2 |
| A_greedy / chain / R4-P0 | 2 | 36 | 10 | 0 |
| A_greedy / chain / R5-P1 | 2 | 36 | 10 | 0 |

I FAIL residui più frequenti su A_greedy sono ancora `event_window` e `direct_flight`.

### Costruzione (S0)

- **main guards e chain:** 45 `complete`, 12 `budget_exhausted`, 3 `no_alternative`, esiti identici tra le due
  condizioni.
- **main, fallimenti:** tutti i 14–15 episodi non riusciti, per ogni braccio, hanno 8 o più città.
- **S_search:** 60 `complete` senza chiamate al modello.

## Le mosse nuove nelle tracce

Dalle tracce di R4-P0 e R5-P1, sugli episodi da riparare. I tentativi sono le righe con `accepted`.

| Variante / condizione / braccio | Tentativi | Invariati | Quota v1.4 | Quota v1.3 | Scambi applicati | Escalation (accettate) |
|---|---:|---:|---:|---:|---:|---:|
| A_greedy / guards / R4-P0 | 261 | 125 | 48 % | 68 % | 1 | 43 (10) |
| A_greedy / guards / R5-P1 | 293 | 138 | 47 % | 68 % | 0 | 56 (23) |
| A_greedy / chain / R4-P0 | 127 | 46 | 36 % | 56 % | 0 | 9 (6) |
| A_greedy / chain / R5-P1 | 211 | 123 | 58 % | 57 % | 0 | 32 (5) |
| main / guards / R4-P0 | 93 | 23 | 25 % | 37 % | 1 | 4 (2) |
| main / guards / R5-P1 | 109 | 30 | 28 % | 52 % | 0 | 13 (12) |
| main / chain / R4-P0 | 28 | 10 | 36 % | 25 % | 0 | 0 |
| main / chain / R5-P1 | 49 | 23 | 47 % | 63 % | 0 | 5 (0) |

### F1: lo scambio non è quasi mai scattato

- In tutta la run gli scambi applicati sono 2 e quelli saltati 0.
- Il modello vedeva l'opzione: ogni richiesta `decide` di riparazione di R4/R5 (2.960) portava la nota sullo
  scambio, con le città già usate e la loro posizione.
- Qwen ha scelto una città già usata solo in 21 richieste su 2.960 (0,7 %): 15 su A_greedy e 6 su main.
- Lo stand-in casuale della prova offline sceglieva invece tra tutte le città. Lì gli scambi scattavano spesso: la
  prova offline non prevedeva il comportamento del modello.

### F2: l'escalation scatta, ma salva poco

- Su A_greedy guards scatta in 40 (R4-P0) e 46 (R5-P1) episodi su 48.
- Parte in media dal 41–45 % del viaggio, nel 30–40 % dei casi dalla prima tappa: in quel caso è un replan dentro il
  wallet di R4/R5.
- È accettata in 10 casi su 43 (R4-P0) e 23 su 56 (R5-P1): riduce i FAIL ma raramente li azzera.
- Escalation rinunciate per costo (`suffix_unaffordable`): 10 e 5 su A_greedy guards, 1 e 4 su chain.
- Su main l'escalation parte in media al 75 % del viaggio, cioè vicino alla fine.

## Exact match ufficiale (secondario)

Calcolato offline sulle esportazioni, verificato riga per riga con `parity/natural_plan_check.py:official_score`,
mai usato come feedback.

- **0 casi** di exact match senza `kernel_pass`.
- **4 casi per braccio** di `kernel_pass` senza exact match:
  - 3 su S_search (`trip_planning_example_1450`, `_1470`, `_982`);
  - 1 su main guards e chain (`_982`, lo stesso piano di S_search).
- Li ho controllati a mano sul prompt (voli diretti, durate, finestre degli eventi, giorni totali): sono tutti
  piani alternativi validi, diversi dal gold.
- Exact match per S0: B0 19, main guards e chain 44, A_greedy 12, S_search 57.

## Confronti a coppie per episodio

Test dei segni esatto a due code sui discordanti.

**(a) B0 contro main guards e chain**

| Confronto | Entrambi | Solo B0 | Solo struttura | Nessuno | p |
|---|---:|---:|---:|---:|---:|
| B0 vs guards S0 | 17 | 2 | 28 | 13 | 8,7·10⁻⁷ |
| B0 vs guards Global finale | 18 | 1 | 28 | 13 | 1,1·10⁻⁷ |
| B0 vs guards R4-P0 / R5-P1 finale | 17 | 2 | 28 | 13 | 8,7·10⁻⁷ |
| B0 vs chain S0 | 17 | 2 | 28 | 13 | 8,7·10⁻⁷ |
| B0 vs chain Global finale | 18 | 1 | 28 | 13 | 1,1·10⁻⁷ |
| B0 vs chain R4-P0 / R5-P1 finale | 17 | 2 | 28 | 13 | 8,7·10⁻⁷ |

**(b) chain contro guards**

| Variante / stato | Entrambi | Solo chain | Solo guards | Nessuno | p |
|---|---:|---:|---:|---:|---:|
| main S0, Global, R4-P0, R5-P1 | 45 (46 Global) | 0 | 0 | 15 (14) | 1 |
| A_greedy S0 | 12 | 0 | 0 | 48 | 1 |
| A_greedy Global | 26 | 0 | 1 | 33 | 1 |
| A_greedy R4-P0 | 14 | 0 | 0 | 46 | 1 |
| A_greedy R5-P1 | 13 | 1 | 0 | 46 | 1 |
| S_search (tutti) | 60 | 0 | 0 | 0 | 1 |

**(c) main contro A_greedy (H2) e Global contro R4/R5 (H6)**

| Confronto | Entrambi | Solo primo | Solo secondo | Nessuno | p |
|---|---:|---:|---:|---:|---:|
| main vs A_greedy, guards Global | 26 | 20 | 1 | 13 | 2,1·10⁻⁵ |
| main vs A_greedy, guards R4-P0 | 14 | 31 | 0 | 15 | 9,3·10⁻¹⁰ |
| main vs A_greedy, guards R5-P1 | 13 | 32 | 0 | 15 | 4,7·10⁻¹⁰ |
| main vs A_greedy, chain Global | 26 | 20 | 0 | 14 | 1,9·10⁻⁶ |
| main vs A_greedy, chain R4-P0 / R5-P1 | 14 | 31 | 0 | 15 | 9,3·10⁻¹⁰ |
| A_greedy guards: Global vs R4-P0 | 14 | 13 | 0 | 33 | 2,4·10⁻⁴ |
| A_greedy guards: Global vs R5-P1 | 13 | 14 | 0 | 33 | 1,2·10⁻⁴ |
| A_greedy chain: Global vs R4-P0 / R5-P1 | 14 | 12 | 0 | 34 | 4,9·10⁻⁴ |
| main (guards e chain): Global vs R4-P0 / R5-P1 | 45 | 1 | 0 | 14 | 1 |

## Confronto con la v1.3 (campioni diversi, senza test)

| Variante / condizione / braccio | v1.3 S0 → finale | v1.3 salvati | v1.4 S0 → finale | v1.4 salvati | Chiamate v1.3 → v1.4 |
|---|---|---|---|---|---|
| main / direct / Global | 28 → 30 | 2/32 | 19 → 23 | 4/41 | 39 → 49 |
| main / guards / Global | 50 → 51 | 1/10 | 45 → 46 | 1/15 | 22 → 30 |
| main / guards / R4-P0 | 50 → 50 | 0/10 | 45 → 45 | 0/15 | 120 → 180 |
| main / guards / R5-P1 | 50 → 50 | 0/10 | 45 → 45 | 0/15 | 120 → 180 |
| A_greedy / guards / Global | 7 → 23 | 16/53 | 12 → 27 | 15/48 | 95 → 93 |
| A_greedy / guards / R4-P0 | 7 → 7 | 0/53 | 12 → 14 | 2/48 | 579 → 562 |
| A_greedy / guards / R5-P1 | 7 → 7 | 0/53 | 12 → 13 | 1/48 | 579 → 568 |
| A_greedy / chain / Global | 7 → 22 | 15/53 | 12 → 26 | 14/48 | 91 → 94 |
| A_greedy / chain / R4-P0 | 7 → 11 | 4/53 | 12 → 14 | 2/48 | 562 → 558 |
| A_greedy / chain / R5-P1 | 7 → 11 | 4/53 | 12 → 14 | 2/48 | 560 → 560 |
| S_search (tutti) | 60 → 60 | — | 60 → 60 | — | 0 → 0 |

Le righe di main chain sono uguali a main guards in entrambe le run, tolte poche chiamate.

## Verifica delle ipotesi fissate prima del lancio

Ipotesi in `docs/ipotesi_np_trip_v1_4_20261125.md` (commit `cd27769`), regole applicate come scritte: H1–H2
confermative (Holm su 2 test), le altre esplorative.

| Ipotesi | Esito | Dati |
|---|---|---|
| H1 struttura > B0 | **confermata** | guards e chain S0 contro B0: 28 a 2, p = 8,7·10⁻⁷ (Holm 1,7·10⁻⁶) |
| H2 main > A_greedy, ≥ 20 episodi | **confermata sulla direzione, smentita sulla soglia** | significativa in ogni braccio e condizione (p massimo 2,1·10⁻⁵); differenza minima 19 (guards Global: 46 contro 27), sotto la soglia di 20 di un episodio; A_greedy quasi sottoinsieme di main (al più 1 eccezione) |
| H3 R4/R5 salvano chiaramente di più su A_greedy | **smentita** | chain: 2/48 = 4,2 % per entrambi i bracci, non sopra il 7,5 % della v1.3; guards: 2/48 (4,2 %) e 1/48 (2,1 %), sotto la soglia del 10 % |
| H4 tentativi invariati almeno dimezzati | **non conclusiva** | guards 48 % e 47 % (da 68 %), chain 36 % e 58 % (da 56–57 %): nessuno sotto metà, ma 3 casi su 4 sotto le soglie di smentita |
| H5 meno scambi con chain che con guards | **non conclusiva** | scambi applicati: guards 1 e 0, chain 0 e 0; nessuno saltato. Lo scambio non si è quasi mai attivato in nessuna condizione |
| H6 Global ≥ R4/R5 | **confermata** | A_greedy: Global salva 15/14 contro 1–2 (p ≤ 4,9·10⁻⁴ a favore di Global); main: 1 contro 0 |
| H7 main: al più 3 salvati | **confermata** | Global 1, R4/R5 0 |
| H8 S_search ≥ 58/60, exact match ≤ kernel_pass | **confermata** | 60/60, exact match 57/60 |
| H9 nessun exact match senza kernel_pass | **confermata** | 0 casi; i 3 piani con `kernel_pass` ed exact match 0, controllati a mano, sono alternative valide |
| H10 chain contro guards | **confermata** | main e S_search: differenza 0; A_greedy R4-P0 14 = 14, R5-P1 14 contro 13 |
| H11 run pulita | **confermata** | replay identico, 0 incerti, nessun arresto, 5.679 chiamate, circa 3 h 20 min |

Gli esiti sfavorevoli (H2 sulla soglia, H3) si riportano come smentite, senza riformularli.

## Lettura (solo quello che i numeri sostengono)

- **Le mosse nuove non hanno sbloccato la riparazione selettiva su Trip.** R4/R5 salvano 1–2 episodi su 48 in
  A_greedy (v1.3: 0 e 4 su 53), con le stesse chiamate di prima, circa sei volte quelle di Global. Global salva
  14–15 episodi su 48.
- **F1 non si attiva con Qwen.** Il modello, pur sapendo di poter scegliere una città già usata, lo fa nello 0,7 %
  delle richieste. Il blocco della v1.3 non è solo meccanico: dipende anche da come il modello usa l'opzione.
- **F2 si attiva spesso** e riduce i tentativi invariati su guards (da 68 % a 47–48 %), ma le ricostruzioni del
  suffisso raramente arrivano a zero FAIL entro il budget di 12 chiamate.
- **Struttura contro B0** e **main contro A_greedy** si replicano sui record nuovi. Chain resta uguale a guards.
- **S_search** risolve 60/60 con la sola estrazione del modello.

## Riproduzione (offline)

```
cd generalization
python3 -I -B experiments/analyze_np_trip_live_v1_4.py ../results/kernel_v1_live_np_trip_v1_4 ../results/kernel_v1_live_np_trip_v1_3 > /tmp/np_trip_v1_4.json
```

Lo script legge solo `out/` delle due run e i loro `test.json`; nessuna chiamata di rete, nessun modello. Il
conteggio delle note di scambio e delle città già usate (F1) viene da un'interrogazione puntuale di `audit/*/request.json`
e del ledger, non dallo script.
