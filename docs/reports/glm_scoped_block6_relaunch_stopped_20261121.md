# GLM scoped — rilancio del blocco 6, arresto per timeout incerto del 21 novembre 2026

Il rilancio completo del blocco 6, autorizzato dopo l'arresto per HTTP 429
(report), si è **arrestato alla
diciassettesima query** per un timeout incerto. Exit code **2**, processo dalle
**11:14:02 alle 13:21:06 CET**. Il run non è stato ripreso, resettato né
rilanciato; tutti gli artefatti sono conservati.

## Protocollo e avvio

Manifest `protocols/glm308_scoped_resilient_v1_seed42/block_6_51_relaunch.json`,
SHA-256 canonico `160ccb471272719af177e872d1d8f7ea744d85fb0e1ca740c9ffd9e04b209860`.
Rispetto al manifest consumato `f0f0d9da…9ed1` differiscono solo `version`
(`tp-glm308-scoped-block6-relaunch-long-deadlines-v1`) e `code_sha256` (il
runner `scripts/glm_scoped_block6_relaunch_resilient.py` sostituisce
`glm_scoped_block6_resilient.py`). Righe, ordine, offset 257, condizioni,
politica di trasporto e massimi (7.293 / 14.586 / 15.353.856) sono identici.
Nuova directory di run e nuovo ledger; il run consumato resta intatto.

Prima del live: una POST di smoke GLM (11:11:31, `OK`, `stop`, 24/3 token,
1,44 s, un tentativo, record in `results/metadata/glm_smoke_20261121.jsonl`),
verifica offline del manifest superata, 61 test offline dei blocchi 2–6 e del
rilancio superati, lock GLM libero, nessun processo Qwen/GLM attivo. Unico
avvio con `with_lab_keychain.py glm`: supervisore PID 24609, runner 24611,
caffeinate 24612.

## Arresto

| Voce | Valore |
| --- | --- |
| Query complete | 16 / 51 |
| Query arrestata | riga 420, posizione 17, D-auto, nodo `bundle:02` |
| Query non iniziate | 34 |
| Chiamate logiche / tentativi fisici | 650 / 650 |
| Risposte riuscite | 649 |
| Failure | 1: timeout in `read_headers`, richiesta inviata, **uncertain** |
| Retry | 0 |

La chiamata 000650 è partita alle 13:06:05; dopo 900,07 s di lettura delle
intestazioni senza alcun byte ricevuto il trasporto ha chiuso con
`timeout`. Non si sa se il server abbia ricevuto ed elaborato la richiesta,
quindi la policy congelata non la ritenta e il runner si ferma con
`systemic_error: timeout`. La riga 98, su cui si era arrestato il primo
tentativo, questa volta è stata completata.

**Nessuna attività concorrente osservata:** fra le 12:50 e le 13:25 nessun
altro run ha scritto in `results/` e non era attivo alcun processo Qwen o GLM
oltre al runner. La causa del silenzio di 900 s non è attestata.

## Esiti parziali (16 query, non un campione)

RECOVERED dell'Operational Verifier: D-chain 14, D-auto 12, B0 / D-fixed /
D-chain-nc / D-fixed-nc 0. La riga 49 è ineleggibile per interpretazione
incompleta. Questi numeri non entrano nel cumulativo: il confronto resta quello
dei blocchi 1–5 (257 query).

## Conservazione

Raw in `results/rq0/glm308_scoped_resilient_v1_seed42/160ccb47…9860/` (11.728
file, inventario SHA-256 `23c904d3…2d87` identico prima e dopo l'analisi). In
`results/rq0/glm308_scoped_resilient_analysis/160ccb47…9860/` ci sono l'analisi
operativa dell'analizzatore comune (socket bloccate), l'inventario raw e
`stop-incident.json`, copiato anche nella directory di lancio e in
`scripts/glm_offline/block6_relaunch_supervision/evidence/`. Diagnostica
derivata ed export non generati: l'analizzatore derivato richiede un run
completo.

## Conseguenze

Anche il manifest `160ccb47…9860` è consumato. Con due arresti di trasporto
consecutivi (429 alle 05:09, timeout silenzioso alle 13:21) le 35 query non
completate richiedono un nuovo protocollo, un nuovo ledger e una nuova
autorizzazione. Prima di un altro tentativo conviene decidere se ripartire da
tutte le 51 righe o solo dalle 35 mancanti, e se il timeout incerto di un
singolo nodo debba continuare a fermare l'intero blocco.
