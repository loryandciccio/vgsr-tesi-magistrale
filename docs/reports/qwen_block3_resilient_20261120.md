# Qwen blocco 3: prima esecuzione con trasporto esteso, completata

Manifest canonico: `d1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e`.
Protocollo: `protocols/qwen_block3_resilient_v1/block_3_102.json`; branch `fix/repair-envelope-v31`.
Deriva dal manifest v3 `protocols/qwen308_v3_seed42/block_3_102.json`
(`ae533378c792301fde798090a0885622bb02c5d69f14cf59c0803ef36873cf9d`). Quel manifest non è mai stato lanciato: resta invariato, non è stato eseguito e la sua directory di run non esiste.
Su autorizzazione del proprietario del 19 novembre 2026 è stato eseguito soltanto il blocco 3 (102 query), alle stesse condizioni del blocco 2 rieseguito.

## Esito e copertura

Avvio: 2026-11-19T20:38:55+01:00; fine: 2026-11-20T04:29:12+01:00 (Europe/Rome). Durata circa 28.217 secondi, cioè 7 ore e 50 minuti. PID: runner 52469, supervisore 52467, caffeinate 52470. Exit code 0. Il lock Qwen è stato rilasciato.
Il runner ha completato il flusso per tutte le 102 query pianificate: nessuna query parziale, nessuna mai avviata, denominatore 102. Che il flusso sia completo non significa che ogni condizione abbia consegnato un piano o superato il verificatore.
Sono stati salvati e verificati 16 export (sei condizioni iniziali e dieci bracci di repair), ognuno con le 1.000 posizioni originali. Il piano è vuoto per le righe fuori dal blocco e per quelle senza consegna. `coverage.json` riporta conteggi, indici e hash di ogni export.

## Trasporto e costi

4.241 dispatch logici, 4.241 tentativi fisici e 4.241 risposte HTTP 200. Zero errori, retry, `uncertain` e tentativi senza artefatto terminale; 4.241 ledger in stato `completed`.
Configurazione: lab-qwen38, temperatura zero, thinking richiesto off, concorrenza uno. Il trasporto è quello esteso del blocco 2: connessione 240 s, lettura per operazione I/O 900 s, massimo 1.200 s per tentativo, al più sei tentativi separati da 30 s. Il retry è ammesso solo quando il mancato invio HTTP è attestato in fase connect. Il **blocco 1 usa invece il trasporto v3 originale** (120/480/600 s, al più due tentativi). Non ci sono stati fallimenti di trasporto, quindi questo run non dimostra che l'estensione di timeout e retry sia stata necessaria.
Usage riportato dal server: 28.491.638 token di input e 856.474 di output, senza valori mancanti. I reasoning token mancano in tutte le 4.241 risposte: sono un dato assente, non uno zero misurato. Output riservato nei dispatch logici: 7.438.848, contro il tetto di 30.707.712. Somma delle latenze HTTP: 28.005,790 s.
Finish reason: `stop` 4.219, `length` 22. Le risposte troncate sono conservate; non vengono equiparate a errori di connessione né ritentate.
Nell'analisi dettagliata mancano i token di costruzione di D-fixed, D-chain e delle varianti nc. Lo stesso limite dell'analizzatore era presente nel blocco 2. Per chiamate, output riservato e latenza HTTP i dati sono completi, e l'usage fisico completo è nell'audit di trasporto.

## Risultati operativi

| Condizione iniziale | Piani consegnati / 102 | RECOVERED operativo / 102 | Consegnati non valutati |
| --- | ---: | ---: | ---: |
| B0 | 101 | 0 | 15 |
| D-fixed | 85 | 0 | 0 |
| D-chain | 85 | 65 | 0 |
| D-auto | 84 | 62 | 0 |
| D-fixed-nc | 69 | 0 | 0 |
| D-chain-nc | 72 | 2 | 0 |

Repair: 20 stati iniziali eleggibili per D-chain e 22 per D-auto; per ciascuno sono stati osservati tutti e cinque i bracci. I due stati della stessa query non sono unità indipendenti.

| Condizione | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-chain | 17/20 | 16/20 | 17/20 | 17/20 | 1/20 |
| D-auto | 18/22 | 17/22 | 18/22 | 17/22 | 0/22 |

Confronto primario D-auto R5 contro globale: 17 vittorie, nessuna sconfitta e 5 pareggi; p esatto bilaterale 0,0000153; bootstrap appaiato al 95% [0,59; 0,91]. Il risultato non cambia contando come non recuperi gli stati mancanti, perché non ce ne sono. In media per stato, R5 usa 1,73 chiamate, 16.384 token riservati, 5.204 token di output e 68,3 s di HTTP in meno del globale.
R5 contro R4 su D-auto: nessuna vittoria, una sconfitta, 21 pareggi, p=1,0. Su D-chain: una vittoria, una sconfitta, 18 pareggi. Questi dati non mostrano differenze tra i bracci selettivi; R5 consuma meno di R4 (D-auto: in media 4,27 chiamate e 8.192 token riservati, contro 7,64 e 11.101). Costi per condizione e braccio e traiettorie per query sono in `operational-analysis.json`.
Costruzione, contrasti appaiati su 102 query: D-chain contro D-fixed 65/0/37; D-chain contro D-chain-nc 63/0/39; D-auto contro D-chain 7/10/85 (p=0,63). L'interazione struttura × contesto riportata dal runner è 0,618.
Sono esiti del verificatore operativo, non score ufficiali; l'Official Evaluator non è stato usato. I limiti già documentati del parser e del verificatore (formato globale, lookup di liste) impediscono di attribuire gli zeri di B0 e del globale alla sola capacità del modello. Il recupero del globale su D-chain (1/20) è un singolo caso.

## Provenienza e conservazione

Rispetto al parent v3 restano invariati le 102 query, l'ordine seed 42, l'offset 206, la matrice, i prompt, il verificatore, il modello, il reasoning richiesto e i budget di generazione. Le query sono disgiunte dai blocchi 1 e 2 e, insieme a quelli, coprono tutte le 308 righe di tre giorni. Il confronto ricorsivo col parent mostra differenze solo in politica di trasporto, `max_transport_attempts`, `retry`, versione, `evaluation_scope`, `derived_from_manifest_sha256` e nei due hash degli script isolati.
Il codice e i report dei blocchi 1 e 2 non hanno guidato modifiche a parser, grounding, prompt o politiche di repair. Nessun artefatto del blocco 1, del blocco 2 o di GLM è stato toccato. Il run GLM attivo nello stesso periodo era un processo separato, con lock, credenziale e directory propri.

## Verifiche e file creati

Prima dell'avvio:
- 13 test offline passati, con la rete bloccata (7 del blocco 3 e 6 del blocco 2).
- Manifest ricostruito identico; 116 hash dei sorgenti verificati (114 originali più due script isolati).
- Dataset pinned verificato; directory del run e del parent assenti; lock Qwen libero.

Verifica finale indipendente:
- 75.351 hash del run; 4.241 ledger terminali.
- 16 export con indici 1–1.000 e padding vuoto fuori dal blocco.
- Ordine delle query corretto; sorgenti e dataset ancora identici.

Nuovi file versionabili:
- `scripts/qwen_block3_resilient.py`: copia del runner del blocco 2 con le sole sostituzioni richieste. Docstring e messaggi di errore citano ancora il "rerun" del blocco 2, invariati per restare una copia letterale.
- `tests/test_qwen_block3_resilient.py`
- `protocols/qwen_block3_resilient_v1/block_3_102.json`
- `docs/reports/qwen_block3_resilient_20261120.md` e il relativo `.metrics.json`

Il trasporto `scripts/qwen_block2_resilient_transport.py`, `scripts/qwen_block2_resilient.py`, `src/` e i manifest v3 non sono stati modificati. Nessun probe, smoke test o generazione aggiuntiva; nessun commit o push.

## Metriche versionate e percorsi locali

Le [metriche aggregate JSON](qwen_block3_resilient_20261120.metrics.json) hanno la struttura del blocco 2. La sezione del run parziale precedente è sostituita da `parent_v3_manifest` (mai lanciato) e da `transport_by_block`, che dichiara il trasporto dei blocchi 1, 2 e 3.
I prodotti di analisi sono nella directory locale `results/rq0/final_test/d1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e-supervision/offline-analysis`:
- `operational-analysis.json`, `transport-audit.json`, `coverage.json`, `independent-verification.json` ed `exports/`;
- gli indici `run-artifact-sha256.json` (tutti gli artefatti del run) e `analysis-artifact-sha256.json` (tutti gli altri file della supervisione, escluso se stesso).

Nella directory di supervisione restano anche autorizzazione e preflight (`launch.json`, `preflight-verification.json`), `run.log`, `exit.json`, `finalization.json` e gli script offline `supervisor.py`, `finalize.py` e `build_metrics.py`. I grezzi sono in `results/rq0/final_test/d1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e`. Dataset, risposte grezze e ledger restano locali e ignorati da Git.
