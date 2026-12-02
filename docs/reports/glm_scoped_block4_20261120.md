# GLM scoped — blocco 4, esecuzione e analisi del 20 novembre 2026

Il solo blocco 4 autorizzato termina con **51/51 flussi completi**, exit code
**0**, senza retry, failure di trasporto o uncertain. Il processo va dalle
**10:51:23 alle 17:40:50 CET del 20 novembre**, durata **6 h 49 min 27 s**.
Il completamento del flusso non implica che ogni condizione abbia consegnato
un piano valido. I risultati sono **operativi descrittivi di sviluppo
post-test**, non score ufficiali; l'Official Evaluator non è stato utilizzato.

## Protocollo e avvio

Manifest: `protocols/glm308_scoped_resilient_v1_seed42/block_4_51.json`.
SHA-256 canonico:
`d4f4e6ee3a71d6cc25242306240dc0275d54258ee0d92ea99cae767fc468d774`.
Deriva dal blocco 4 scoped v1
`5280d7b0dbf73ebb8ce7d787b3ca85291e186c305d95237cd5eb2c70f2a85d4e`,
che resta invariato.

Runner `scripts/glm_scoped_block4_resilient.py`: copia del runner del blocco 3
con soli versione `tp-glm308-scoped-block4-long-deadlines-v1`, riferimento al
blocco 4 (errore `only_scoped_block_4_authorized_for_this_revision`), prepare
con 51 righe e offset 155, hash del nuovo script nel code_sha256 al posto di
quello del blocco 3 e docstring. Runner dei blocchi 2 e 3, trasporto, `src/` e
file Qwen non sono stati toccati.

Prima del live sono stati verificati offline: ricostruzione esatta del
manifest, 118 hash sorgente, hash del dataset, 51 indici identici e nello
stesso ordine del riferimento, disgiunti dai blocchi 1, 2 e 3, offset globale
155, massimi 7.293 chiamate logiche, 14.586 tentativi fisici e 15.353.856
token output riservati. Rispetto al manifest resiliente del blocco 3
differiscono soltanto righe/selezione, versione, hash dello script, hash del
manifest scoped precedente e i due campi copiati tali e quali dal riferimento
scoped (`direct_prompt_sha256`, `original_v3_manifest_sha256`); tutti gli
altri campi coincidono con il riferimento. Passano i dieci test
`test_glm_scoped_block4_resilient.py` e i dieci ciascuno dei blocchi 3 e 2
(rete bloccata, nove manifest storici ricostruiti, rifiuto degli altri
blocchi 1, 2, 3 e 5, policy 300/900/1.200 s e retry unico). Directory
run/lancio assenti, lock GLM disponibile e nessun processo GLM/Qwen attivo
prima dell'avvio.

GLM `lab-glm53-fast`, reasoning default, temperatura zero, concorrenza uno;
prompt scoped, matrice, parser, grounding, unknown e policy di repair
invariati rispetto ai blocchi 1–3. Timeout connessione/lettura/tentativo
300/900/1.200 s; un solo retry dopo 30 s esclusivamente per mancato invio
attestato in connect. Ogni braccio repair conserva il wallet di 24.576 token
output riservati (12 chiamate selettive o sei globali da 4.096).

Unico avvio tramite `with_lab_keychain.py glm`, PID runner **2592**,
supervisore one-shot **2590**, caffeinate **2593**. Autorizzazione, comando,
orari, PID, log persistente ed exit sono conservati sotto
`results/rq0/glm308_scoped_resilient_v1_seed42_launches/<sha>/`; il run è
stato seguito con controlli periodici del monitor. Nessun probe, resume,
rilancio o altro esperimento. Nessun intervento Qwen, cambio branch, commit o
push. Nessun blocco successivo avviato.

## Copertura e costruzione

Denominatore pianificato **51**: 51 flussi completi, zero parziali e zero non
iniziati. Nove prefissi vengono rifiutati, tutti per terminale esplicito
incompatibile con il circuito chiuso del benchmark (righe 2, 28, 36, 64, 75,
434, 448, 721, 731): è il numero più alto dei quattro blocchi. Le 42 risposte
segments richieste sono tutte complete, con unknowns vuoti. I rifiuti restano
nel denominatore.

| Condizione | Consegnati / 51 | Senza consegna / 51 | RECOVERED iniziali / 51 |
| --- | ---: | ---: | ---: |
| B0 | 49 | 2 | 0 |
| D-fixed | 23 | 28 | 0 |
| D-chain | 40 | 11 | 28 |
| D-auto | 35 | 16 | 27 |
| D-fixed-nc | 19 | 32 | 0 |
| D-chain-nc | 32 | 19 | 3 |

B0 consegna 49 piani: 41 FAIL e otto senza outcome per prefisso rifiutato. Le
due mancate consegne (righe 92 e 721) sono rifiuti del parser diretto, campi
mancanti o riordinati e sintassi non supportata alle righe 30–33. Le condizioni
DAG con prefisso utilizzabile hanno complessivamente 61 rifiuti locali: 25
ungrounded_entity, 25 bundle_day_partition, dieci JSON malformati e uno
budget_allocation_contract. Le varianti senza contesto ne concentrano 33 su
61; D-fixed ne ha 19. Non sono tutti automaticamente allucinazioni o
violazioni semantiche dell'itinerario: intervengono anche i contratti e i
lookup del verificatore congelato.

D-auto vs D-chain: cinque vittorie, sei sconfitte, 40 pareggi su 51;
differenza −1,96 punti percentuali, p esatto bilaterale 1,0. D-chain vs
D-chain-nc: 25 vittorie e zero sconfitte (+49,0 punti, p ≈ 6·10⁻⁸;
Wilson–Bonferroni circa [+25,2; +64,1]); D-chain vs D-fixed: 28 vittorie e
zero sconfitte (+54,9 punti); D-fixed vs D-fixed-nc: 51 pareggi, entrambe a
zero RECOVERED. Fra i 23 piani D-fixed consegnati, 21 falliscono la diversità
dei ristoranti e 21 quella delle attrazioni. Sono contrasti operativi su
questo blocco, non stime ufficiali.

## Repair

Venti stati eleggibili su 14 query distinte: otto D-auto e dodici D-chain, il
massimo dei quattro blocchi. In 16 stati l'unico FAIL iniziale è il budget.
Tutti i cinque bracci completano ogni stato partendo dallo stesso S0,
verificato per hash. I piani iniziali mancanti non vengono riparati.

| Substrato | Eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| D-auto | 8 | 6 | 6 | 6 | 6 | 0 |
| D-chain | 12 | 7 | 9 | 8 | 8 | 0 |

Sul denominatore di 51, D-auto termina a **33 RECOVERED** con tutti i
selettivi e 27 con il globale; D-chain a **37** con R2, 36 con R4/R5, 35 con
R1 e 28 con il globale. Non viene scelto ex post il braccio migliore per
query. Gli stati D-auto/D-chain delle righe 716 e 353 e lo stato D-chain
della riga 745 non vengono recuperati da alcun braccio. Sulla riga 744 D-chain
(requisito più budget) recuperano R1 e R2 ma non R4/R5; sulle righe 356 e 444
D-chain R1 è l'unico selettivo che non recupera.

Per R5 vs globale, D-auto osserva sei vittorie, zero sconfitte e due pareggi
(p esatto 0,031 nominale; intervallo Wilson–Bonferroni 95% della differenza
circa [−1,8; +93,9] punti); D-chain otto vittorie, zero sconfitte e quattro
pareggi (p 0,0078 nominale, senza correzione per i quattro confronti per
substrato; intervallo circa [+6,2; +87,8] punti). Sul denominatore di 51 la
differenza end-to-end è +11,8 punti per D-auto e +15,7 per D-chain. Fra i
selettivi le differenze sono di al più due stati (R2 vs R1 su D-chain); su
D-auto i quattro selettivi coincidono stato per stato.

Il globale prova 120 candidati: 80 rifiuti parser, 39 rifiuti per score e
una sola accettazione (riga 415 D-chain) senza RECOVERED (un FAIL residuo).
Il limite delle liste di attrazioni cercate come singolo nome resta visibile:
79/81 finding activity FAIL B0 e 71/71 nei candidati globali valutati
(27 D-auto, 44 D-chain) riguardano liste le cui singole voci hanno lookup
pubblico unico. È diagnostica senza rescoring; non prova tutti gli altri
vincoli né consente di leggere lo zero globale come pura incapacità del
modello. Nessun parser o verificatore è stato corretto sulla base dei blocchi
1–4.

## Costi fisici

| Metrica | Osservato | Massimo autorizzato |
| --- | ---: | ---: |
| Chiamate logiche | 2.045 | 7.293 |
| Tentativi fisici | 2.045 | 14.586 |
| Output riservato | 3.574.272 | 15.353.856 |
| Input token riportati | 12.691.581 | — |
| Output token riportati | 415.194 | — |

Usage input/output disponibile per tutte le risposte. Reasoning token sempre
assenti: **sconosciuti, non zero**; reasoning_content presente in 1.816
risposte. Finish reason stop in 2.042 risposte e length in tre: questi ultimi
sono esiti di contenuto, non errori di trasporto. Somma tempi HTTP
**24.459,70 s**, massimo singola risposta **72,91 s**. Tutti i ledger fisici
hanno un artefatto terminale (2.045 claimed, sending e completed); zero retry,
uncertain e tentativi falliti. Output riservato e token riportati non sono un
costo monetario.

R5 vs globale riserva mediamente meno output (−14.976 token D-auto,
−9.898,7 D-chain), con chiamate −0,75 su D-auto e +1,25 su D-chain, ma più
input (+17.580,9 e +32.593,4 token). HTTP medio −68,36 s su D-auto e −10,28 s
su D-chain. Sono otto/dodici coppie e le medie mescolano stati con esiti
diversi: nessun risparmio generale dimostrato.

## Lettura dei risultati e confronto con i blocchi 1–3

Le cifre cumulative sommano i quattro blocchi resilienti (52 + 52 + 51 + 51 =
206 query disgiunte, stesso protocollo salvo righe/offset). Sono descrittive
di sviluppo post-test: niente pooling inferenziale formale, nessuno score
ufficiale. Restano 102 query del test GLM nei blocchi 5–6.

| Condizione | RECOVERED B1 | B2 | B3 | B4 | Totale / 206 |
| --- | ---: | ---: | ---: | ---: | ---: |
| B0 | 0 | 0 | 0 | 0 | 0 |
| D-fixed | 0 | 0 | 0 | 0 | 0 |
| D-chain | 40 | 37 | 35 | 28 | 140 (68,0%) |
| D-auto | 40 | 35 | 36 | 27 | 138 (67,0%) |
| D-fixed-nc | 0 | 0 | 0 | 0 | 0 |
| D-chain-nc | 6 | 6 | 7 | 3 | 22 (10,7%) |

| Repair, stati recuperati / eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: |
| D-auto, cumulato (18) | 13 | 14 | 13 | 11 | 0 |
| D-chain, cumulato (27) | 17 | 22 | 20 | 21 | 0 |

1. **Il blocco 4 conserva i segni dei contrasti, ma a un livello più basso.**
   D-chain e D-auto scendono a 28 e 27 RECOVERED iniziali (contro 35–40 nei
   blocchi precedenti). Concorrono nove prefissi rifiutati (contro 6–9),
   meno consegne DAG e soprattutto più piani consegnati che falliscono solo il
   budget: 16 dei 20 stati eleggibili. Dopo il repair selettivo i livelli
   end-to-end (33 D-auto, 35–37 D-chain) tornano vicini a quelli dei blocchi
   precedenti. Il blocco è diverso per composizione, non per protocollo.
2. **Grafo LLM e catena fissa restano indistinguibili.** D-auto vs D-chain
   accumula 20 vittorie, 22 sconfitte e 164 pareggi su 206 (−1,0 punti).
   I dati non mostrano un vantaggio del grafo generato dall'LLM; non provano
   neppure l'equivalenza.
3. **Il contesto fra nodi è il fattore dominante osservato.** La catena con
   contesto supera quella senza contesto di 49,0 punti nel blocco 4 (25
   vittorie, zero sconfitte); nel cumulato 118 vittorie e zero sconfitte,
   140 RECOVERED contro 22. Le fixed restano a zero con e senza contesto, con
   fallimenti sistematici di diversità di ristoranti e attrazioni. Il disegno
   non isola il meccanismo causale.
4. **B0 zero va letto con cautela.** B0 consegna quasi sempre un piano
   (199/206), ma nessuno passa. 79/81 finding activity FAIL del blocco 4
   (307/317 nel cumulato) cadono su liste le cui voci, prese singolarmente,
   hanno lookup pubblico unico: una parte dello zero dipende dalla
   rappresentazione richiesta dal verificatore congelato, non necessariamente
   da attrazioni inventate. Non viene fatto rescoring.
5. **Repair selettivo sì, globale no, ma con un confondente.** Su 45 stati
   eleggibili cumulati (18 D-auto, 27 D-chain) i selettivi recuperano 11–14
   stati D-auto e 17–22 D-chain; il globale zero. Il 60% dei 270 candidati
   globali cumulati è rifiutato dal parser (sintassi non supportata attorno
   alle righe 29–34) e le cinque accettazioni non arrivano a RECOVERED; vale
   anche il limite delle liste di attrazioni. Il vantaggio selettivo è quindi
   misurato contro un globale penalizzato anche dal formato e dal
   verificatore, non soltanto dalla strategia. Il blocco 4 è il primo con
   p nominale inferiore a 0,05 su entrambi i substrati per R5 vs globale,
   ancora senza correzione per la famiglia di confronti.
6. **Nessuna graduatoria fra R1, R2, R4 e R5.** Nel cumulato R2 è avanti su
   entrambi i substrati (14/18 e 22/27), R5 è ultimo su D-auto (11/18) e
   secondo su D-chain (21/27), R1 ultimo su D-chain (17/27). Le differenze
   sono di uno-cinque stati su campioni piccoli; non è stato fissato un
   confronto primario fra selettivi.
7. **Il blocco 4 è il più costoso** (2.045 chiamate contro 1.599–1.822; circa
   40 chiamate logiche e 70.000 token output riservati per query contro
   31–35 e 51.000–58.000), coerente con il raddoppio degli stati eleggibili e
   dei candidati globali. Il costo per query resta comunque sotto i massimi
   autorizzati (143 chiamate e 301.056 token per query).
8. **Il trasporto con scadenze lunghe è stato superfluo, ma innocuo.** Su
   7.230 chiamate dei quattro blocchi: zero retry, zero uncertain, zero
   failure. La risposta più lenta del blocco 4 ha richiesto 73 s, contro un
   massimo di 1.200 s per tentativo. I quattro blocchi hanno sommato circa
   22,4 ore di HTTP.

Limiti: stesso seed e stesso verificatore operativo in tutti i blocchi;
contrasti e p-value per blocco sono esplorativi e non corretti per l'intera
famiglia; l'Official Evaluator non è stato usato e resta da verificare la
compatibilità degli export con la sua versione esatta.

## Audit, analisi ed export

[Metriche aggregate](glm_scoped_block4_20261120.metrics.json).
Raw originali in `results/rq0/glm308_scoped_resilient_v1_seed42/<sha>/`;
analisi in `results/rq0/glm308_scoped_resilient_analysis/<sha>/`, dove `<sha>`
è l'hash canonico completo riportato sopra.

File salvati: `operational-analysis.json`, `audit-and-metrics.json`,
`diagnostics.json`, `raw-inventory.sha256.json`, `analysis-provenance.json`,
`exports-validation.json` e `exports/`. L'analizzatore comune
`analyze_final_test_campaign.py` è stato eseguito con socket bloccate. La
diagnostica usa una copia locale dell'analizzatore del blocco 3 (a sua volta
derivato da quello del blocco 1) con soli binding, runner, root e offset 155
del blocco 4; il denominatore di copertura 51 resta quello scritto nel codice.
Sorgenti e hash della derivazione sono registrati e conservati con il lancio,
insieme al validatore degli export; socket bloccate anche qui.

Audit: 118 sorgenti e dataset pinned verificati, riepiloghi per query
coerenti, venti stati con S0 condiviso fra bracci, **36.042 file raw**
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
soltanto runner e test del blocco 4, il nuovo manifest, questo report e le
metriche aggregate. Il blocco 5 non è stato avviato e richiede una nuova
autorizzazione.
