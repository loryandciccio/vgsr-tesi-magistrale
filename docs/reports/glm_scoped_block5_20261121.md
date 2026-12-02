# GLM scoped — blocco 5, esecuzione e analisi del 20–21 novembre 2026

Il solo blocco 5 autorizzato termina con **51/51 flussi completi**, exit code
**0**, senza retry, failure di trasporto o uncertain. Il processo va dalle
**22:47:18 del 20 novembre alle 03:55:27 CET del 21 novembre**, durata
**5 h 8 min 9 s**. Il completamento del flusso non implica che ogni condizione
abbia consegnato un piano valido. I risultati sono **operativi descrittivi di
sviluppo post-test**, non score ufficiali; l'Official Evaluator non è stato
utilizzato.

## Protocollo e avvio

Manifest: `protocols/glm308_scoped_resilient_v1_seed42/block_5_51.json`.
SHA-256 canonico:
`16903551f2d8d72baa01baad04503ed55d5436caa7c56a512ff19383ace4fdcd`.
Deriva dal blocco 5 scoped v1
`13f567ebaaf46ea66d162901121d8c433b9d676e8f235cf8c6f47399a8ebbb33`,
che resta invariato.

Runner `scripts/glm_scoped_block5_resilient.py`: copia del runner del blocco 4
con soli versione `tp-glm308-scoped-block5-long-deadlines-v1`, riferimento al
blocco 5 (errore `only_scoped_block_5_authorized_for_this_revision`), prepare
con 51 righe e offset 206, hash del nuovo script nel code_sha256 al posto di
quello del blocco 4 e docstring. Runner dei blocchi 2, 3 e 4, trasporto,
`src/` e file Qwen non sono stati toccati.

Prima del live sono stati verificati offline: ricostruzione esatta del
manifest, 118 hash sorgente, hash del dataset, 51 indici identici e nello
stesso ordine del riferimento, disgiunti dai blocchi 1, 2, 3 e 4, offset
globale 206, massimi 7.293 chiamate logiche, 14.586 tentativi fisici e
15.353.856 token output riservati. Rispetto al manifest resiliente del blocco 4
differiscono soltanto righe/selezione, versione, hash dello script (sostituzione
del solo runner nel code_sha256), hash del manifest scoped precedente e i due
campi copiati tali e quali dal riferimento scoped (`direct_prompt_sha256`,
`original_v3_manifest_sha256`). Passano i dieci test
`test_glm_scoped_block5_resilient.py` e i dieci ciascuno dei blocchi 4, 3 e 2
(rete bloccata, nove manifest storici ricostruiti, rifiuto degli altri
blocchi 1, 2, 3, 4 e 6, policy 300/900/1.200 s e retry unico). Directory
run/lancio assenti, lock GLM disponibile e nessun processo GLM/Qwen attivo
prima dell'avvio; gli hash sono stati ricontrollati subito prima del lancio.

GLM `lab-glm53-fast`, reasoning default, temperatura zero, concorrenza uno;
prompt scoped, matrice, parser, grounding, unknown e policy di repair
invariati rispetto ai blocchi 1–4. Timeout connessione/lettura/tentativo
300/900/1.200 s; un solo retry dopo 30 s esclusivamente per mancato invio
attestato in connect. Ogni braccio repair conserva il wallet di 24.576 token
output riservati (12 chiamate selettive o sei globali da 4.096).

Unico avvio tramite `with_lab_keychain.py glm`, PID runner **2102**,
supervisore one-shot **2100**, caffeinate **2103**. Autorizzazione, comando,
orari, PID, log persistente ed exit sono conservati sotto
`results/rq0/glm308_scoped_resilient_v1_seed42_launches/<sha>/`; il run è
stato seguito con controlli periodici del monitor. Nessun probe, resume,
rilancio o altro esperimento. Nessun intervento Qwen, cambio branch, commit o
push. Nessun blocco successivo avviato.

## Copertura e costruzione

Denominatore pianificato **51**: 51 flussi completi, zero parziali e zero non
iniziati. **Tredici prefissi** vengono rifiutati, il numero più alto dei cinque
blocchi: sette per terminale esplicito incompatibile con il circuito chiuso del
benchmark (righe 54, 381, 388, 432, 447, 701, 743) e sei per interpretazione
incompleta (righe 8, 62, 69, 80, 94, 118). Fra questi ultimi, quattro hanno il
campo `party` non ancorato all'evidenza della query e due un vincolo estratto
senza evidenza corrispondente (alla riga 62 un divieto di camera condivisa
attribuito al testo del budget; alla riga 80 una richiesta di evitare la guida
in proprio). Sono rifiuti del controllo conservativo dell'interpretazione, non
errori di trasporto; restano nel denominatore. Le 38 risposte segments richieste
sono tutte complete, con unknowns vuoti.

| Condizione | Consegnati / 51 | Senza consegna / 51 | RECOVERED iniziali / 51 |
| --- | ---: | ---: | ---: |
| B0 | 50 | 1 | 0 |
| D-fixed | 23 | 28 | 0 |
| D-chain | 35 | 16 | 31 |
| D-auto | 35 | 16 | 30 |
| D-fixed-nc | 22 | 29 | 0 |
| D-chain-nc | 29 | 22 | 7 |

B0 consegna 50 piani: 37 FAIL e 13 senza outcome per prefisso rifiutato.
L'unica mancata consegna (riga 93) è un rifiuto del parser diretto (campi
mancanti o riordinati nel blocco 3). Le condizioni DAG con prefisso
utilizzabile hanno complessivamente 46 rifiuti locali: 18 bundle_day_partition,
18 ungrounded_entity, cinque ungrounded_transfer (uno per condizione DAG), due
budget_allocation_contract e tre JSON malformati. D-fixed e D-fixed-nc ne
contano 15 ciascuna, D-chain-nc nove, D-chain e D-auto tre ciascuna. Non sono
tutti automaticamente allucinazioni o violazioni semantiche dell'itinerario:
intervengono anche i contratti e i lookup del verificatore congelato.

D-auto vs D-chain: due vittorie, tre sconfitte, 46 pareggi su 51; differenza
−1,96 punti percentuali, p esatto bilaterale 1,0. D-chain vs D-chain-nc: 25
vittorie e **una sconfitta** (la prima dei cinque blocchi; +47,1 punti,
p ≈ 8·10⁻⁷; Wilson–Bonferroni circa [+21,9; +63,8]); D-chain vs D-fixed: 31
vittorie e zero sconfitte (+60,8 punti); D-chain-nc vs D-fixed-nc: sette
vittorie e zero sconfitte (p 0,016 nominale); D-fixed vs D-fixed-nc: 51
pareggi, entrambe a zero RECOVERED. Tutti i 23 piani D-fixed consegnati
falliscono sia la diversità dei ristoranti sia quella delle attrazioni. Sono
contrasti operativi su questo blocco, non stime ufficiali.

## Repair

Nove stati eleggibili su sei query distinte: cinque D-auto e quattro D-chain,
meno dei blocchi 3 (11) e 4 (20). In sette stati l'unico FAIL iniziale è il
budget; negli altri due è la diversità dei ristoranti (riga 696 D-auto) e un
requisito della query (riga 405 D-auto). Tutti i cinque bracci completano ogni
stato partendo dallo stesso S0, verificato per hash. I piani iniziali mancanti
non vengono riparati.

| Substrato | Eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| D-auto | 5 | 2 | 2 | 3 | 2 | 0 |
| D-chain | 4 | 1 | 3 | 3 | 3 | 0 |

Sul denominatore di 51, D-auto termina a **33 RECOVERED** con R4, 32 con R1,
R2 e R5 e 30 con il globale; D-chain a **34** con R2/R4/R5, 32 con R1 e 31 con
il globale. Non viene scelto ex post il braccio migliore per query. La riga 436
(budget, su entrambi i substrati) e lo stato D-auto della riga 405 (requisito)
non vengono recuperati da alcun braccio. Sulla riga 707 D-auto recupera solo
R4; sulle righe 401 e 405 D-chain R1 è l'unico selettivo che non recupera
(resta un requisito della query violato dopo la correzione del budget).

Per R5 vs globale, D-auto osserva due vittorie, zero sconfitte e tre pareggi
(p esatto 0,5; Wilson–Bonferroni circa [−40,1; +80,1] punti); D-chain tre
vittorie, zero sconfitte e un pareggio (p 0,25; circa [−29,8; +96,3]). Sul
denominatore di 51 la differenza end-to-end è +3,9 punti per D-auto e +5,9 per
D-chain. Con cinque e quattro coppie il blocco non ha potenza per distinguere i
bracci.

Il globale prova 54 candidati: 33 rifiuti parser (sintassi non supportata
attorno alle righe 29–36), 20 rifiuti per score e una sola accettazione (riga
696 D-chain) senza RECOVERED (un FAIL residuo su un'attività). Il limite delle
liste di attrazioni cercate come singolo nome resta visibile: 69/72 finding
activity FAIL B0 e 34/34 nei candidati globali valutati (20 D-auto, 14 D-chain)
riguardano liste le cui singole voci hanno lookup pubblico unico. È
diagnostica senza rescoring; non prova tutti gli altri vincoli né consente di
leggere lo zero globale come pura incapacità del modello. Nessun parser o
verificatore è stato corretto sulla base dei blocchi 1–5.

## Costi fisici

| Metrica | Osservato | Massimo autorizzato |
| --- | ---: | ---: |
| Chiamate logiche | 1.610 | 7.293 |
| Tentativi fisici | 1.610 | 14.586 |
| Output riservato | 2.730.496 | 15.353.856 |
| Input token riportati | 9.416.895 | — |
| Output token riportati | 308.201 | — |

Usage input/output disponibile per tutte le risposte. Reasoning token sempre
assenti: **sconosciuti, non zero**; reasoning_content presente in 1.413
risposte. Finish reason stop in tutte le 1.610 risposte (nessun length). Somma
tempi HTTP **18.408,81 s**, massimo singola risposta **76,71 s**. Tutti i
ledger fisici hanno un artefatto terminale (1.610 claimed, sending e
completed); zero retry, uncertain e tentativi falliti. Output riservato e token
riportati non sono un costo monetario.

R5 vs globale riserva mediamente meno output (−8.601,6 token D-auto, −13.568
D-chain) e produce meno output riportato (−1.433,8 e −2.803), ma usa più input
(+41.077,4 e +18.250,5 token); chiamate +1,8 su D-auto e −0,5 su D-chain, HTTP
medio +20,69 s e −50,12 s. Sono cinque/quattro coppie con esiti diversi:
nessun risparmio generale dimostrato.

## Lettura dei risultati e confronto con i blocchi 1–4

Le cifre cumulative sommano i cinque blocchi resilienti (52 + 52 + 51 + 51 +
51 = 257 query disgiunte, stesso protocollo salvo righe/offset). Sono
descrittive di sviluppo post-test: niente pooling inferenziale formale, nessuno
score ufficiale. Restano 51 query del test GLM nel blocco 6.

| Condizione | RECOVERED B1 | B2 | B3 | B4 | B5 | Totale / 257 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B0 | 0 | 0 | 0 | 0 | 0 | 0 |
| D-fixed | 0 | 0 | 0 | 0 | 0 | 0 |
| D-chain | 40 | 37 | 35 | 28 | 31 | 171 (66,5%) |
| D-auto | 40 | 35 | 36 | 27 | 30 | 168 (65,4%) |
| D-fixed-nc | 0 | 0 | 0 | 0 | 0 | 0 |
| D-chain-nc | 6 | 6 | 7 | 3 | 7 | 29 (11,3%) |

| Repair, stati recuperati / eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-auto, cumulato (23) | 15 | 16 | 16 | 13 | 0 |
| D-chain, cumulato (31) | 18 | 25 | 23 | 24 | 0 |

| Prefissi rifiutati | B1 | B2 | B3 | B4 | B5 | Totale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Terminale esplicito incompatibile | 3 | 7 | 5 | 9 | 7 | 31 |
| Interpretazione incompleta | 3 | 2 | 2 | 0 | 6 | 13 |

1. **Il blocco 5 si colloca fra il blocco 4 e i primi tre.** D-chain e D-auto
   risalgono a 31 e 30 RECOVERED iniziali (28 e 27 nel blocco 4, 35–40 nei
   blocchi 1–3). Il fattore che li tiene bassi qui non è il budget (soltanto
   nove stati eleggibili, contro 20 nel blocco 4) ma il numero record di
   prefissi rifiutati (13), con sei interpretazioni incomplete, quasi quante
   nei quattro blocchi precedenti insieme (sette). Il blocco è diverso per composizione,
   non per protocollo; il prefisso conservativo resta il primo collo di
   bottiglia osservato della pipeline DAG.
2. **Grafo LLM e catena fissa restano indistinguibili.** D-auto vs D-chain
   accumula 22 vittorie, 25 sconfitte e 210 pareggi su 257 (−1,2 punti). I dati
   non mostrano un vantaggio del grafo generato dall'LLM; non provano neppure
   l'equivalenza.
3. **Il contesto fra nodi è il fattore dominante osservato.** La catena con
   contesto supera quella senza contesto di 47,1 punti nel blocco 5; nel
   cumulato 143 vittorie e una sconfitta, 171 RECOVERED contro 29. Le fixed
   restano a zero con e senza contesto, con fallimenti sistematici di
   diversità di ristoranti e attrazioni. Il disegno non isola il meccanismo
   causale.
4. **B0 zero va letto con cautela.** B0 consegna quasi sempre un piano
   (249/257), ma nessuno passa. 69/72 finding activity FAIL del blocco 5
   (376/389 nel cumulato) cadono su liste le cui voci, prese singolarmente,
   hanno lookup pubblico unico: una parte dello zero dipende dalla
   rappresentazione richiesta dal verificatore congelato, non necessariamente
   da attrazioni inventate. Non viene fatto rescoring.
5. **Repair selettivo sì, globale no, ma con un confondente.** Su 54 stati
   eleggibili cumulati (23 D-auto, 31 D-chain) i selettivi recuperano 13–16
   stati D-auto e 18–25 D-chain; il globale zero. Il 59,9% dei 324 candidati
   globali cumulati (194) è rifiutato dal parser e le sei accettazioni non
   arrivano a RECOVERED; vale anche il limite delle liste di attrazioni. Il
   vantaggio selettivo è quindi misurato contro un globale penalizzato anche
   dal formato e dal verificatore, non soltanto dalla strategia. Nel blocco 5
   nessun p di R5 vs globale scende sotto 0,05, per il numero ridotto di
   coppie.
6. **Nessuna graduatoria fra R1, R2, R4 e R5.** Nel cumulato R2 è avanti o
   alla pari su entrambi i substrati (16/23 e 25/31), R4 lo eguaglia su
   D-auto; R5 è ultimo su D-auto (13/23) e secondo su D-chain (24/31), R1
   ultimo su D-chain (18/31). Nel blocco 5 i due stati D-chain persi solo da R1
   (righe 401 e 405) lasciano un requisito della query violato dopo la
   correzione del budget; non è verificato che il meccanismo sia lo stesso nei
   blocchi precedenti. Le differenze sono di uno-sette stati su campioni piccoli; non è
   stato fissato un confronto primario fra selettivi.
7. **Il blocco 5 è il meno costoso dopo il blocco 2** (1.610 chiamate contro
   1.599–2.045; circa 32 chiamate logiche e 53.500 token output riservati per
   query), coerente con meno stati eleggibili e più prefissi rifiutati, che
   saltano tutte le condizioni DAG. Il costo per query resta sotto i massimi
   autorizzati (143 chiamate e 301.056 token per query).
8. **Il trasporto con scadenze lunghe è stato superfluo, ma innocuo.** Su
   8.840 chiamate dei cinque blocchi: zero retry, zero uncertain, zero
   failure. La risposta più lenta del blocco 5 ha richiesto 77 s, contro un
   massimo di 1.200 s per tentativo. I cinque blocchi hanno sommato circa
   27,5 ore di HTTP.

Limiti: stesso seed e stesso verificatore operativo in tutti i blocchi;
contrasti e p-value per blocco sono esplorativi e non corretti per l'intera
famiglia; l'Official Evaluator non è stato usato e resta da verificare la
compatibilità degli export con la sua versione esatta.

## Audit, analisi ed export

[Metriche aggregate](glm_scoped_block5_20261121.metrics.json).
Raw originali in `results/rq0/glm308_scoped_resilient_v1_seed42/<sha>/`;
analisi in `results/rq0/glm308_scoped_resilient_analysis/<sha>/`, dove `<sha>`
è l'hash canonico completo riportato sopra.

File salvati: `operational-analysis.json`, `audit-and-metrics.json`,
`diagnostics.json`, `raw-inventory.sha256.json`, `analysis-provenance.json`,
`exports-validation.json` e `exports/`. L'analizzatore comune
`analyze_final_test_campaign.py` è stato eseguito con socket bloccate. La
diagnostica usa una copia locale dell'analizzatore del blocco 4 (a sua volta
derivato da quelli dei blocchi 3 e 1) con soli binding, runner, root e offset
206 del blocco 5; il denominatore di copertura 51 resta quello scritto nel
codice. Sorgenti e hash della derivazione sono registrati e conservati con il
lancio, insieme al validatore degli export; socket bloccate anche qui.

Audit: 118 sorgenti e dataset pinned verificati, riepiloghi per query
coerenti, nove stati con S0 condiviso fra bracci, **28.235 file raw**
inventariati SHA-256 e identici prima e dopo l'intera analisi.

I **16 export** comprendono sei iniziali e dieci combinazioni
substrato/braccio. Ognuno conserva 1.000 idx originali 1–1000, query originali,
piani vuoti fuori blocco o senza consegna e hash individuale nelle metriche.
Verificate tutte le 16.000 righe, i campi e i tre giorni dei piani consegnati.
Gli export preservano anche piani operativamente FAIL; non sono score
ufficiali. L'ammissibilità di submission parziali e la compatibilità con
l'esatta versione dell'evaluator richiederanno una verifica separata.

Raw, ledger, log ed export restano locali e ignorati da Git. L'inventario
attesta integrità, non costituisce un backup su altro dispositivo. Aggiunti
runner e test del blocco 5, il nuovo manifest, questo report, le metriche
aggregate e, in `scripts/glm_offline/block5_supervision/`,
le copie di supervisore, monitor, analizzatore e validatore con le evidenze
leggere (autorizzazione, PID, exit, log, provenienza, diagnostica, validazione
export). Il blocco 6 non è stato avviato e richiede una nuova
autorizzazione.
