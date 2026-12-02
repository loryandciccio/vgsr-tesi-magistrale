# GLM scoped — blocco 3, esecuzione e analisi del 19–20 novembre 2026

Il solo blocco 3 autorizzato termina con **51/51 flussi completi**, exit code
**0**, senza retry, failure di trasporto o uncertain. Il processo va dalle
**20:34:58 del 19 novembre alle 02:00:34 CET del 20 novembre**, durata
**5 h 25 min 36 s**. Il completamento del flusso non implica che ogni
condizione abbia consegnato un piano valido. I risultati sono **operativi
descrittivi di sviluppo post-test**, non score ufficiali; l'Official Evaluator
non è stato utilizzato.

## Protocollo e avvio

Manifest: `protocols/glm308_scoped_resilient_v1_seed42/block_3_51.json`.
SHA-256 canonico:
`30c7775cb32b8f5086f0752ae3a49d12efcde1b098c38d7060d724f3714d7b55`.
Deriva dal blocco 3 scoped v1
`c24529279d0fba203ede48cca3d731fd13f5e0f4a09dcad183f1d3879fd092ad`,
che resta invariato.

Runner `scripts/glm_scoped_block3_resilient.py`: copia del runner del blocco 2
con soli versione `tp-glm308-scoped-block3-long-deadlines-v1`, riferimento al
blocco 3 (errore `only_scoped_block_3_authorized_for_this_revision`), prepare
con 51 righe e offset 104, hash del nuovo script nel code_sha256 e docstring.
Runner del blocco 2, trasporto, `src/` e file Qwen non sono stati toccati.

Prima del live sono stati verificati offline: ricostruzione esatta del
manifest, 118 hash sorgente, hash del dataset, 51 indici identici e nello
stesso ordine del riferimento, disgiunti dai blocchi 1 e 2, offset globale 104,
massimi 7.293 chiamate logiche, 14.586 tentativi fisici e 15.353.856 token
output riservati. Rispetto al manifest del blocco 2 differiscono soltanto
righe/offset, versione, hash dello script e i campi che il riferimento scoped
deriva dalla selezione (`direct_prompt_sha256`, `original_v3_manifest_sha256`,
massimi totali); i massimi per query restano 143 chiamate e 301.056 token.
Passano i dieci test `test_glm_scoped_block3_resilient.py` e i dieci del
blocco 2 (rete bloccata, nove manifest storici ricostruiti, rifiuto degli altri
blocchi, policy 300/900/1.200 s e retry unico). Directory run/lancio assenti e
lock GLM disponibile prima dell'avvio.

GLM `lab-glm53-fast`, reasoning default, temperatura zero, concorrenza uno;
prompt scoped, matrice, parser, grounding, unknown e policy di repair
invariati rispetto ai blocchi 1 e 2. Timeout connessione/lettura/tentativo
300/900/1.200 s; un solo retry dopo 30 s esclusivamente per mancato invio
attestato in connect. Ogni braccio repair conserva il wallet di 24.576 token
output riservati.

Unico avvio tramite `with_lab_keychain.py glm`, PID runner **51871**,
supervisore one-shot **51869**, caffeinate **51872**. Autorizzazione, comando,
orari, PID, log persistente ed exit sono conservati sotto
`results/rq0/glm308_scoped_resilient_v1_seed42_launches/<sha>/`.
Nessun probe, resume, rilancio o altro esperimento. Nessun intervento Qwen,
cambio branch, commit o push. Nessun blocco successivo avviato.

## Copertura e costruzione

Denominatore pianificato **51**: 51 flussi completi, zero parziali e zero non
iniziati. Sette prefissi vengono rifiutati: cinque per terminale esplicito
incompatibile con il circuito chiuso del benchmark, due per interpretazione
incompleta. Le 44 risposte segments richieste sono tutte complete, con
unknowns vuoti. I rifiuti restano nel denominatore.

| Condizione | Consegnati / 51 | Senza consegna / 51 | RECOVERED iniziali / 51 |
| --- | ---: | ---: | ---: |
| B0 | 51 | 0 | 0 |
| D-fixed | 31 | 20 | 0 |
| D-chain | 42 | 9 | 35 |
| D-auto | 40 | 11 | 36 |
| D-fixed-nc | 24 | 27 | 0 |
| D-chain-nc | 26 | 25 | 7 |

B0 consegna tutti i 51 piani: 44 FAIL e sette senza outcome, coincidenti con i
sette prefissi rifiutati. Le condizioni DAG con prefisso utilizzabile hanno
complessivamente 57 rifiuti locali: 32 ungrounded_entity, 15
bundle_day_partition, nove JSON malformati e uno model_or_incomplete_response.
Le varianti senza contesto ne concentrano 38 su 57. Non sono tutti
automaticamente allucinazioni o violazioni semantiche dell'itinerario:
intervengono anche i contratti e i lookup del verificatore congelato.

D-auto vs D-chain: sei vittorie, cinque sconfitte, 40 pareggi su 51;
differenza +1,96 punti percentuali, p esatto bilaterale 1,0. Il campione non
dimostra un vantaggio del grafo generato dall'LLM. D-chain vs D-chain-nc:
28 vittorie e zero sconfitte (+54,9 punti, p < 10⁻⁸); D-fixed vs D-fixed-nc:
51 pareggi, entrambe a zero RECOVERED. Sono contrasti operativi su questo
blocco, non stime ufficiali.

## Repair

Undici stati eleggibili su nove query distinte: quattro D-auto e sette
D-chain. Tutti i cinque bracci completano ogni stato partendo dallo stesso S0,
verificato per hash. I piani iniziali mancanti non vengono riparati.

| Substrato | Eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| D-auto | 4 | 4 | 3 | 4 | 3 | 0 |
| D-chain | 7 | 5 | 6 | 6 | 6 | 0 |

Sul denominatore di 51, D-auto termina a **40 RECOVERED** con R1/R4, 39 con
R2/R5 e 36 con globale; D-chain a **41** con R2/R4/R5, 40 con R1 e 35 con
globale. Non viene scelto ex post il braccio migliore per query. Su D-auto
R5 perde uno stato che R4 recupera (riga 702); lo stato D-chain della riga 736
non viene recuperato da alcun braccio.

Per R5 vs globale, D-auto osserva tre vittorie, zero sconfitte e un pareggio
(p esatto 0,25; intervallo Wilson–Bonferroni 95% della differenza circa
[−29,8; +96,3] punti); D-chain sei vittorie, zero sconfitte e un pareggio
(p 0,031 nominale, senza correzione per i quattro confronti per substrato;
intervallo Wilson–Bonferroni circa [+1,9; +97,9] punti). Sul denominatore di
51 la differenza end-to-end è +5,9 punti per D-auto e +11,8 per D-chain.
Quattro e sette stati non sostengono una graduatoria generale fra i
selettivi, che differiscono al più di uno stato.

Il globale prova 66 candidati: 40 rifiuti parser, 24 rifiuti per score e due
accettazioni senza RECOVERED (un FAIL residuo ciascuna). Il limite delle liste
di attrazioni cercate come singolo nome resta visibile: 78/82 finding activity
FAIL B0 e 25/31 nei candidati globali valutati riguardano liste le cui singole
voci hanno lookup pubblico unico. È diagnostica senza rescoring; non prova
tutti gli altri vincoli né consente di leggere lo zero globale come pura
incapacità del modello. Nessun parser o verificatore è stato corretto sulla
base dei blocchi 1–3.

## Costi fisici

| Metrica | Osservato | Massimo autorizzato |
| --- | ---: | ---: |
| Chiamate logiche | 1.764 | 7.293 |
| Tentativi fisici | 1.764 | 14.586 |
| Output riservato | 2.949.632 | 15.353.856 |
| Input token riportati | 10.881.895 | — |
| Output token riportati | 298.102 | — |

Usage input/output disponibile per tutte le risposte. Reasoning token sempre
assenti: **sconosciuti, non zero**; reasoning_content presente in 1.518
risposte. Finish reason stop in 1.762 risposte e length in due: questi ultimi
sono esiti di contenuto, non errori di trasporto. Somma tempi HTTP
**19.447,17 s**, massimo singola risposta **79,45 s**. Tutti i ledger fisici
hanno un artefatto terminale (1.764 claimed, sending e completed); zero retry,
uncertain e tentativi falliti. Output riservato e token riportati non sono un
costo monetario.

R5 vs globale riserva mediamente meno output (−17.408 token D-auto,
−15.652,6 D-chain) e richiede meno chiamate (−2,5 e −1,57), ma più input
(+5.732,5 e +11.240,7 token). HTTP medio −29,88 s su D-auto e −19,88 s su
D-chain. Sono quattro/sette coppie e le medie mescolano stati con esiti
diversi: nessun risparmio generale dimostrato.

## Lettura dei risultati e confronto con i blocchi 1–2

Le cifre cumulative sommano i tre blocchi resilienti (52 + 52 + 51 = 155
query disgiunte, stesso protocollo salvo righe/offset). Sono descrittive di
sviluppo post-test: niente pooling inferenziale formale, nessuno score
ufficiale. Restano 153 query del test GLM nei blocchi 4–6.

| Condizione | RECOVERED B1 | B2 | B3 | Totale / 155 |
| --- | ---: | ---: | ---: | ---: |
| B0 | 0 | 0 | 0 | 0 |
| D-fixed | 0 | 0 | 0 | 0 |
| D-chain | 40 | 37 | 35 | 112 (72,3%) |
| D-auto | 40 | 35 | 36 | 111 (71,6%) |
| D-fixed-nc | 0 | 0 | 0 | 0 |
| D-chain-nc | 6 | 6 | 7 | 19 (12,3%) |

1. **Il blocco 3 replica il quadro dei primi due.** Gli ordini di grandezza
   e i segni dei contrasti sono gli stessi in tutti e tre i blocchi; nessun
   blocco presenta un'inversione.
2. **Grafo LLM e catena fissa restano indistinguibili.** D-auto vs D-chain
   accumula 15 vittorie, 16 sconfitte e 124 pareggi su 155 (−0,6 punti).
   I dati non mostrano un vantaggio del grafo generato dall'LLM; non provano
   neppure l'equivalenza.
3. **Il contesto fra nodi è il fattore dominante osservato.** La catena con
   contesto supera quella senza contesto di 54,9 punti nel blocco 3 (28
   vittorie, zero sconfitte); nel cumulato 112 RECOVERED contro 19. Le fixed
   restano a zero con e senza contesto: fra i 31 piani D-fixed consegnati
   nel blocco 3 tutti falliscono la diversità dei ristoranti e 25 quella
   delle attrazioni, come nel blocco 1. Il disegno non isola il meccanismo
   causale.
4. **B0 zero va letto con cautela.** B0 consegna quasi sempre un piano
   (150/155), ma nessuno passa. La diagnostica delle attrazioni indica che
   78/82 finding activity FAIL del blocco 3 (228/236 nel cumulato) cadono su
   liste le cui voci, prese singolarmente, hanno lookup pubblico unico: una
   parte dello zero dipende dalla rappresentazione richiesta dal verificatore
   congelato, non necessariamente da attrazioni inventate. Non viene fatto
   rescoring.
5. **Repair selettivo sì, globale no, ma con un confondente.** Su 25 stati
   eleggibili cumulati (10 D-auto, 15 D-chain) i selettivi recuperano 5–8
   stati D-auto e 10–13 D-chain; il globale zero. Il 54% dei 150 candidati
   globali è rifiutato dal parser (sintassi non supportata attorno alle
   righe 29–34) e le quattro accettazioni non arrivano a RECOVERED; vale anche
   il limite delle liste di attrazioni. Il vantaggio selettivo è quindi
   misurato contro un globale penalizzato anche dal formato e dal
   verificatore, non soltanto dalla strategia.
6. **Nessuna graduatoria fra R1, R2, R4 e R5.** Nel blocco 3 R1/R4 sono avanti
   su D-auto, R2/R4/R5 su D-chain; nel cumulato R2 e R5 recuperano 13/15 su
   D-chain, R2 8/10 su D-auto, R5 soltanto 5/10. Le differenze sono di uno-tre
   stati.
7. **Il blocco 3 ha più stati eleggibili (11 contro 6–8) e per questo più
   chiamate** (1.764 contro 1.599–1.822). Il costo resta stabile: circa 34
   chiamate logiche e 55.000–58.000 token output riservati per query.
8. **Il trasporto con scadenze lunghe è stato superfluo, ma innocuo.** Su
   5.185 chiamate dei tre blocchi: zero retry, zero uncertain, zero failure.
   La risposta più lenta del blocco 3 ha richiesto 79 s, contro un massimo di
   1.200 s per tentativo. I tre blocchi hanno sommato circa 15,6 ore di HTTP.

Limiti: stesso seed e stesso verificatore operativo in tutti i blocchi;
contrasti e p-value per blocco sono esplorativi e non corretti per l'intera
famiglia; l'Official Evaluator non è stato usato e resta da verificare la
compatibilità degli export con la sua versione esatta.

## Audit, analisi ed export

[Metriche aggregate](glm_scoped_block3_20261120.metrics.json).
Raw originali in `results/rq0/glm308_scoped_resilient_v1_seed42/<sha>/`;
analisi in `results/rq0/glm308_scoped_resilient_analysis/<sha>/`, dove `<sha>`
è l'hash canonico completo riportato sopra.

File salvati: `operational-analysis.json`, `audit-and-metrics.json`,
`diagnostics.json`, `raw-inventory.sha256.json`, `analysis-provenance.json`,
`exports-validation.json` e `exports/`. L'analizzatore comune
`analyze_final_test_campaign.py` è stato eseguito con socket bloccate. La
diagnostica riusa una copia locale dell'analizzatore del blocco 1 con soli
binding, runner, root e offset del blocco 3, più il denominatore di copertura
51 al posto di 52 scritto nel codice; sorgente e hash della derivazione sono
registrati e conservati con il lancio, insieme al validatore degli export.

Audit: 118 sorgenti e dataset pinned verificati, riepiloghi per query
coerenti, undici stati con S0 condiviso fra bracci, **31.094 file raw**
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
soltanto runner e test del blocco 3, il nuovo manifest, questo report e le
metriche aggregate. Il blocco 4 non è stato avviato e richiede una nuova
autorizzazione.
