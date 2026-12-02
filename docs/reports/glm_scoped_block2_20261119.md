# GLM scoped — blocco 2, esecuzione e analisi del 19 novembre 2026

Il solo blocco 2 autorizzato termina con **52/52 flussi completi**, exit code
**0**, senza retry, failure di trasporto o uncertain. Il processo va dalle
**00:53:55 alle 05:37:12 CET**, durata **4 h 43 min 17 s**. Il completamento
del flusso non implica che ogni condizione abbia consegnato un piano valido.
I risultati sono **operativi descrittivi di sviluppo post-test**, non score
ufficiali; l'Official Evaluator non è stato utilizzato.

## Protocollo e avvio

Manifest: `protocols/glm308_scoped_resilient_v1_seed42/block_2_52.json`.
SHA-256 canonico:
`03e823addc8a5214d9cea08c70c30043f8963a64f61bdfc613cbe7783885efc5`.

Prima del live sono stati verificati offline: ricostruzione esatta del
manifest, 118 hash sorgente, hash del dataset, 52 indici distinti e disgiunti
dal blocco 1, ordine seed 42, offset globale 52, assenza delle nuove directory
run/lancio e disponibilità del lock GLM non bloccante. Passano i dieci test
`test_glm_scoped_block2_resilient.py`, incluse le ricostruzioni dei nove
manifest storici. Il runner acquisisce nuovamente il lock condiviso per il
live. Nessun sorgente o manifest congelato è stato modificato.

GLM `lab-glm53-fast`, reasoning default, temperatura zero, concorrenza uno;
prompt scoped, matrice, parser, grounding, unknown e policy di repair
invariati. Timeout connessione/lettura/tentativo 300/900/1.200 s; un solo
retry dopo 30 s esclusivamente per mancato invio attestato in connect.
Ogni braccio repair conserva il wallet di 24.576 token output riservati.

Unico avvio tramite `with_lab_keychain.py glm`, PID runner **26782**,
supervisore one-shot **26781**, caffeinate **26783**. Autorizzazione, comando,
orari, PID, log persistente ed exit sono conservati sotto
`results/rq0/glm308_scoped_resilient_v1_seed42_launches/<sha>/`.
Nessun probe, resume, rilancio o altro esperimento. Nessun intervento Qwen,
cambio branch, commit o push. Nessun blocco successivo avviato.

## Copertura e costruzione

Denominatore pianificato **52**: 52 flussi completi, zero parziali e zero non
iniziati. Nove prefissi vengono rifiutati: sette per terminale esplicito
incompatibile con il circuito chiuso del benchmark, due per interpretazione
incompleta. Le 43 risposte segments richieste sono tutte complete, con
unknowns vuoti. I rifiuti restano nel denominatore.

| Condizione | Consegnati / 52 | Senza consegna / 52 | RECOVERED iniziali / 52 |
| --- | ---: | ---: | ---: |
| B0 | 49 | 3 | 0 |
| D-fixed | 27 | 25 | 0 |
| D-chain | 41 | 11 | 37 |
| D-auto | 37 | 15 | 35 |
| D-fixed-nc | 26 | 26 | 0 |
| D-chain-nc | 31 | 21 | 6 |

B0 ha 41 outcome FAIL e otto piani consegnati senza outcome assegnato;
i tre piani mancanti sono distinti da questi otto. Le condizioni DAG
con prefisso utilizzabile hanno complessivamente 53 rifiuti locali:
22 ungrounded_entity, 20 bundle_day_partition, tre budget_allocation_contract,
sette JSON malformati e uno model_or_incomplete_response. Non sono tutti
automaticamente allucinazioni o violazioni semantiche dell'itinerario:
intervengono anche i contratti e i lookup del verificatore congelato.

D-auto vs D-chain: quattro vittorie, sei sconfitte, 42 pareggi su 52;
differenza −3,85 punti percentuali, p esatto bilaterale 0,754.
Il campione non dimostra un vantaggio del grafo generato dall'LLM.

## Repair

Sei stati eleggibili su cinque query distinte: due D-auto e quattro D-chain.
Tutti i cinque bracci completano ogni stato partendo dallo stesso S0,
verificato per hash. I piani iniziali mancanti non vengono riparati.

| Substrato | Eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| D-auto | 2 | 1 | 1 | 1 | 1 | 0 |
| D-chain | 4 | 2 | 3 | 3 | 3 | 0 |

Sul denominatore di 52, D-auto termina a **36 RECOVERED** con ciascun
selettivo e a 35 con globale; D-chain a **40** con R2/R4/R5, 39 con R1 e
37 con globale. Non viene scelto ex post il braccio migliore per query.

Per R5 vs globale, D-auto osserva una vittoria, zero sconfitte e un pareggio
(p esatto 1,0; intervallo Wilson–Bonferroni 95% della differenza circa
[−63,8; +92,3] punti); D-chain tre vittorie, zero sconfitte e un pareggio
(p 0,25; intervallo circa [−29,8; +96,3] punti). Due e quattro stati non
sostengono una graduatoria generale. R5 e R4 hanno gli stessi recuperi.

Il globale prova 36 candidati: 16 rifiuti parser, 19 rifiuti per score,
un'accettazione senza RECOVERED. Il limite delle liste di attrazioni cercate
come singolo nome resta visibile: 69/72 finding activity FAIL B0 e 21/21
nei candidati globali valutati riguardano liste le cui singole voci hanno
lookup pubblico unico. È diagnostica senza rescoring; non prova tutti gli
altri vincoli né consente di leggere lo zero globale come pura incapacità
del modello. Nessun parser o verificatore è stato corretto sulla base del run.

## Costi fisici

| Metrica | Osservato | Massimo autorizzato |
| --- | ---: | ---: |
| Chiamate logiche | 1.599 | 7.436 |
| Tentativi fisici | 1.599 | 14.872 |
| Output riservato | 2.633.216 | 15.654.912 |
| Input token riportati | 9.598.686 | — |
| Output token riportati | 257.339 | — |

Usage input/output disponibile per tutte le risposte. Reasoning token sempre
assenti: **sconosciuti, non zero**; reasoning_content presente in 1.380
risposte. Finish reason stop in 1.597 risposte e length in due: questi ultimi
sono esiti di contenuto, non errori di trasporto. Somma tempi HTTP
**16.912,97 s**, massimo singola risposta **74,64 s**. Tutti i ledger fisici
hanno un artefatto terminale; zero retry, uncertain e tentativi falliti.
Output riservato e token riportati non sono un costo monetario.

R5 vs globale riserva mediamente meno output (−9.216 token D-auto,
−10.752 D-chain), ma richiede più chiamate (+1,5 e +0,75) e più input
(+35.598,5 e +30.274,75 token). HTTP medio +76,66 s su D-auto e −33,13 s
su D-chain. Sono due/quattro coppie: nessun risparmio generale dimostrato.

## Audit, analisi ed export

[Metriche aggregate](glm_scoped_block2_20261119.metrics.json).
Raw originali in `results/rq0/glm308_scoped_resilient_v1_seed42/<sha>/`;
analisi in `results/rq0/glm308_scoped_resilient_analysis/<sha>/`, dove `<sha>`
è l'hash canonico completo riportato sopra.

File salvati: `operational-analysis.json`, `audit-and-metrics.json`,
`diagnostics.json`, `raw-inventory.sha256.json`, `analysis-provenance.json`,
`exports-validation.json` e `exports/`. La diagnostica riusa una copia locale
dell'analizzatore del blocco 1 con soli binding, runner, root e offset del
blocco 2; sorgente e hash della derivazione sono registrati e conservati con
il lancio. Gli analizzatori sono stati eseguiti con socket bloccate.

Audit: 118 sorgenti e dataset pinned verificati, riepiloghi per query
coerenti, sei stati con S0 condiviso fra bracci, **28.345 file raw**
inventariati SHA-256 e identici prima/dopo l'analisi.

I **16 export** comprendono sei iniziali e dieci combinazioni
substrato/braccio. Ognuno conserva 1.000 idx originali 1–1000, query originali,
piani vuoti fuori blocco o senza consegna e hash individuale nelle metriche.
Verificate tutte le 16.000 righe, i campi e i tre giorni dei piani consegnati.
Gli export preservano anche piani operativamente FAIL; non sono score
ufficiali. L'ammissibilità di submission parziali e la compatibilità con
l'esatta versione dell'evaluator richiederanno una verifica separata.

Raw, ledger, log ed export restano locali e ignorati da Git. L'inventario
attesta integrità, non costituisce un backup su altro dispositivo. I soli
file aggiunti sotto docs sono questo report e le metriche aggregate.
