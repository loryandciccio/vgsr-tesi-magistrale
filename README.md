# VGSR: materiale della tesi magistrale

**VGSR: un sistema di pianificazione basato su LLM con grafi di dipendenza, verifica deterministica e riparazione selettiva**

Tesi di Laurea Magistrale in Ingegneria Informatica, Università degli Studi Roma Tre.
Laureando: Lorenzo Cozzolino. Relatore: Prof. Fabio Gasparetti. Anno accademico 2025/2026.

La tesi propone VGSR (*Verifier-Guided Search and Repair*), un approccio alla pianificazione con modelli linguistici che divide il lavoro fra il modello e il codice. Il modello legge la richiesta e prende le decisioni del piano una alla volta; il codice calcola i valori che seguono dalle scelte, controlla il piano con un verificatore deterministico e, quando il piano non è valido, indica quali decisioni rigenerare. L'approccio è valutato su TravelPlanner e sul compito Trip di NATURAL PLAN, con i modelli Qwen3.8-Flash-Next e GLM-5.3-Flash.

Questa cartella contiene il testo della tesi, i dati riassuntivi e gli script da cui vengono tutte le tabelle e i grafici, e il codice delle due realizzazioni descritte nel Capitolo 3: il sistema scritto per TravelPlanner e il nucleo generico usato per Trip.

## Contenuto

| Percorso | Contenuto |
|---|---|
| `tesi.pdf` | La tesi compilata |
| `tesi/` | Sorgente LaTeX con il modello di Roma Tre: `main.tex`, capitoli, tabelle, figure e bibliografia |
| `scripts/thesis_figures/` | Script che generano le tabelle in `tesi/tabelle/` e i grafici in `tesi/figure/grafici/`, e lo script di compilazione |
| `docs/reports/` | Dati riassuntivi delle campagne (file `.metrics.json`) e rapporti delle singole parti della campagna sul test di TravelPlanner |
| `docs/tesi/dati/` | Dati dei casi di studio e del confronto fra RB e RBC |
| `docs/*.md` | Protocolli e rapporti delle prove preregistrate sulla validation di TravelPlanner, e una descrizione del benchmark |
| `src/autonomous_llm_planning/` | Sistema per TravelPlanner |
| `protocols/` | Protocolli congelati delle campagne su TravelPlanner |
| `scripts/*.py` | Esecuzione delle campagne, valutazione ufficiale e analisi da cui derivano i dati riassuntivi |
| `trip/generalization/` | Nucleo generico usato per Trip |
| `trip/generalization/tests/` | Test automatici del nucleo generico, eseguibili senza rete e senza i dati delle run |
| `trip/docs/` | Ipotesi e rapporti delle tre run di Trip |
| `trip/results/` | Per ciascuna run di Trip, l'esito di ogni episodio (`campaigns.json`) e il riepilogo (`report.json`) |

## Nomi nella tesi e nel codice

La tesi usa sigle brevi; il codice e i file di dati usano nomi interni. La corrispondenza è questa.

| Nella tesi | Nel codice e nei dati |
|---|---|
| LLM da solo | `B0`, `B0-initial` (TravelPlanner); condizione `direct` (Trip) |
| Grafo a giorni indipendenti (GI) | `D-fixed` |
| Grafo a catena (GC), su TravelPlanner | `D-chain` |
| Grafo scelto dal modello (GM) | `D-auto` |
| Configurazioni senza contesto | suffisso `-nc` (per esempio `D-chain-nc`) |
| Piano costruito, prima della riparazione | suffisso `-initial` (TravelPlanner); `S0` (Trip) |
| Riparazione sui sintomi (RS) | `R1` |
| Riparazione sul vicinato (RV) | `R2` |
| Riparazione per beneficio (RB) | `R4` (TravelPlanner); `R4-P0` (Trip) |
| Riparazione per beneficio e costo (RBC) | `R5` (TravelPlanner); `R5-P1` (Trip) |
| Riparazione globale (RG) | `global` |
| Grafo dai soli archi di guardia (GV), su Trip | `guards` |
| Grafo a catena (GC), su Trip | `chain` |
| Costruzione con backtracking | `main` |
| Costruzione greedy | `A_greedy` |
| Ricerca deterministica | `S_search` |
| Run pilota, run principale e replica di Trip | versioni `v1_1`, `v1_3` e `v1_4` |
| Campagna sulle 308 richieste di tre giorni del test | `qwen308`, `glm308`; cartella di lavoro `rq0/final_test` |
| Prove preregistrate sulla validation | `cohort_v4_3_validation` (grafi), `cohort_v4_3_ablation` (archi e contesto), `phase_b_validation_test` (ordine della riparazione) |

Il codice conserva anche le versioni intermedie dello sviluppo, riassunto nell'Appendice B. Le parti usate negli esperimenti finali sono queste.

**TravelPlanner** (`src/autonomous_llm_planning/`):
- campagna sul test: `adapters/travelplanner/final_test_campaign.py`, avviata da `scripts/final_test_campaign.py`;
- profilo della campagna (grafi, verifica, riparazione): `adapters/travelplanner/cohort_profile_v43_checked.py`;
- lettura della richiesta: `adapters/travelplanner/interpretation_llm.py` e `interpretation_llm_v31.py`;
- grafi delle decisioni e candidati: `adapters/travelplanner/decomposer_v40.py`, `decomposer_v41.py`, `cohort_profile_v43_validation.py`;
- riparazione selettiva: `core/repair_v33.py`, `core/repair_v34.py` e i moduli `adapters/travelplanner/repair_profile_v43*.py`, fra cui la scelta dell'alloggio (`repair_profile_v43_lodging.py`);
- LLM da solo e riparazione globale: `adapters/travelplanner/final_comparators.py`.

**Trip** (`trip/generalization/`):
- specifica del dominio: `domains/natural_plan_trip.py`;
- grafo, candidati e costruzione: `gplan/planner.py`, `gplan/decompose.py`;
- verifica: `gplan/verify.py` e `gplan/kernel/`;
- riparazione selettiva: `gplan/historical_v2.py`, `gplan/repair_policy_v2.py`, `gplan/repair_moves.py` (le due mosse aggiunte nella replica);
- riparazione globale: `gplan/repair.py`;
- pipeline delle run: `gplan/pipeline.py` ed esecuzione `live/run_live.py`;
- protocolli delle tre run: `protocols/kernel_v1/protocol_live_np_trip_v1_{1,3,4}.frozen.json`;
- confronto con il verificatore di TravelPlanner: `parity/`.

## Compilare la tesi

- **Overleaf:** comprimere la cartella `tesi/`, importarla con «New Project → Upload Project» e compilare con pdfLaTeX.
- **In locale:** con TeX Live (pdfLaTeX e BibTeX), dalla radice di questa cartella:

  ```
  sh scripts/thesis_figures/compila_tesi.sh
  ```

  Il PDF esce in `build/tesi/main.pdf`.

## Rigenerare tabelle e grafici

Servono Python 3.11 o successivo e matplotlib. Dalla radice di questa cartella:

```
python3 scripts/thesis_figures/tabelle_report.py
python3 scripts/thesis_figures/tabelle_tesi.py
python3 scripts/thesis_figures/figure_tesi.py
```

I tre script leggono solo i dati riassuntivi in `docs/reports/` e riscrivono le tabelle e i grafici della tesi; il risultato è identico ai file presenti in `tesi/`. In testa a ogni tabella generata un commento indica lo script e il dato di partenza. Altri tre script, `analisi_aggiuntive.py`, `repair_r4_r5.py` e `casi_studio.py`, leggono anche i dati completi delle run, che qui non sono inclusi: i loro risultati sono salvati in `docs/reports/analisi_aggiuntive_20261129.metrics.json` e in `docs/tesi/dati/`, e le tabelle e i grafici che producono sono già in `tesi/`.

## Eseguire i test del nucleo di Trip

Serve Python 3.11 o successivo, senza pacchetti esterni; i test sono stati provati con Python 3.13 e 3.14. Dalla radice di questa cartella:

```
cd trip/generalization && python3 -m unittest discover -s tests
```

I 507 test usano un modello finto o nessun modello: non chiamano il servizio dei modelli e non leggono i dati delle run. Controllano la verifica, la costruzione dei grafi e dei piani, la riparazione selettiva e globale e il rispetto dei budget di chiamate.

## Dai dati delle run ai dati riassuntivi

I file `.metrics.json` sono calcolati dai dati completi delle run con gli script di analisi in `scripts/`, per esempio `analyze_structure_full.py`, `analyze_thesis_tables.py`, `analyze_thesis_extra.py`, `analyze_repair_locality.py`, `analyze_failure_categories.py`, `compare_qwen308_local_official.py` e `compare_glm308_local_official.py`. I dati completi comprendono i piani prodotti, le risposte del modello e i registri delle chiamate: circa 17 GB per TravelPlanner e 185 MB per Trip. Per le dimensioni non sono inclusi; per Trip sono inclusi gli esiti di ogni episodio in `trip/results/`.

## Rieseguire gli esperimenti

Ogni esecuzione è descritta da un protocollo congelato (`protocols/` per TravelPlanner, `trip/generalization/protocols/kernel_v1/` per Trip) che fissa dati, configurazioni, budget e ipotesi, e da un rapporto scritto al termine. Per ripeterla servono, oltre al codice di questa cartella:

- i dataset dei benchmark, TravelPlanner (impostazione *sole-planning*, validation e test) e NATURAL PLAN (compito Trip), dalle distribuzioni ufficiali degli autori citate nella tesi; gli script `scripts/download_travelplanner_*.py` scaricano TravelPlanner;
- il valutatore ufficiale di TravelPlanner e le annotazioni del test;
- l'accesso ai modelli Qwen3.8-Flash-Next e GLM-5.3-Flash attraverso un servizio con interfaccia di chat compatibile con quella di OpenAI (`/v1/chat/completions`). Le chiavi di accesso si leggono al momento dell'esecuzione dall'ambiente o dal portachiavi del sistema e non sono mai scritte in un file.

Gli esperimenti hanno usato il servizio del laboratorio di intelligenza artificiale dell'Università Roma Tre, come indicato nel Capitolo 4 della tesi. In questa cartella il suo indirizzo è sostituito dal segnaposto `https://<servizio-modelli>/v1`: per rieseguire va sostituito in tutta la cartella con l'indirizzo del proprio servizio (per il codice di TravelPlanner è in `src/autonomous_llm_planning/config.py`, per Trip in `trip/generalization/live/https.py`). Nel codice e nei protocolli i modelli compaiono con le etichette del servizio: `lab-qwen38` è Qwen3.8-Flash-Next, `lab-glm53-fast` è GLM-5.3-Flash.

Le impostazioni dei modelli e i budget sono riassunti nella Tabella 4.2 della tesi, la procedura nell'Appendice A. I modelli sono stati usati in forma quantizzata attraverso un servizio non deterministico anche a temperatura zero, quindi una nuova esecuzione può dare risultati diversi.

## Note

- Questa cartella è una selezione del progetto: non contiene i dati completi delle run, i dataset dei benchmark, le credenziali e i documenti di lavoro interni. Alcuni rapporti nominano file che non fanno parte di questa selezione.
- Dei test automatici sono inclusi solo quelli del nucleo generico. Non sono inclusi i test del sistema per TravelPlanner, che in gran parte leggono i dataset dei benchmark, né i test del nucleo legati ai protocolli e all'esecuzione delle run, che leggono file non inclusi; restano nell'archivio del progetto. Due test citano un documento interno sugli invarianti del nucleo, che non fa parte di questa selezione.
- Rispetto alla versione originale sono stati tolti alcuni commenti e note interne, e l'indirizzo del servizio dei modelli è sostituito da un segnaposto. Per questo le impronte del codice e dei protocolli registrate nei protocolli e nei rapporti delle run si riferiscono alla versione originale, conservata nell'archivio del progetto.
- I rapporti delle run riportano gli identificativi dei commit dell'archivio originale, che non fanno parte di questa cartella.
