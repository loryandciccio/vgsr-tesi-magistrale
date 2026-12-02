"""Numbers and short texts of the thesis tables that exist only in markdown reports, transcribed by hand.

Every block names its source file and section; the numbers are copied as written there, the wording is rewritten
with the thesis names (stile.py): no code name and no version number. tabelle_report.py turns them into tabulars.
Tables whose numbers are in a metrics JSON are computed there, not transcribed here.
"""

# ------------------------------------------------------------------------------------------------------------
# Validation and ablation on TravelPlanner, 60 held-out queries, official evaluator after the freeze.
# Sources: docs/cohort_v4_3_validation_live_20261110.md, "Punteggio ufficiale";
#          docs/cohort_v4_3_ablation_live_20261111.md, "Punteggio ufficiale".
# Columns: delivered, commonsense micro, commonsense macro, hard macro, valid (full pass), all out of 60.
VALIDATION = [
    ('Grafo del piano (prova preregistrata)', [
        ('GI', 42, 0.502, 0, 28, 0),
        ('GC', 42, 0.675, 30, 25, 25),
        ('GM', 42, 0.673, 29, 27, 26),
    ]),
    ('Archi e contesto (ablazione preregistrata)', [
        ('GI senza contesto', 35, 0.363, 0, 0, 0),
        ('GC senza contesto', 36, 0.500, 0, 0, 0),
    ]),
    ('Riferimenti sulle stesse richieste', [
        ('LLM da solo', 60, 0.931, 29, 30, 15),
        ('Prima struttura, senza riparazione', 34, 0.356, 0, 0, 0),
        ('Prima struttura + RG', 34, 0.504, 13, 14, 8),
    ]),
]

# Preregistered tests: (comparison, role, wins, losses, p, p Holm or None).
# Sources: cohort_v4_3_validation_live "Analisi pre-registrata" and secondary table;
#          cohort_v4_3_ablation_live "Analisi pre-registrata" and "Secondari";
#          docs/phase_b_validation_test_live_20261112.md "Endpoint primario" and "Secondari".
TEST_PREREGISTRATI = [
    ('Grafo del piano, 60 richieste', [
        ('GC contro GI', 'primaria', 25, 0, 6.0e-8, 1.2e-7),
        ('GM contro GI', 'primaria', 26, 0, 3.0e-8, 8.9e-8),
        ('GM contro GC', 'primaria', 4, 3, 1.0, 1.0),
        ('GC contro LLM da solo', 'secondaria', 16, 6, 0.052, None),
        ('GM contro LLM da solo', 'secondaria', 17, 6, 0.035, None),
    ]),
    ('Archi e contesto, 60 richieste', [
        ('GC contro GC senza contesto', 'primaria', 25, 0, 6.0e-8, 1.2e-7),
        ('GC senza contesto contro GI senza contesto', 'primaria', 0, 0, 1.0, 1.0),
        ('GC senza contesto contro LLM da solo', 'secondaria', 0, 15, 6e-5, None),
    ]),
    ('Ordine della riparazione, 75 piani da riparare', [
        ('RBC contro RB', 'primaria', 7, 0, 0.0156, None),
        ('RB contro RS', 'secondaria', 1, 1, 1.0, 1.0),
        ('RS contro RG', 'secondaria', 0, 0, 1.0, 1.0),
        ('RBC contro RG', 'secondaria', 7, 0, 0.0156, 0.047),
    ]),
]

# Official violations per rule on the delivered plans (count, delivered).
# Source: cohort_v4_3_ablation_live "Violazioni ufficiali per regola". None: not evaluated (official gating).
ABLAZIONE_COLONNE = ('GI senza contesto', 'GC senza contesto', 'GI', 'GC')
ABLAZIONE_REGOLE = [
    ('Alloggio assente', [(35, 35), (35, 36), (12, 42), (12, 42)]),
    ('Ristoranti ripetuti', [(35, 35), (9, 36), (42, 42), (0, 42)]),
    ('Attrazioni ripetute', [(35, 35), (3, 36), (41, 42), (0, 42)]),
    ('Costo oltre il budget', [None, (1, 36), (2, 42), (5, 42)]),
]

# Repair on 75 held-out plans to repair (GI 42, GC 17, GM 16), 12 calls each.
# Source: phase_b_validation_test_live_20261112.md, "Descrittive". Order of the columns: RG, RS, RB, RBC.
RIPARAZIONE_VALIDATION_COLONNE = ('RG', 'RS', 'RB', 'RBC')
RIPARAZIONE_VALIDATION = [
    ('Piani validi, su 75', (4, 4, 4, 11)),
    ('\\quad partendo da GI (42)', (0, 0, 0, 2)),
    ('\\quad partendo da GC (17)', (0, 0, 1, 3)),
    ('\\quad partendo da GM (16)', (4, 4, 3, 6)),
    ('Salvati entro 4 chiamate', (0, 3, 0, 8)),
    ('Salvati entro 12 chiamate', (3, 3, 3, 10)),
    ('Chiamate spese', (631, 431, 833, 721)),
    ('Token di output', (82119, 64344, 112218, 110147)),
]
# 'Salvati entro' counts the verifier's verdict (operational recovery), the first row the official evaluator.

# Repair pilots on the development queries, each step changes one thing in the selective repair.
# Source: docs/decisions.md, entries of 11/11 (first pilot), 15/11 (two pilots) and 16/11 (last pilot).
# (what changes, plans to repair, valid RS/RB/RBC, calls RS/RB/RBC, saved within 4 calls RS/RB/RBC; None: not reported)
PILOTI = [
    ('Prima versione', 42, (7, 9, 15), (240, 414, 369), (None, 0, 10)),
    ('Ripristinata la regola sulla versione dei nodi', 42, (20, 20, 25), (305, 387, 306), (8, 0, 21)),
    ('Tolti dai candidati i nomi già usati', 22, (11, 10, 9), (167, 214, 159), (8, 0, 9)),
    ("L'alloggio lo sceglie il codice", 22, (14, 14, 14), (132, 175, 135), (11, 0, 13)),
]

# ------------------------------------------------------------------------------------------------------------
# Trip hypotheses fixed before each run: (hypothesis, outcome, numbers). Hypotheses 1 and 2 are confirmatory
# (Holm on two tests), the others exploratory.
# Sources: trip/docs/ipotesi_np_trip_v1_3_20261125.md and ..._v1_4_20261125.md (statements);
#          kernel_v1_live_np_trip_v1_3_20261125.md and ..._v1_4_20261126.md, "Verifica delle ipotesi" (outcomes).
IPOTESI_PRINCIPALE = [
    ('La struttura batte l\'LLM da solo: primo piano con GV e con GC',
     'confermata',
     r'23 a 1 in entrambi i confronti, $p = 3{,}0\cdot 10^{-6}$ (Holm $6{,}0\cdot 10^{-6}$)'),
    ('Il backtracking batte la costruzione greedy di almeno 25 piani su 60, e la greedy risolve quasi solo '
     'record che risolve anche il backtracking',
     'confermata',
     r'differenza minima 28 (GV + RG: 51 contro 23), $p \le 5{,}8\cdot 10^{-8}$; al più 1 record risolto solo '
     r'dalla greedy'),
    ('Con il backtracking la riparazione salva al più 3 piani',
     'confermata',
     'RG 1, RB 0, RBC 0, con GV e con GC'),
    ('Con la costruzione greedy la riparazione salva da 0 a 15 piani, e RG non fa peggio di RB e RBC',
     'smentita sul primo punto, confermata sul secondo',
     'RG salva 16 piani con GV (uno oltre l\'intervallo) e 15 con GC; RB e RBC 0 con GV e 4 con GC'),
    ('GC almeno pari a GV ovunque, con al più 5 piani di differenza',
     'smentita sul primo punto, confermata sul secondo',
     r'costruzione greedy + RG: GC 22, GV 23 ($p = 1$); altrove pari, o GC avanti di 4 ($p = 0{,}125$)'),
    ('La ricerca deterministica risolve almeno 58 record su 60',
     'confermata',
     '60 su 60; soluzione ufficiale ritrovata in 60 su 60'),
    ('Nessun piano coincide con la soluzione ufficiale senza essere valido per il verificatore',
     'confermata',
     '0 casi'),
    ('Almeno due terzi dei fallimenti del backtracking sono viaggi da 8 o più città, soprattutto per '
     'budget di chiamate',
     'confermata',
     '7 su 9 (RG) e 7 su 10 (RB e RBC); primi piani non validi: 6 per budget esaurito, 4 senza alternative'),
    ('Esecuzione pulita, fra 4.000 e 8.500 chiamate',
     'confermata',
     'replica dei dati identica, 0 richieste incerte, 4.947 chiamate, circa 3 ore e 20 minuti'),
]

IPOTESI_REPLICA = [
    ('La struttura batte l\'LLM da solo: primo piano con GV e con GC',
     'confermata',
     r'28 a 2, $p = 8{,}7\cdot 10^{-7}$ (Holm $1{,}7\cdot 10^{-6}$)'),
    ('Il backtracking batte la costruzione greedy di almeno 20 piani su 60',
     'confermata sulla direzione, smentita sulla soglia',
     r'significativa in ogni configurazione ($p \le 2{,}1\cdot 10^{-5}$); differenza minima 19 '
     r'(GV + RG: 46 contro 27)'),
    ('Con lo scambio di tappe e la riapertura del suffisso, RB e RBC salvano chiaramente di più sulla '
     'costruzione greedy (almeno il 10\\% con GV, il 15\\% con GC)',
     'smentita',
     r'GC: 2 su 48 (4,2\%) per entrambe, non sopra il 7,5\% della run principale; GV: 2 e 1 su 48'),
    ('I tentativi di riparazione che lasciano invariati gli errori si riducono almeno della metà',
     'non conclusiva',
     r'GV 48\% e 47\% (erano 68\%), GC 36\% e 58\% (erano 56--57\%): nessuno sotto la metà'),
    ('Con GC lo scambio di tappe serve meno che con GV',
     'non conclusiva',
     'scambi applicati: GV 1 e 0, GC 0 e 0; lo scambio non è quasi mai scattato'),
    ('RG salva almeno quanto RB e RBC',
     'confermata',
     r'costruzione greedy: RG 15 e 14 contro 1--2 ($p \le 4{,}9\cdot 10^{-4}$); backtracking: 1 contro 0'),
    ('Con il backtracking la riparazione salva al più 3 piani',
     'confermata',
     'RG 1, RB e RBC 0'),
    ('La ricerca deterministica risolve almeno 58 record su 60',
     'confermata',
     '60 su 60; soluzione ufficiale ritrovata in 57 su 60'),
    ('Nessun piano coincide con la soluzione ufficiale senza essere valido per il verificatore',
     'confermata',
     '0 casi; i 3 piani validi diversi dalla soluzione ufficiale, controllati a mano, sono alternative corrette'),
    ('GC e GV differiscono al più di 2 piani con il backtracking e con la ricerca deterministica; con la '
     'costruzione greedy GC almeno pari a GV',
     'confermata',
     'backtracking e ricerca deterministica: differenza 0; greedy: RB 14 e 14, RBC 14 contro 13'),
    ('Esecuzione pulita, sotto le 20.000 chiamate',
     'confermata',
     'replica dei dati identica, 0 richieste incerte, nessun arresto, 5.679 chiamate, circa 3 ore e 20 minuti'),
]

# ------------------------------------------------------------------------------------------------------------
# Guide "property of the problem -> block". Source: docs/tesi_risultati_completi_20261127.md, section 9.
GUIDA = [
    ('I vincoli si possono controllare con il codice',
     'Un verificatore deterministico al centro: decide quando un piano è valido e dove sbaglia',
     'Entrambi i benchmark: nessun piano della struttura accettato a torto con Qwen'),
    ('Le decisioni si influenzano (budget comune, diversità, date)',
     'Collegare i nodi e passare il contesto calcolato; costa solo token di input',
     'TravelPlanner, Qwen: senza archi o senza contesto 0--2 piani validi su 308, con entrambi 196'),
    ('La forma del grafo non è ovvia',
     'Ricavarla dai vincoli o usare la catena, non chiederla al modello',
     'TravelPlanner: GM non supera GC in modo misurabile e costa 1,4 chiamate in più; su Trip GV vale quanto GC, ma ogni decisione vede tutto il piano parziale'),
    ('Le opzioni ammesse si possono calcolare',
     'Candidati vincolanti con backtracking',
     'Trip: 63 punti in più della costruzione greedy'),
    ('Letti i dati, il problema è solo combinatorio',
     "Ricerca deterministica; l'LLM serve solo a leggere",
     'Trip: 120 record su 120 con una chiamata (una sola evidenza)'),
    ('Nessuna catena di valori calcolati fra le posizioni',
     'Riparazione selettiva RBC: salva di più e costa meno',
     "TravelPlanner: 79\\% dei piani da riparare contro l'1--10\\% di RG; 6,3 chiamate per piano salvato"),
    ('Valori calcolati a catena (date cumulative, risorse che si consumano)',
     "Riparazione globale RG, oppure una selettiva che risalga la catena fino all'inizio",
     'Trip, costruzione greedy: RG 31\\% dei piani da riparare, la selettiva al più 7,5\\%'),
    ('La dimensione del problema varia molto',
     'Un budget di chiamate proporzionale alla dimensione, o la ricerca senza LLM oltre una soglia',
     'Trip: da 2 a 27 chiamate fra 3 e 10 città; 22 dei 25 fallimenti del backtracking da 8 città in su'),
    ('La richiesta è in linguaggio libero, con vincoli impliciti',
     'Investire nella lettura della richiesta: è il collo di bottiglia che resta',
     'TravelPlanner: 41 richieste non consegnate, quasi tutte per la lettura, contro 15 piani consegnati e non validi'),
]

# ------------------------------------------------------------------------------------------------------------
# Development history (appendix B), described by what changes, without version numbers.
# Source: docs/tesi/mappa_tesi.md, section 1 (rows 2-21 and 23-38), which cites decisions.md and the run reports.
STORIA_TRAVELPLANNER = [
    ("Misurare l'LLM da solo", 'Prompt ufficiale, una sola risposta, nessun controllo',
     '0 piani validi su 12 richieste del training set'),
    ('Costruire il piano per parti', 'Grafo del piano, verificatore con tre esiti (passa, fallisce, non si sa), '
     'registro scritto prima di ogni richiesta', 'Infrastruttura pronta; scelto un grafo compatto'),
    ('Primi piani reali', 'Ogni errore corretto nel contratto fra i nodi, non nel modello (ritorno '
     "all'origine, pasti nel giorno di viaggio)", 'Primo piano completo; verificatore e valutatore ufficiale '
     "d'accordo"),
    ('Separare il motore dal dominio', 'Nucleo generico e adattatore per TravelPlanner, con risultati identici',
     'Base di tutti gli esperimenti successivi'),
    ('Far funzionare la riparazione su 14 richieste di sviluppo', 'Contesto di budget, stanze ammesse, piano '
     'migliore conservato, diagnosi dei nomi', 'Vincoli \\emph{commonsense} dal 62,5\\% all\'84,4\\%; primo piano valido'),
    ('Leggere richieste mai viste', "Lettura con l'LLM, con citazioni letterali controllate dal codice",
     'Richieste lette in modo utilizzabile: da 3 a 43 su 60'),
    ('Prima prova su dati non visti', 'Metodo congelato, 60 richieste di validation',
     'LLM da solo 15, costruzione 0, con RG 8: serviva un grafo diverso'),
    ('Chi decide il grafo', 'Grafi GI, GC e GM; contesto lungo gli archi, liste di candidati, soglie di budget',
     'Sviluppo: GI 0, GC 11, GM 9 su 14'),
    ('Confermare sulla validation', 'Prova preregistrata sulle stesse 60 richieste', 'GC 25, GM 26, GI 0'),
    ('Separare archi e contesto', 'Ablazione preregistrata', 'Senza contesto 0 su 60, con o senza archi'),
    ('Rendere affidabile la verifica', 'Budget completo, regola dei pasti nei giorni di viaggio',
     'Accordo con il valutatore ufficiale su 110 piani su 110'),
    ('Riparare solo dove serve', 'Riparazione selettiva RS, RB e RBC con 12 chiamate a disposizione',
     'Sviluppo: RBC 15, RB 9, RS 7 su 42'),
    ('Confermare la riparazione sulla validation', 'Prova preregistrata su 75 piani da riparare',
     'RBC contro RB 7 a 0, $p = 0{,}016$'),
    ('Ricontrollare la prova', 'Trovata una regola persa nella riparazione; a temperatura 0 il modello '
     'risponde in modo diverso a 68 coppie di richieste identiche su 822', 'Criterio raggiunto, risultato confuso; '
     'validation consumata'),
    ('Correggere sulle richieste di sviluppo', 'Regola ripristinata, nomi già usati tolti dai candidati, alloggio '
     'scelto dal codice', 'RS, RB e RBC 14 su 22; RBC più veloce'),
    ('Prima campagna sul test', '154 richieste, interrotta a 114 per una richiesta senza risposta certa',
     'Nessun risultato completo'),
    ('Correggere dopo aver visto il test', 'Viaggiatore singolo di default, voli oltre la mezzanotte, più '
     'stanze, budget sforato misurato in dollari', 'Metodo finale, dichiarato sviluppato dopo il test'),
    ('Campagna finale', '308 richieste di tre giorni, Qwen e GLM',
     'Qwen GC + RBC 252, GLM GC + RV 237; LLM da solo 68 e 78'),
]

STORIA_TRIP = [
    ('Un sistema non legato a TravelPlanner', 'Nucleo generico: linguaggio dei vincoli a tre valori, grafo '
     'ricavato dai vincoli, benchmark descritto come dati', 'La descrizione di TravelPlanner concorda con il '
     'verificatore sul 94,1\\% delle coppie'),
    ('Secondo benchmark', 'Descrizione di Trip, corretta sui dati reali (voli a senso unico, finestre di date)',
     '1.600 soluzioni ufficiali su 1.600 accettate'),
    ('Primi piloti su Trip', 'Correzioni generiche al linguaggio e ai controlli',
     'Primo segnale: salva la riparazione globale, non la selettiva'),
    ('Fidarsi del verdetto', 'Nucleo di verifica: confronti tipizzati, numeri esatti, ogni valore estratto '
     'dichiarato come ipotesi', '556 risposte di Gemini corrette per il valutatore ufficiale, tutte accettate anche dal verificatore'),
    ('Prove su 2 record di sviluppo', 'Candidati vincolanti, costruzione con backtracking, ricerca '
     'deterministica di riferimento', 'Il viaggio da 8 città si risolve solo con il backtracking'),
    ('Run pilota', '30 record: backtracking, costruzione greedy, ricerca deterministica',
     'Validi: 28, 3 e 30 su 30'),
    ('Secondo modello su Trip', 'La run pilota con GLM', 'Interrotta per lentezza, nessun risultato'),
    ('Rafforzare la selettiva', 'Le correzioni della riparazione di TravelPlanner portate in RB e RBC',
     'Usate nelle due run successive'),
    ('Run principale', '60 record nuovi, ipotesi fissate prima del lancio',
     'Struttura contro LLM da solo 23 a 1; con la costruzione greedy RB e RBC 0 su 53, RG 16'),
    ('Adattare la selettiva', 'Scambio di due tappe e riapertura del suffisso del viaggio',
     'Usati nella replica'),
    ('Replica', '60 record nuovi, stessa configurazione con le due mosse nuove e limiti di risposta doppi',
     'Struttura contro LLM da solo 28 a 2; RB e RBC salvano 1--2 su 48, RG 14--15'),
    ('Capire la differenza', 'Analisi offline: località degli errori, categorie, criterio dalla descrizione',
     'Ipotesi: la selettiva funziona quando il vincolo violato legge anche la causa'),
]

# ============================================================================================================
# Descriptive tables (chapters 3-7): no numbers to compute, only facts collected from the run documents.
# ============================================================================================================

# Status of the evidence (section 3.4). Sources: docs/tesi_stato_e_confronti_20261127.md 3.7; docs/tesi/mappa_tesi.md;
# docs/tesi/domande_di_ricerca.md. (evidence, data, status, questions)
STATUTO = [
    ('Grafo del piano', 'TravelPlanner, 60 richieste di validation', 'preregistrato, dati esclusi dallo sviluppo', 'RQ1'),
    ('Archi e contesto', 'TravelPlanner, 60 richieste di validation', 'preregistrato, dati esclusi dallo sviluppo', 'RQ1'),
    ('Ordine della riparazione (RBC contro RB)', 'TravelPlanner, 75 piani della validation',
     'preregistrato, ma confuso da una regola persa nella riparazione', 'RQ3a'),
    ('Campagna completa', 'TravelPlanner, 308 richieste del test, Qwen e GLM',
     'descrittivo: metodo corretto dopo aver visto parte del test', 'RQ1--RQ5'),
    ('Metriche sul test completo', 'TravelPlanner, 1.000 richieste', "descrittivo; l'unico confrontabile con la classifica",
     'RQ1'),
    ('Run pilota', 'Trip, 30 record nuovi', 'preregistrato', 'RQ1, RQ3'),
    ('Run principale e replica', 'Trip, 60 + 60 record nuovi',
     'ipotesi fissate prima del lancio; le prime due confermative', 'RQ1, RQ2, RQ3'),
    ('Aggregato delle due run', 'Trip, 120 record', 'descrittivo, test non corretti per molteplicità', 'RQ1, RQ3'),
    ('Località, categorie, criterio dalla descrizione, costi, cache', 'run già osservate',
     'post hoc: spiega, non conferma', 'RQ3b, RQ4, RQ5'),
    ('Piloti dello sviluppo', 'TravelPlanner, 14 richieste di sviluppo; Trip, 2 record di sviluppo',
     'sviluppo, descrittivo', 'storia'),
]

# Positioning of the thesis (section 1.5): who builds the plan, who checks it, what happens after an error.
# Sources: abstracts read on 29/11/2026 (see the comments in bibliografia.bib); the last row is the thesis itself.
POSIZIONAMENTO = [
    (r'LLM da solo, con ragionamento esplicito~\cite{wei2022chain,xie2024travelplanner}', 'il modello, in una chiamata',
     'nessuno', 'nulla'),
    (r'Autocorrezione~\cite{madaan2023selfrefine,shinn2023reflexion}', 'il modello',
     'il modello stesso, o un segnale del compito', 'il modello riscrive la risposta'),
    (r'Agenti con decomposizione~\cite{zhang2025pmc,choi2026atlas,bui2026himap}', 'più istanze del modello con ruoli diversi',
     'agenti critici o monitor dei vincoli globali', 'critica iterativa o nuova pianificazione dei sotto-compiti'),
    (r'LLM-Modulo~\cite{kambhampati2024position,gundawar2024robust}', 'il modello',
     'critici esterni dei vincoli', 'il modello propone un nuovo piano con le critiche'),
    (r'Traduzione per un risolutore~\cite{liu2023llmp,hao2024formal}', 'un pianificatore o un risolutore formale',
     'il risolutore', 'nessuna riparazione: il piano è corretto se lo è la traduzione'),
    (r'Ricerca evolutiva~\cite{lee2025evolving}', 'il modello, su una popolazione di piani',
     'una funzione di valutazione programmata', 'nuove generazioni di piani'),
    (r'Grafi con riparazione locale~\cite{zhang2026atg,xia2026grasp}', 'il modello, nodo per nodo su un DAG',
     "segnali dell'ambiente e verifiche per nodo", 'si rigenera solo la parte colpita'),
    (r'VGSR (questa tesi)', 'il modello sceglie nodo per nodo, il codice calcola il resto',
     'verificatore deterministico, indipendente dal valutatore ufficiale',
     'riparazione selettiva o globale, confrontate sugli stessi piani e con lo stesso verificatore'),
]

# Settings of the experiments (sections 4.5, 4.7, 5.1): models and call budgets, per benchmark.
# Sources: exact model names from the lab's model list (28/11); the lab's service notes (limits declared by the server
# on 6/11, not verified);
# docs/model_campaigns_v3_20261118.md (models, repair wallet); docs/reports/qwen308_pooled_20261120.md;
# Trip protocol protocol_live_np_trip_v1_3.frozen.json (models, pipeline and budgets blocks).
IMPOSTAZIONI = [
    ('Modelli', [
        ('Qwen', r'\multicolumn{2}{>{\raggedright\arraybackslash}p{9.5cm}@{}}{Qwen3.8-Flash-Next, quantizzato in formato GGUF '
                 r'(Q4\_K\_M). \emph{Mixture of experts} con 125 miliardi di parametri nel modello linguistico, circa 6 '
                 r'miliardi attivi per token, più 51 miliardi per gli \emph{embedding} n-gram. Usato su TravelPlanner e Trip.}'),
        ('GLM', r'\multicolumn{2}{>{\raggedright\arraybackslash}p{9.5cm}@{}}{GLM-5.3-Flash, quantizzato (IQ4\_XS). '
                r'\emph{Mixture of experts} con 320 miliardi di parametri, 18 miliardi attivi per token. Usato solo su TravelPlanner.}'),
        ('Temperatura', '0', '0'),
        ('Ragionamento', 'Qwen: richiesto spento; GLM: predefinito del servizio (profilo veloce)', 'richiesto spento'),
        ('Richieste contemporanee', '1', '1'),
        ('Limiti di token dichiarati (input / output)', 'Qwen 131.072 / 16.384; GLM 307.200 / 16.384',
         '131.072 / 16.384'),
    ]),
    ('Budget di chiamate', [
        ('Costruzione', 'una chiamata per nodo', 'backtracking: al più 40 chiamate per record'),
        ('Riparazione selettiva', 'al più 12 chiamate per piano', 'al più 12 chiamate per piano'),
        ('Riparazione globale', 'al più 6 chiamate per piano', 'al più 12 tentativi per piano'),
        ('Token di risposta in riparazione', '24.576 per piano', 'per chiamata: 1.024 per una decisione, 4.096 per una riscrittura; doppi nella replica'),
        ('Tetto di chiamate per run', 'fissato nel protocollo di ogni parte della campagna', '20.000'),
    ]),
]

# Threats to validity (section 5.6). Source: docs/tesi/mappa_tesi.md 3.3, docs/tesi_risultati_completi_20261127.md 10.
MINACCE = [
    ('Una sola esecuzione per record; a temperatura 0 Qwen risponde in modo diverso a 68 coppie di richieste '
     'identiche su 822', 'Tutti i confronti', 'Conteggi appaiati e $p$ esatti; nessuna stima della varianza fra ripetizioni'),
    ('Le 60 richieste della validation erano già state usate nella prima prova del progetto', 'Prove preregistrate su TravelPlanner',
     'Nessuna scelta di sviluppo dei grafi le ha usate; sviluppo sul training set'),
    ('Metodo corretto dopo aver visto parte del test', 'TravelPlanner, 308 richieste',
     'Le 308 sono descrittive; le prove preregistrate sono quelle sulla validation'),
    ('Solo viaggi di tre giorni; 692 richieste del test non eseguite', 'TravelPlanner',
     'Metriche sulle 1.000 riportate a parte, con le non eseguite contate come fallite'),
    ('Prova sulla riparazione confusa da una regola persa; validation consumata', 'RQ3a',
     'Riportata come preregistrata ma confusa; nessuna nuova prova sulla stessa validation'),
    ('Il verificatore legge male i piani scritti per intero: non accetta nessun piano valido dell\'LLM da solo e '
     'respinge alcuni piani validi della riparazione globale', 'Selettiva contro globale su TravelPlanner',
     'Si riporta anche il valutatore ufficiale: RG 1\\% per il verificatore, 10\\% ufficiale; i tentativi validi '
     'scartati non sono misurati'),
    ('Nella riparazione selettiva l\'alloggio è scelto dal codice, senza chiamate', 'Selettiva contro globale su TravelPlanner',
     'Dichiarato; il peso sul risultato non è misurato'),
    ('Riparazione globale con sei tentativi invece di dodici chiamate', 'Selettiva contro globale su TravelPlanner',
     'Stesso totale di token di risposta; su Trip dodici e dodici'),
    ('Su Trip la globale accetta un tentativo solo se calano i controlli falliti o indeterminati, la selettiva anche se cala lo scarto',
     'Selettiva contro globale su Trip', 'Il criterio favorisce la selettiva; vince comunque la globale'),
    ('Ragionamento diverso nei due modelli', 'Qwen contro GLM', 'Il confronto fra modelli include questa differenza'),
    ('150 record, descrizione del problema scritta a mano, pochi successi della selettiva', 'Trip',
     'Ipotesi fissate prima del lancio; le conclusioni sulla selettiva restano descrittive'),
    ('Analisi fatte dopo aver visto i risultati', 'RQ3b, RQ4, RQ5', 'Presentate come spiegazioni, non come conferme'),
    ('Test dei segni non corretti per molteplicità, fuori dai preregistrati', 'Ovunque',
     'I valori di $p$ hanno solo valore descrittivo'),
    ('Criterio dalla descrizione costruito su due benchmark, dopo i risultati', 'RQ3b',
     'Ipotesi da verificare su un terzo dominio'),
    ('Token di ragionamento di GLM non riportati dal servizio', 'Costi', 'Costi di GLM solo in chiamate e token restituiti'),
]

# The two benchmarks (sections 6.1 and 7.2). Sources: docs/tesi_stato_e_confronti_20261127.md 3.1;
# docs/travelplanner.md; Trip run reports (samples); mappa_tesi.md rows 24 and 31-38.
BENCHMARK = [
    ('Richiesta', 'testo libero con vincoli impliciti (budget, alloggio, cucina, trasporti)',
     'testo con città, durate, eventi in date fisse, voli diretti'),
    ('Piano', '3 giorni: trasporti, pasti, attrazioni e alloggio', 'una sequenza di 3--10 città con le date'),
    ('Decisione del modello', 'grande: un nodo può contenere tutti i pasti di un giorno', 'piccola: una città per tappa'),
    ('Vincoli che legano parti lontane', 'pochi, e diretti (budget totale, ristoranti diversi)',
     'molti, attraverso le date cumulative'),
    ('Lettura della richiesta', 'difficile: ritorno alla partenza implicito', 'facile: nessuna estrazione fallita su 150 record'),
    ('Valutazione ufficiale', 'vincoli \\emph{commonsense} e \\emph{hard}; valido se li passa tutti',
     'corrispondenza esatta con la soluzione ufficiale'),
    ('Dati usati per lo sviluppo', '14 richieste di addestramento', '40 record di sviluppo'),
    ('Dati usati per le prove', '60 richieste di validation; 308 richieste di tre giorni del test',
     '30 + 60 + 60 record nuovi, disgiunti'),
]

# Reliability of the verification (sections 4.6 and 7.3). Sources: mappa_tesi.md rows 14, 23, 24, 29;
# generalization/docs/analisi_struttura_20261123.md section 3 (516 plans, 16 differences, Gemini answers);
# generalization/parity/block1_parity.py (the generic verifier is gplan.verify, before the kernel);
# verifier and Trip hypotheses tables. (check, result)
VERIFICA = [
    ('TravelPlanner: verificatore contro valutatore ufficiale, richieste di sviluppo', '110 piani su 110 d\'accordo'),
    ('TravelPlanner: piani accettati dal verificatore e non validi, 308 richieste',
     'Qwen 0 su 2.762; GLM 12 su 2.703, tutti dalla stessa richiesta'),
    ('TravelPlanner: regole pubbliche riscritte nel linguaggio del nucleo generico, contro il verificatore, '
     'coppie di piano e controllo su 516 piani di Qwen',
     '14.077 su 14.964 d\'accordo (94,1\\%); disaccordi non esaminati'),
    ('TravelPlanner: stessi 516 piani, validi per la riscrittura e respinti dal verificatore', '16'),
    ('TravelPlanner: stessi 516 piani, nucleo di verifica contro la prima verifica generica del nucleo',
     '516 su 516 uguali'),
    ('Trip: soluzioni ufficiali accettate dal nucleo di verifica', '1.600 su 1.600'),
    ('Trip: risposte di Gemini contenute nel benchmark e accettate dal valutatore ufficiale',
     '556 su 556 accettate anche dal nucleo'),
    ('Trip: piani uguali alla soluzione ufficiale ma rifiutati dal verificatore, due run', '0'),
]

# The two implementations (section 4.8) are described in the text, not in a table (decided 28/11).
# Source for that paragraph: generalization/docs/struttura_generale.md section 5.
