# M0.1 — TravelPlanner sole-planning

Analisi del 1 novembre 2026. Questa integrazione carica dati, senza generare o
valutare piani. Non implementa B0, DAG, Structural Validator, Operational Verifier
o riparazione. Le verifiche del formato CSV non sono uno Structural Validator dei
piani. Nessuna chiamata alle API del laboratorio è necessaria.

## Fonti e revisioni

- Codice ufficiale: [OSU-NLP-Group/TravelPlanner](https://github.com/OSU-NLP-Group/TravelPlanner),
  commit `e52c87f4ac348a3410c46dc3553c519db5ec5e23`.
- Dati ufficiali: [osunlp/TravelPlanner](https://huggingface.co/datasets/osunlp/TravelPlanner/tree/8736504ecfc31b7f8b7e40122873c337e83fff7c),
  revisione `8736504ecfc31b7f8b7e40122873c337e83fff7c`.
- [Dataset card alla revisione analizzata](https://huggingface.co/datasets/osunlp/TravelPlanner/blob/8736504ecfc31b7f8b7e40122873c337e83fff7c/README.md).
- [Paper, ICML 2024](https://proceedings.mlr.press/v235/xie24j.html): Jian Xie,
  Kai Zhang, Jiangjie Chen, Tinghui Zhu, Renze Lou, Yuandong Tian, Yanghua Xiao e
  Yu Su, *TravelPlanner: A Benchmark for Real-World Planning with Language Agents*.

Il codice upstream è MIT; il dataset è dichiarato CC BY 4.0 nella dataset card.
Il nostro adapter non incorpora codice upstream. I dati scaricati restano in
`data/`, già ignorata da Git. Conservare attribuzione e provenienza quando si
ridistribuiscono dati o derivati; qui non versioniamo istanze del benchmark.

## Struttura upstream rilevante

| Percorso | Ruolo |
|---|---|
| `agents/` | Agenti della modalità two-stage, prompt e dimostrazioni |
| `tools/planner/sole_planning.py` | Runner sole-planning, strategie direct/cot/react/reflexion |
| `tools/planner/apis.py` | Planner e costruzione del prompt con testo dei riferimenti e query |
| `tools/` | Accesso a voli, ristoranti, alloggi, attrazioni, distanze e altri strumenti |
| `database/README.md` | Schema e significato dei campi del database |
| `database/*_ref_info.jsonl` | Riferimenti strutturati, separati dal CSV originale |
| `postprocess/` | Conversione dei piani generati, estrazione e submission JSONL |
| `evaluation/` | Evaluator commonsense/hard e aggregazione delle metriche |
| `finetuning_data/` | Dati aggiuntivi per fine-tuning; fuori dallo scope M0.1 |

Il database completo dell'ambiente è un download separato indicato dal README:
non basta clonare il codice per eseguire evaluator e strumenti. Per caricare un
input sole-planning basta invece il CSV con `reference_information`. Non abbiamo
installato le dipendenze upstream né scaricato il database completo.

## Dataset e istanze

La dataset card dichiara 1.225 istanze: 45 train con piani annotati, 180 validation
e 1.000 test. La griglia comprende durate 3/5/7 giorni e livelli easy/medium/hard.
La configurazione Hugging Face e lo split hanno lo stesso nome:
`load_dataset('osunlp/TravelPlanner', 'train', revision=REVISION)['train']`.
M0.1 legge direttamente lo stesso CSV con la libreria standard, senza aggiungere
la dipendenza `datasets`.

Header effettivi verificati alla revisione fissata:

| Split | Colonne pubblicate |
|---|---|
| train | `org`, `dest`, `days`, `visiting_city_number`, `date`, `people_number`, `local_constraint`, `budget`, `query`, `level`, `annotated_plan`, `reference_information` |
| validation | Come train, senza `annotated_plan` |
| test | `org`, `dest`, `days`, `date`, `query`, `level`, `reference_information` |

La card descrive il test come limitato a level/days/query, ma il CSV corrente ha
anche le altre colonne riportate sopra. La loro disponibilità non ne autorizza
l'uso come informazione aggiuntiva nel planner. `dest` può rappresentare anche
uno stato, non necessariamente una singola città.

`query` è il testo naturale dell'utente. Nel CSV, `reference_information` è una
stringa che rappresenta una lista di elementi `Description`/`Content`; i Content
contengono tabelle testuali e risposte degli strumenti. Non è necessariamente
JSON valido: può contenere literal Python e apici singoli. Il loader conserva
l'intera stringa originale, senza `eval`, parsing dei riferimenti, normalizzazione,
filtri o inferenza di fatti mancanti. Anche `date`, `local_constraint` e
`annotated_plan` possono apparire come literal Python: non vengono interpretati.

I file ufficiali `*_ref_info.jsonl`, presenti anche su Hugging Face, offrono una
rappresentazione strutturata alternativa del contesto. Il primo record train è
una mappa descrizione → lista di record o testo. Non sono piani annotati. M0.1 non
li usa e non presume equivalenza perfetta con le tabelle del CSV: prima di una
futura integrazione occorrerà verificare allineamento e fedeltà dei valori.

## Sole-planning e confine informativo

Nel two-stage l'agente raccoglie dati con strumenti e poi pianifica. Nel
sole-planning riceve già il contesto di riferimento. Il
[runner ufficiale](https://github.com/OSU-NLP-Group/TravelPlanner/blob/e52c87f4ac348a3410c46dc3553c519db5ec5e23/tools/planner/sole_planning.py)
invoca `planner.run(reference_information, query)`: non passa budget strutturati,
vincoli locali, città etichettate o piani annotati della specifica istanza.

`TravelPlannerInstance` mantiene soltanto:

- input: `query` e `reference_information`, invariati dopo la decodifica CSV;
- metadati sperimentali: split esplicito, posizione originale zero-based,
  SHA-256 del file sorgente, giorni e livello pubblicati.

`planner_input()` restituisce esclusivamente le due stringhe di input. Gli altri
campi del CSV sono scartati, anche nel train. Non serializzare l'intera dataclass
nel prompt: i metadati servono a identificazione, analisi e riproducibilità.
Il loader non autentica lo split dal nome del file: chi lo invoca deve fornire
quello corretto e conservare revisione/checksum. La posizione upstream per
`generated_plan_N.json` e submission `idx` è `row_index + 1`.

Questo confine riduce la superficie di leakage dell'adapter; non dimostra
l'assenza di contaminazione del pretraining dei modelli o di futuri componenti.

## Regole anti-leakage e trasformazioni delle query

Il [README ufficiale, sezione Warnings](https://github.com/OSU-NLP-Group/TravelPlanner/blob/e52c87f4ac348a3410c46dc3553c519db5ec5e23/README.md#%EF%B8%8Fwarnings)
incoraggia feedback di valutazione sul train, ma vieta cheating su validation/test.
In particolare vieta trasformare query test in formati strutturati per
ottimizzazione/valutazione non autorizzata, ricostruire entry dalle regole di
generazione senza consultare il database, introdurre manualmente indizi
dell'evaluator nei prompt e interventi umani specifici del benchmark privi di
generalizzabilità.

Decisioni conservative per questo progetto:

1. Sviluppo e pilot iniziali sul train. Nessun feedback dell'Official Evaluator
   nel ciclo di pianificazione/riparazione su validation o test.
2. Validation: scoring offline dei piani finali, con metodo e protocollo fissati;
   non usare errori per correggere le stesse istanze o scegliere prompt/policy.
   Test: valutazione tramite leaderboard ufficiale, senza evaluator locale.
3. Non leggere le etichette strutturate come scorciatoia per Task Specification,
   decomposizione, selezione di candidati o verifica operativa. Non ricostruire
   campi nascosti dalle regole del generatore.
4. M0.1 impacchetta stringhe originali in un oggetto Python; non converte la query
   in vincoli JSON. L'ammissibilità di una futura interpretazione strutturata
   della query per ottimizzazione non è stabilita da questo adapter. Prima di
   usarla sul test occorre chiarire il protocollo con gli autori; non presumere
   che un estrattore generico o LLM la renda automaticamente conforme.
5. Tenere distinti Structural Validator del piano, futuro Operational Verifier
   indipendente e Official Evaluator. Il verifier non dovrà importare evaluator,
   dipendere dalle loro etichette o replicarne feedback nascosto nei prompt.
   La sua futura progettazione richiederà una revisione metodologica dedicata.

La conversione del **piano generato** in JSON prevista dal postprocessing
ufficiale è diversa dalla conversione della **query** in vincoli per ottimizzare.
Non correggere manualmente il contenuto dei piani dopo aver visto i risultati.
Per comparazioni future fissare backbone, split/ordine, reasoning mode, prompt,
budget, contesto, parser e verificatore, registrando i rispettivi costi.

## Output e valutazione ufficiale

La procedura descritta upstream è: generazione → `postprocess/parsing.py`
(conversione del piano con GPT-4) → `element_extraction.py` → `combination.py`
→ valutazione. Qui non viene eseguito nessuno di questi passaggi. Il parsing
ufficiale comporta chiamate LLM e costi da conteggiare in futuri esperimenti.

Il [formato di esempio ufficiale](https://github.com/OSU-NLP-Group/TravelPlanner/blob/e52c87f4ac348a3410c46dc3553c519db5ec5e23/postprocess/example_evaluation.jsonl)
è JSONL: ogni riga contiene `idx` (one-based), `query`, `plan`. Un piano è una
lista di giorni con chiavi `days`, `current_city`, `transportation`, `breakfast`,
`attraction`, `lunch`, `dinner`, `accommodation`. M1.2 aggiunge un
parser Direct deterministico e candidato JSONL,
senza eseguire il postprocessing LLM o l’evaluator. Il candidato non costituisce
una submission completa né una certificazione di compatibilità ufficiale.

[evaluation/eval.py](https://github.com/OSU-NLP-Group/TravelPlanner/blob/e52c87f4ac348a3410c46dc3553c519db5ec5e23/evaluation/eval.py)
calcola Delivery Rate, Commonsense Micro/Macro Pass Rate, Hard Micro/Macro Pass
Rate e Final Pass Rate. Delivery conta i piani non vuoti, senza dimostrarne
validità; micro aggrega vincoli, macro richiede il superamento dei vincoli della
categoria, final richiede entrambe le categorie. I controlli hard sono eseguiti
solo dopo il superamento di Complete Information e Within Sandbox. Le categorie
comprendono coerenza e completezza, uso dei dati del sandbox, budget e preferenze.
Il sandbox usa dati propri, anche modificati rispetto alle fonti originali:
non sostituirli con prezzi o disponibilità correnti presi dal web.

Comando upstream documentato per lo scoring finale offline della validation,
da un checkout separato con database e dipendenze configurati:

```bash
cd /path/to/TravelPlanner/evaluation
python eval.py --set_type validation --evaluation_file_path /path/to/submission.jsonl
```

Limiti concreti rilevati nel codice, non corretti in M0.1:

- `eval_score` carica train/validation; il ramo di metriche test non significa
  che il test sia valutabile localmente. Seguire la leaderboard.
- I piani sono abbinati per posizione, non cercando `idx`; preservare l'ordine.
  I denominatori sono fissati per split interi. Non presentare lo scoring di un
  sottoinsieme come metrica ufficiale dell'intero split.
- L'evaluator scarica i dati senza fissare `revision` e con `force_redownload`:
  per una futura valutazione riproducibile occorrerà verificare e registrare
  anche la revisione effettivamente usata, oltre al commit del codice.
- `postprocess/format_check.py` importa ed esegue evaluator con una query
  placeholder: non è un controllo puramente strutturale e non va integrato nel
  nostro ciclo come Structural Validator.
- Alcuni script upstream usano `eval` e richiedono adattamenti del loro ambiente
  di esecuzione. Non li importiamo o eseguiamo nel progetto.

La disponibilità del codice non costituisce autorizzazione a usarne i segnali
come oracolo sul test. Non sono state misurate prestazioni di planning.

## Riproduzione locale

Dalla radice del progetto, dopo l'installazione già descritta nel README:

```bash
.venv/bin/python scripts/download_travelplanner_train.py
.venv/bin/python -m unittest discover -s tests -v
```

Il downloader contatta soltanto Hugging Face via HTTPS, usa la revisione fissata,
verifica il checksum prima della scrittura e riusa offline un file identico.
Rifiuta di sovrascrivere file diversi. Il train verificato contiene 45 righe,
1.306.372 byte, SHA-256
`2c02c4a31bf08599ea84013565a05d9a1a0a1b0c7613ded0ca932fb964780da1`.

```python
from autonomous_llm_planning.travelplanner import load_instance

instance = load_instance(
    "data/travelplanner/train.csv",
    split="train",
    row_index=0,
    expected_sha256="2c02c4a31bf08599ea84013565a05d9a1a0a1b0c7613ded0ca932fb964780da1",
)
print(instance.split, instance.row_index, instance.days, instance.level)
print(instance.planner_input()["query"])
```

La prima istanza reale è St. Petersburg → Rockford, 3 giorni, livello easy;
contiene 12.425 caratteri di riferimenti. Il test di integrazione confronta
query/riferimenti originali e checksum dei riferimenti alla prima e all'ultima
istanza. Tutti i test sono offline: se il train non è presente, soltanto il test
reale viene esplicitamente saltato. Le fixture versionate sono sintetiche;
errori CSV, selezione, integrità e confine informativo sono verificati anche
senza dataset. I test del downloader simulano la rete.

Esito locale M0.1: 22/22 test superati, nessuno saltato, incluso il controllo
sul train reale; `git diff --check` superato. Nessun evaluator o modello eseguito.

Il caricamento è verificato sul train reale. Di validation/test sono stati letti
soltanto gli header; il supporto del loader a questi split è testato su fixture
sintetiche, non costituisce un esperimento sui loro contenuti. Rimangono aperti
B0, budget di contesto senza alterazioni arbitrarie dei riferimenti, protocollo
del parser dei piani, integrazione finale dell'evaluator e ammissibilità del
futuro Task Interpreter sul test.
