# GLM scoped — analisi del blocco 1, 19 novembre 2026

Il run termina con **52/52 flussi completi**, zero failure di trasporto,
retry o uncertain. D-auto e D-chain ottengono entrambi **40/52 RECOVERED
iniziali (76,9%)**. Il repair non mostra una superiorità generale di R5:
su D-auto recupera **1/4**, contro R2 **4/4** e R1/R4 **2/4**; su D-chain R5
e R2 recuperano **4/4**, contro R1/R4 **3/4**. Il globale recupera **0/4**
in ciascun substrato, con problemi documentati di parser e misura.

Sono risultati **operativi descrittivi di sviluppo post-test**, non score
ufficiali. Quattro stati per substrato non sostengono graduatorie robuste.
Il completamento del flusso significa che il runner ha processato tutte le
condizioni previste, non che ogni condizione abbia consegnato un piano valido.

## Protocollo, provenienza e integrità

Manifest `protocols/glm308_scoped_resilient_v1_seed42/block_1_52.json`, SHA-256
canonico `4811ea151af632347eae930046723bed03c393f72eae2de91c62001f9c5e4c58`.
Versione `tp-glm308-scoped-block1-long-deadlines-v1`; GLM `lab-glm53-fast`,
reasoning default, temperatura zero, concorrenza uno. Esecuzione dal
**18 novembre, 18:41:10 al 19 novembre, 00:13:22 CET**, circa **5 h 32 min 12 s**,
exit code 0.

Prime 52 query dell'ordine seed 42 della popolazione test di tre giorni,
identiche al blocco GLM v3. È una nuova generazione completa, con estrazione
GLM per query: non si riprende il blocco storico consumato. Il chiarimento
segments è esattamente `SCOPED_RULE` tramite `scoped` del pilot train; nessuna
modifica a parser, grounding, status/unknowns o verificatore. Resta soltanto
la normalizzazione di artifact_version già prevista dalla v3.

Timeout connessione/lettura/tentativo 300/900/1.200 s, un retry dopo 30 s
solo per mancato invio attestato, ledger distinto; scadenza logica 2.430 s.
Nessun retry è stato necessario. Non si può attribuire causalmente ai timeout
maggiori la buona riuscita: la risposta HTTP più lenta è durata 73,64 s e
non è stato osservato un errore di connessione.

L'audit offline ha verificato **118 hash di sorgenti**, il dataset pinned,
manifest, riepiloghi per query, identità/parametri delle richieste, ledger
fisici e cinque bracci sul medesimo S0 in tutti gli otto stati eleggibili.
Inventariati **32.209 file raw**, con confronto SHA-256 prima/dopo l'analisi:
nessuna modifica. Nessun modello o Official Evaluator è stato interrogato.

## Copertura del prefisso e costruzione

Le 52 estrazioni GLM si dividono in **46 prefissi utilizzabili** e sei rifiuti
prima di segments. Tutte le **46/46 risposte segments effettivamente richieste**
hanno status complete, unknowns vuoti e superano il gate originale. Nessun
fallimento per temporal_feasibility_unverified fuori scope in questo run.
È evidenza di utilizzabilità nel run; non una nuova prova causale appaiata
contro il vecchio prompt su tutte le stesse query.

Tre rifiuti (`test:32`, `test:406`, `test:5`, indici originali zero-based)
sono `interpretation_incomplete`, con `constraint_not_in_evidence`: i primi e
l'ultimo introducono avoid_self_driving con evidenza che descrive soltanto il
tragitto; il secondo ha un frammento di evidenza per pets che non basta al
controllo congelato. Gli altri tre (`48`, `727`, `105`) dichiarano un terminale
esplicito incompatibile con il circuito chiuso del benchmark. Non vengono
forzati a un'interpretazione comoda o esclusi dal denominatore di 52.

| Condizione | Piani consegnati / 52 | Senza consegna | RECOVERED iniziali / 52 |
| --- | ---: | ---: | ---: |
| B0 | 50 | 2 | 0 (0.0%) |
| D-fixed | 30 | 22 | 0 (0.0%) |
| D-chain | 44 | 8 | 40 (76.9%) |
| D-auto | 44 | 8 | 40 (76.9%) |
| D-fixed-nc | 27 | 25 | 0 (0.0%) |
| D-chain-nc | 36 | 16 | 6 (11.5%) |

B0 consegna 50 piani, ma sei restano senza valutazione per il prefisso
inutilizzabile. Dei 44 con outcome assegnato, 43 hanno report con finding e
uno (`test:106`) fallisce la proiezione con route_city_coverage_order.
I due piani B0 non parsabili (`399`, `357`) hanno campi mancanti/riordinati
nel terzo giorno. Gli otto esiti B0 senza outcome non sono otto piani assenti.

D-auto e D-chain hanno ciascuno sei esclusioni di prefisso e due rifiuti
locali. Su tutti i 52 indici hanno cinque vittorie e cinque sconfitte appaiate,
42 pareggi, differenza zero e p esatto bilaterale 1. L'intervallo
Wilson–Bonferroni 95% della differenza è circa **[−18,9; +18,9] punti
percentuali**: non prova equivalenza. Le 46 generazioni di task graph D-auto
superano la fase A strutturale; questo non dimostra un vantaggio sul piano.

La catena con contesto recupera 40 query contro le sei senza contesto:
34 vittorie, zero sconfitte, differenza **65,4 punti percentuali** nel run.
La differenza delle differenze struttura × contesto è anch'essa 65,4 punti.
Le condizioni fixed non recuperano alcun piano: fra i consegnati, tutte
ricevono un finding FAIL sulla diversità dei ristoranti (30/30 e 27/27),
molte su quella delle attrazioni (26/30 e 24/27).
I risultati sostengono l'utilità del contesto nel disegno osservato; non
isolano causalità generale degli archi o una superiorità del grafo LLM.
I contrasti secondari e i loro p-value restano esplorativi e non corretti
per l'intera famiglia di confronti.

### Rifiuti locali di costruzione

Fra le 230 condizioni DAG con prefisso utilizzabile, 181 consegnano e **49**
falliscono il contratto/grounding. Replay offline con registro e validator
originali, senza riscrivere le risposte:

| Causa del primo rifiuto | Conteggio |
| --- | ---: |
| ungrounded_entity | 18 |
| bundle_day_partition | 15 |
| JSON malformato | 10 |
| ungrounded_transfer | 5 |
| budget_allocation_contract | 1 |

I 15 bundle_day_partition non indicano date sbagliate: dodici risposte
contengono due record attrazione sul giorno 2 e tre ne contengono tre, mentre
il contratto richiede uno. TravelPlanner può rappresentare più attrazioni
nel piano completo; il rifiuto riguarda quel contratto di nodo.

I 18 ungrounded_entity non vanno chiamati automaticamente allucinazioni:
sei risposte hanno un campo scalar contenente nomi separati da punto e
virgola, una incontra due record pubblici con lo stesso nome; le altre
hanno lookup scalar senza corrispondenza unica. Questi conteggi riguardano
risposte, non entità distinte, e non isolano tutte le cause semantiche.
I cinque transfer falliti e il budget contract restano rifiuti del criterio
congelato; non viene ignorato alcun controllo per migliorare i numeri.

## Repair: denominatori e risultati appaiati

Sono eleggibili **quattro stati D-chain e quattro D-auto**, appartenenti in
questo blocco a **otto query distinte**. Si tratta solo di piani iniziali
consegnati ma non RECOVERED. Gli otto piani mancanti per substrato non vengono
riparati; le 40 query già recuperate non consumano repair. Ogni stato ha
cinque bracci completi dallo stesso snapshot, verificato per hash.

| Substrato | Eleggibili | R1 | R2 | R4 | R5 | Globale |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| D-chain | 4 | 3 | 4 | 3 | 4 | 0 |
| D-auto | 4 | 2 | 4 | 2 | 1 | 0 |

Sul denominatore pianificato di 52, D-auto passa da 40 a **41 con R5 (78,8%)**,
42 con R1/R4 (80,8%) e **44 con R2 (84,6%)**; con globale resta a 40.
D-chain passa a **44 con R5/R2 (84,6%)**, 43 con R1/R4 (82,7%), 40 con globale.
Sono piani finali per strategia; non si sceglie ex post il braccio migliore
per ciascuna query.

| Indice test | Substrato | R1 | R2 | R4 | R5 | Globale |
| --- | --- | --- | --- | --- | --- | --- |
| 692 | D-chain | sì | sì | sì | sì | no |
| 357 | D-auto | sì | sì | sì | no | no |
| 746 | D-auto | no | sì | no | no | no |
| 758 | D-auto | no | sì | no | no | no |
| 86 | D-chain | sì | sì | sì | sì | no |
| 17 | D-auto | sì | sì | sì | sì | no |
| 728 | D-chain | no | sì | no | sì | no |
| 380 | D-chain | sì | sì | sì | sì | no |

Il contrasto primario **D-auto R5 vs globale** osserva 1/4 contro 0/4:
una vittoria, zero sconfitte, tre pareggi; differenza +25 punti, p esatto
bilaterale **1,0**, intervallo Wilson–Bonferroni 95% **[−51,9; +74,1] punti**.
Su D-chain: 4/4 contro 0/4, p **0,125**, intervallo **[−11,3; +100] punti**.
Il bootstrap D-chain [100;100] riflette la degenerazione di quattro successi
nel campione e non incertezza nulla: per questo si riporta anche l'intervallo
con score. Gli intervalli proteggono i due tassi di discordanza del singolo
contrasto, non tutta la famiglia di analisi o i futuri blocchi.

R5 non supera R4 su D-auto: una sconfitta e tre pareggi; su D-chain una
vittoria e tre pareggi. R2 recupera tutti gli otto stati osservati, ma il
campione è troppo piccolo per dichiararlo vincitore generale o cambiare
policy/blocchi successivi sulla base di questo test.

### Cosa succede nei tre D-auto non recuperati da R5

- `test:357`: budget iniziale e finale non soddisfatti. R5 accetta alcuni
  miglioramenti ma, dopo 12 chiamate, il miglior piano costa 2.750 USD su
  2.300, ancora 450 oltre budget. R1/R2/R4 recuperano lo stesso S0.
- `test:746`: R5 rimuove il finding sui pasti mancanti ma resta il vincolo
  delle quattro cucine. Diverse proposte sono rifiutate per score non
  migliorato; arresto per wallet insufficiente dopo 12 chiamate. R2 recupera.
- `test:758`: vengono risolti finding su presenza pasti/budget, ma nel
  miglior piano finale manca la cucina italiana. Arresto dopo 11 chiamate,
  wallet insufficiente per i candidati rimasti. R2 recupera.

Queste tracce mostrano progressi parziali e candidati non accettati, non una
causa unica dimostrata della differenza tra policy. Le generazioni e le
chiusure sono diverse; nessun intervento controfattuale viene simulato.
Nel repair selettivo si osserva anche una risposta troncata (finish_reason
length), scartata da R2/D-chain; quel braccio recupera successivamente entro
il wallet. È un rifiuto di contenuto, non un errore di trasporto o un retry.

## Limiti del globale e della misura B0

I globali effettuano **48 candidati**, sei per ciascuno degli otto stati:
25 vengono rifiutati dal parser, 22 vengono valutati ma rifiutati per score,
uno viene accettato senza arrivare a RECOVERED. I 25 errori parser riportano
esclusivamente unsupported syntax su righe di prosa aggiuntiva: non vengono
ripulite, rivalutate o riutilizzate. Pertanto lo zero globale non equivale a
48 generazioni senza un itinerario o a impossibilità di riparare il budget.

È confermato anche qui il limite delle liste di attrazioni cercate come un
solo nome. Fra **82 finding activity FAIL di B0**, 81 riguardano campi le cui
singole voci, separate da punto e virgola, hanno ciascuna una corrispondenza
pubblica unica. Nei report dei candidati globali valutati: **18/18** finding
D-auto e **16/16** D-chain hanno la stessa proprietà. Sono occorrenze per
candidato/giorno, non query indipendenti. Questo lookup diagnostico non prova
tutti i vincoli di città/tempo e **non ricalcola score**: documenta un limite
di misura che ostacola la lettura dello zero come pura incapacità del modello.

Non si corregge il verificatore tra blocchi. Un eventuale rescoring futuro
sarà una linea distinta: non ricreerebbe il feedback di repair che un altro
verificatore avrebbe prodotto durante la generazione.

## Costi fisici e confronto fra bracci

| Metrica | Osservato | Tetto |
| --- | ---: | ---: |
| Chiamate logiche | 1.822 | 7.436 |
| Tentativi fisici | 1.822 | 14.872 |
| Output riservato | 2.991.104 | 15.654.912 |
| Input token riportati | 10.942.088 | — |
| Output token riportati | 307.469 | — |

Usage input/output disponibile per tutte le 1.822 risposte. Reasoning token
assenti in tutte: **sconosciuti, non zero**; reasoning_content presente in
1.598 risposte, coerentemente con il profilo default, senza quantificazione
attestata dei token interni. Somma durate HTTP **19.838,82 s**, distinta dalla
durata del processo. Nessun ledger fisico incerto o senza artefatto terminale.
L'output riservato consumato è circa il 19,1% del tetto: non è un costo
monetario, né la somma di tutti i budget nominali di bracci mai eseguiti.

Mediane sui quattro bracci eleggibili per substrato:

| Substrato | Braccio | Chiamate | Output riservato | HTTP secondi |
| --- | --- | ---: | ---: | ---: |
| D-auto | R1 | 7.5 | 12,288 | 127.5 |
| D-auto | R2 | 11.5 | 15,616 | 167.7 |
| D-auto | R4 | 12.0 | 15,616 | 176.0 |
| D-auto | R5 | 11.5 | 19,968 | 191.5 |
| D-auto | global | 6.0 | 24,576 | 125.1 |
| D-chain | R1 | 6.5 | 11,264 | 74.4 |
| D-chain | R2 | 7.5 | 12,288 | 94.1 |
| D-chain | R4 | 7.5 | 12,288 | 87.1 |
| D-chain | R5 | 2.5 | 5,120 | 26.9 |
| D-chain | global | 6.0 | 24,576 | 103.0 |

Su D-auto R5 usa mediamente **tre chiamate in più** e **61,9 s HTTP in più**
del globale, pur riservando 8.960 token output in meno; i token di input sono
in media 46.122,75 in più, quelli output 347 in meno. Su D-chain R5 usa in
media 1,75 chiamate e 34,0 s HTTP in meno del globale, ma 7.557,5 token input
in più; output effettivo inferiore di 1.923,25. Sono quattro coppie per
confronto. Non si dichiara risparmio generale di token totali, latenza o denaro.
I costi end-to-end per strategia addebitano il prefisso condiviso una volta;
non vanno sommati fra condizioni per ricostruire il costo fisico del run.
I nulli dell'analizzatore sono mantenuti e i totali fisici derivano dai ledger.

## Artefatti salvati e riproducibilità

[Metriche aggregate e contrasti](glm_scoped_block1_20261119.metrics.json).
I dettagli per query, curve a budget, replay dei validator, inventario SHA-256
e **16 export** da 1.000 posizioni originali sono salvati localmente sotto:

```text
results/rq0/glm308_scoped_resilient_analysis/4811ea151af632347eae930046723bed03c393f72eae2de91c62001f9c5e4c58/
```

File: `operational-analysis.json`, `diagnostics.json`, `audit-and-metrics.json`,
`additional-validation-shapes.json`, `raw-inventory.sha256.json`, `exports/`.
Gli export preservano idx 1–1000, piani vuoti fuori dal blocco o senza consegna,
identità originale dei casi e hash di ciascun file; non sono score ufficiali.
I raw e i ledger rimangono nella directory del run originale e non sono in Git.
L'inventario è una verifica di integrità, non un backup su altro dispositivo.

Per riprodurre l'analisi in una directory nuova, eseguire l'analizzatore comune
con --output <nuova-directory>/operational-analysis.json e poi
`scripts/analyze_glm_scoped_block1.py --run-dir <run> --output-dir <nuova-directory>`
con PYTHONPATH=src. Il secondo impone guardie offline alle socket, verifica
hash/fonti/dataset, confronta gli artefatti prima/dopo ed esporta i sedici file.
La diagnostica supplementare delle forme registra conteggi di giorni e
cardinalità dei lookup scalar, senza intervenire sulle risposte.

Durante l’analisi nessuna modifica a src/, Qwen, vecchi manifest, parser,
grounding, verificatore o progetto tesi. La successiva pubblicazione Git del
lavoro GLM è stata autorizzata dal proprietario il 19 novembre. Nessuna conclusione cross-model
viene tratta dal confronto con Qwen: oltre al backbone, differiscono prompt
segments e profili reasoning; i blocchi hanno anche dimensioni diverse.

## Preparazione del blocco 2

Il runner long-deadlines del blocco 1 è congelato e rifiuta gli altri blocchi.
Per mantenere il suo hash è stato aggiunto soltanto
`scripts/glm_scoped_block2_resilient.py`, copia isolata con binding al secondo
blocco e offset **52**. Riusa il medesimo trasporto 300/900/1.200 s, attesa
30 s e un solo retry attestato. Dieci test offline passano, inclusi matrice,
S0 condivisi, isolamento Qwen, default reasoning, retry, disgiunzione delle
52 nuove query e conservazione dell'offset per la rotazione dei bracci.
Nessuna modifica guidata da questi risultati entra nella matrice del blocco 2.

Manifest `protocols/glm308_scoped_resilient_v1_seed42/block_2_52.json`;
SHA-256 canonico
`03e823addc8a5214d9cea08c70c30043f8963a64f61bdfc613cbe7783885efc5`.
Massimi invariati: 7.436 chiamate logiche, 14.872 tentativi fisici,
15.654.912 token output riservati. Tutti i nove manifest storici Qwen/GLM
si ricostruiscono identici e il blocco 1 long-deadlines resta ricostruibile.

**Il blocco 2 non è stato avviato da questa analisi.** I blocchi 3–6 restano
quelli preparati con i precedenti timeout finché non viene chiesta una loro
revisione esplicita; nessun avvio o cambio di manifest automatico.

## Conservazione per il futuro Official Evaluator e pubblicazione

Il 19 novembre è stato verificato che tutte le richieste/risposte, i ledger,
i piani iniziali e finali, le tracce di repair e i sedici export sono ancora
presenti. Ogni export ha 1.000 idx originali consecutivi, campi del piano
verificati e piani vuoti fuori dalle 52 query del blocco o senza consegna.
Sono sei condizioni iniziali e dieci combinazioni substrato/braccio, con hash
individuali nelle metriche. Gli output sono conservati: per applicare in
futuro l'Official Evaluator non occorre rigenerare i piani di questo blocco.
La compatibilità con l'esatta versione dell'evaluator e l'ammissibilità e il
denominatore della submission parziale restano da verificare prima dello
scoring ufficiale. I futuri blocchi potranno essere aggregati per idx senza
confondere i diversi bracci o sostituire gli esiti mancanti.

Archivio locale completo, creato in esclusiva e verificato rileggendo ogni
membro:

```text
results/rq0/backups/glm_scoped_block1_20261119.tar.gz
SHA-256: 9e4809b31273c752f22f6b022de70d8e089e97dc9e972167087d0fad42f9256d
```

83.026.254 byte; 32.380 file, inclusi 32.209 raw originali, analisi/export,
log/PID/exit, snapshot dei 118 sorgenti congelati, manifest di riferimento
e test CSV pinned. Inventario e attestazione di verifica in
`glm_scoped_block1_20261119.archive-index.sha256.json` e
`glm_scoped_block1_20261119.integrity.json` nella stessa directory backup;
record riepilogativo anche nelle metriche versionate. I raw originali non
sono stati modificati o spostati. È una copia sullo stesso Mac, non un backup
remoto: non protegge dalla perdita del dispositivo.

Per la pubblicazione autorizzata vengono inclusi soltanto script/test GLM,
protocolli, report/metriche aggregate e guide. Dataset,
raw, export e archivio restano ignorati da Git; nessuna credenziale viene
inclusa. I file Qwen e generalization di altre attività non vengono aggiunti.
Qualificazione prima della pubblicazione: 38 test GLM offline passati;
ricostruzione dei manifest storici e conservazione dei freeze del blocco 1.
La pubblicazione non autorizza l'avvio del blocco 2 o di altri esperimenti.
