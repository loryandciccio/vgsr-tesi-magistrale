# Qwen blocco 2 — nuova esecuzione completata

Manifest canonico: `7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b`.
Protocollo: `protocols/qwen_block2_resilient_v1/block_2_103.json`; branch `fix/repair-envelope-v31`.
Richiesta del proprietario: ripetere dall’inizio le 103 query con timeout e retry aumentati, conservando le evidenze precedenti.

## Esito e copertura

Avvio: 2026-11-18T18:33:00.959139+01:00; fine: 2026-11-19T03:59:59.708971+01:00 (Europe/Rome, UTC+1). Durata 34018.750 secondi, circa 9 ore e 27 minuti. PID runner 16652; supervisore 16651; caffeinate 16653. Exit code 0. Il lock Qwen è rilasciato.
103/103 query complete come flusso del runner, zero parziali, zero mai avviate. Completamento non significa che tutte le condizioni abbiano consegnato un piano o superato il verificatore.
16 export salvati e verificati, ciascuno con 1.000 posizioni originali. Piani vuoti per righe fuori dal blocco o senza consegna. `coverage.json` riporta conteggi, indici e hash per ciascun export.

## Trasporto e costi

5.093 dispatch logici, 5.093 tentativi fisici, 5.093 risposte HTTP 200; zero errori, zero retry, zero uncertain e zero tentativi privi di artefatto terminale.
Configurazione: lab-qwen38, temperatura zero, thinking richiesto off, concorrenza uno; connessione 240 s, lettura per I/O 900 s, massimo 1.200 s per tentativo. Sei tentativi al massimo, separati da 30 s, soltanto con mancato invio HTTP attestato in fase connect. Nessun retry possibile per POST incerti, HTTP, TLS o interruzioni. Scadenza logica 7.350 s e scadenze interne coerenti.
Non essendoci stati fallimenti di trasporto, questo run non dimostra che l’aumento dei retry o dei timeout sia stato necessario o sufficiente a risolvere il precedente disservizio.
Usage server: 36,001,431 token input e 999,236 output; nessun valore mancante in questi campi. Reasoning token assenti nelle 5.093 risposte: non sono uno zero misurato. Output riservato nei dispatch logici: 9,119,232, contro il tetto 31.008.768. Somma delle latenze HTTP: 33757.648 s.
Finish reason delle risposte: {'stop': 5086, 'length': 7}. Le risposte incomplete restano conservate; non sono equiparate a errori di connessione o ritentate.

## Risultati operativi

| Condizione iniziale | Piani consegnati / 103 | RECOVERED operativo / 103 | Consegnati non valutati |
| --- | ---: | ---: | ---: |
| B0 | 103 | 0 | 12 |
| D-fixed | 91 | 0 | 0 |
| D-chain | 91 | 62 | 0 |
| D-auto | 90 | 61 | 0 |
| D-fixed-nc | 74 | 0 | 0 |
| D-chain-nc | 78 | 0 | 0 |

Repair: 29 stati iniziali eleggibili D-chain e 29 D-auto; tutti i cinque bracci osservati per ciascuno. I due stati della stessa query non sono unità indipendenti.

| Condizione | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-chain | 19/29 | 18/29 | 20/29 | 21/29 | 0/29 |
| D-auto | 22/29 | 22/29 | 22/29 | 20/29 | 0/29 |

Il confronto primario D-auto R5/globale ha 20 vittorie, zero sconfitte e 9 pareggi; p esatto bilaterale 0,0000019073. R5/R4 su D-auto: 2 vittorie, 4 sconfitte, 23 pareggi, p=0,6875. Questi dati non dimostrano una superiorità di R5 rispetto a R4. D-chain resta un endpoint distinto.
Questi sono risultati del verificatore operativo, non score ufficiali. I limiti già documentati del parser/verificatore, inclusi formato globale e lookup di liste, impediscono di attribuire gli zeri di B0/globale alla sola capacità del modello. I risultati dettagliati e i costi per query/braccio sono in `operational-analysis.json`.

## Provenienza e conservazione

Il run originale `76a8f5284b0bc205badca6209020f0405fd8770f43e44585a1f0bbebb61e8aa8` rimane integralmente conservato: 4 query complete, una parziale, 98 mai avviate, 227 risposte e due fallimenti pre-invio. La nuova esecuzione non cancella quella osservazione e non rinnova l’indipendenza del test. È un rerun descrittivo; il primo run non viene sommato come replica indipendente né inserito silenziosamente nella raccolta v3 originaria.
Rispetto al primo blocco sono invariati query/order assegnati a questo blocco, matrice, prompt, modello, reasoning richiesto e budget di generazione; cambia esplicitamente la politica di trasporto. Nessun artefatto del blocco 1 o di GLM è stato modificato da questa attività.

## Verifiche e file creati

29 test offline pertinenti passati. Verificati manifest ricostruito, 116 hash sorgenti (114 originari più due script isolati), dataset pinned, campione e ordine, lock e directory nuova prima dell’avvio. Verifica finale indipendente: 90.209 hash del run; 5.093 ledger terminali; 16 export, hash, ordine 1–1.000 e padding; sorgenti e dataset ancora identici; 4.051 hash del vecchio run ancora identici. `git -c core.whitespace=-blank-at-eof diff --cached --check` passa. Si conserva una riga vuota finale nello script di trasporto già congelato, evitando di alterare gli hash dei sorgenti usati nel run.
Nuovi file di questa attività:
- `scripts/qwen_block2_resilient.py`
- `scripts/qwen_block2_resilient_transport.py`
- `tests/test_qwen_block2_resilient.py`
- `protocols/qwen_block2_resilient_v1/block_2_103.json`
- `docs/qwen_block2_resilient_v1_20261118.md`
- Directory locali di run e supervisione legate al nuovo hash: risposte, ledger, log, launch/exit/finalization, analisi operativa, audit trasporto, 16 export, copertura, verifica indipendente e indici SHA-256.

I 114 sorgenti congelati e i manifest precedenti non sono stati modificati. Nessun Official Evaluator o blocco 3. Nessun probe o smoke test aggiuntivo durante la preparazione/esecuzione del rerun. Su richiesta successiva del proprietario vengono versionati e pubblicati soltanto i nuovi script, test, protocollo e report con metriche aggregate; dataset, raw e ledger restano locali.

`run-artifact-sha256.json` indicizza tutti gli artefatti del run. `analysis-artifact-sha256.json` indicizza tutti gli altri prodotti della supervisione salvo se stesso. `independent-verification.json` conserva i riscontri indipendenti.

## Metriche versionate e percorsi locali

[Metriche aggregate JSON](qwen_block2_resilient_20261119.metrics.json), inclusi costi per condizione/braccio, contrasti appaiati, copertura export, audit trasporto e provenienza del run precedente.

Il nuovo protocollo è descritto in Qwen blocco 2 — trasporto esteso. I nomi dei file di analisi citati sopra si riferiscono alla directory locale `results/rq0/final_test/7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b-supervision/offline-analysis`; i grezzi sono in `results/rq0/final_test/7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b`. Gli indici SHA-256 rimangono locali e i loro hash sono riportati nel JSON versionato.
