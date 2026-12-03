# Pipeline di pianificazione indipendente dal benchmark

**Documento principale, aggiornato:** [docs/struttura_generale.md](docs/struttura_generale.md): la struttura per
qualsiasi benchmark con Qwen, le differenze con TravelPlanner e lo stato del protocollo `lobo_v1`.

Prototipo **isolato e offline** (19/11/2026). Non tocca `src/`, i protocolli,
i run congelati né le campagne Qwen e GLM in corso. Non fa chiamate ai modelli.
I numeri nei test e nelle demo vengono da un modello finto deterministico e **non
sono risultati sperimentali**. L'unico risultato su dati reali è lo studio di
parità della sezione 6, calcolato offline sul blocco 1 di Qwen.

## 1. Obiettivo

In breve: **un nucleo fisso, più un onboarding automatico che fa proporre al modello gli
artefatti di ogni benchmark come dati e li accetta solo dopo controlli deterministici**
(sezione 5).

Il sistema della tesi oggi fa questo, ma per un solo benchmark:

> query → estrazione verificata dei requisiti → scomposizione in un DAG →
> costruzione nodo per nodo → verificatore deterministico → risalita al produttore
> dell'errore → riparazione selettiva con costo → piano finale → evaluator ufficiale

Molti passi sono scritti a mano per TravelPlanner. Qui la **stessa catena intera**
diventa generica: un benchmark nuovo, di qualsiasi tipo di pianificazione, si collega
senza scrivere codice. Servono solo due file:

1. un **manifest** JSON, che dice dove sono i dati, come leggere il contesto e in
   che formato esportare;
2. una **specifica** del dominio, cioè requisiti, cataloghi, slot e vincoli. Si può
   scrivere a mano oppure farla **proporre al modello** e validare in modo
   deterministico.

## 2. La pipeline, stadio per stadio

| # | Stadio | Modulo generico | Cosa fornisce il benchmark | Nel sistema attuale |
|---|---|---|---|---|
| 1 | Caricamento del dataset | `benchmark.py` | manifest `data`: file JSONL/JSON/CSV e campi | loader TravelPlanner |
| 2 | Lettura del contesto → cataloghi | `ingest.py` | regole `catalogs` (regex sul nome della tabella → catalogo); `ground` per azioni STRIPS | parser delle reference |
| 3 | Specifica | `spec.py` e `induce.py` | specifica scritta, oppure indotta e accettata dai controlli | interpretazione e contratti scritti a mano |
| 4 | Requisiti | `planner.extract` | campi `requirements`: dalla query con evidenza, oppure dal contesto | estrazione LLM e doppio controllo |
| 5 | Scomposizione | `decompose.py` | niente: il DAG si ricava dai vincoli | D-fixed / D-chain / D-auto |
| 6 | Costruzione | `planner.construct`, `planner.direct` | niente | nodi Qwen e B0 |
| 7 | Verifica operativa | `dsl.py` e `verify.py` | niente: interpreta i vincoli della specifica | verificatore scritto a mano |
| 8 | Riparazione | `repair.py` | niente; `prefer` opzionale per il fallback | R1–R5, globale |
| 9 | Export | `export.py` | template `export` (testo o JSON) | formato Day di TravelPlanner |
| 10 | Campagna e metriche | `pipeline.py` e `run.py` | condizioni e arm da riga di comando | `final_test_campaign.py` |
| 11 | Evaluator ufficiale | `pipeline.official_inputs` | manifest `official` | evaluator pinned, offline |

In ogni stadio restano valide le invarianti del progetto:
- **Separazione dei ruoli:** validatore strutturale, verificatore operativo ed
  evaluator ufficiale sono distinti, e l'ufficiale non guida mai la riparazione.
- **UNKNOWN esplicito:** l'assenza di informazione non diventa mai un PASS silenzioso.
- **Accettazione stretta:** uno stato riparato si tiene solo se strettamente migliore.
- **Misura dei costi:** si registrano chiamate e unità di input e output per ogni fase.

## 3. Due famiglie di pianificazione, stesso nucleo

- **Scelte con vincoli.** Ogni cella del piano sceglie una riga di un catalogo
  (hotel, ristorante, orario, auto). I vincoli controllano grounding, budget,
  distinzione, sequenze e capienze. Esempi di benchmark: TravelPlanner, NATURAL PLAN,
  scheduling, acquisti.
- **Azioni e stati (STRIPS/PDDL).** Ogni passo sceglie un'azione da un catalogo
  ricavato dagli schemi del manifest. Uno slot derivato calcola lo stato, e i vincoli
  controllano precondizioni e goal con gli operatori insiemistici `union`, `minus`
  e `subset`. Esempi: Blocksworld/PlanBench e domini PDDL simili.

  Il DAG azione → stato → azione successiva non è scritto da nessuna parte: si
  ricava dai vincoli. Una precondizione violata al passo *t* porta la riparazione
  all'azione *t*.

## 4. Quattro benchmark di prova, quattro formati di input diversi

```bash
cd generalization && python3 domains/build_toy_benchmarks.py
```

```bash
cd generalization && python3 -m gplan.run domains/benchmarks/blocksworld/benchmark.json --conditions direct,guards,chain --arms global,cost_aware
```

| Benchmark | Contesto in ingresso | Manifest | Specifica | Export |
|---|---|---|---|---|
| travel | sezioni Description/Content con tabelle Markdown | 51 righe | 140 righe | formato Day di TravelPlanner |
| meetings | oggetto di stringhe CSV | 45 righe | 77 righe | testo per riunione |
| car | oggetto di liste JSON | 15 righe | 70 righe | JSON |
| blocksworld | nessuna tabella: oggetti, init e goal nel record, azioni ricavate da 4 schemi STRIPS | 104 righe (quasi tutte schemi) | 56 righe | piano PDDL `(pick-up a)` |
| natural_plan_trip | file `{id: record}` come NATURAL PLAN; contesto solo nel testo del prompt, letto da un parser di formato (`formats/natural_plan.py`, 83 righe) | 18 righe | 75 righe | `**Day 1-7:** Visiting Madrid for 7 days.` |

Il nucleo condiviso è di circa 2.000 righe, e nessuna conosce viaggi, riunioni, auto o blocchi.

**Condizioni** (`--conditions`):
- `direct`: B0, una sola chiamata;
- `none`, `guards`, `chain`, `auto`: le strategie DAG.

**Arm di riparazione** (`--arms`), tutti eseguiti dallo stesso stato iniziale come nel sistema attuale:
- `global`;
- `coverage`;
- `cost_aware`, che corrisponde a R5;
- `ratio`;
- `cost_aware+fallback`.

## 5. Il metodo generale: tre livelli, nessun codice per benchmark

Questa è la risposta alla richiesta del professore: una struttura che non va
riscritta per ogni dataset.

| Livello | Che cos'è | Chi lo produce | Cambia con il benchmark? |
|---|---|---|---|
| **1. Nucleo** (`gplan/`) | linguaggio dei vincoli a tre valori, scomposizione dai vincoli, costruzione, verificatore, blame, riparazione con costo, export, campagna | scritto una volta | **no** |
| **2. Artefatti del benchmark, come dati** | ruoli dei campi, specifica (requisiti, cataloghi, slot, vincoli), regole di estrazione del contesto, regole di lettura dell'output, template di export | **proposti dal modello** | sì, ma sono dati JSON e regex, non codice |
| **3. Onboarding** (`gplan/onboard.py`) | il modello propone gli artefatti del livello 2; controlli deterministici li accettano o li rifiutano; il report di rifiuto torna al modello | scritto una volta | **no** |

**I controlli di accettazione dell'onboarding**, tutti generici:
1. i campi indicati esistono in tutti i record;
2. la specifica rispetta i tipi;
3. le regole di estrazione riempiono tutti i cataloghi, nessun numero del contesto
   resta non letto, e ogni valore estratto compare nel testo;
4. la lettura del gold dà un valore per ogni cella decisa, e ogni valore è una chiave di catalogo;
5. i gold superano tutti i controlli, inclusa la coerenza dei valori dichiarati
   (es. giorni), e i valori inventati inseriti apposta vengono rilevati;
6. se esistono risposte già valutate dal benchmark, l'accordo fra verificatore e voto
   deve raggiungere la soglia;
7. l'export del gold, riletto con le regole di lettura, restituisce le stesse celle;
   se c'è l'evaluator ufficiale, lo valuta corretto.

Un fallimento di 5 o 6 rimanda alla specifica.

**Gli artefatti scritti a mano** (in `domains/` e `formats/`) **non sono il metodo**.
Sono il riferimento con cui misurare l'onboarding: un artefatto proposto dal modello
è buono quanto il riferimento se supera gli stessi controlli e dà gli stessi verdetti
sullo held-out.

**Prova su dati reali, solo offline, con un proponente scritto a mano:**
- NATURAL PLAN Trip, 1.600 esempi: il formato espresso come sole regole riproduce
  il parser Python in 1.600 casi su 1.600;
- onboarding accettato su 100 esempi di sviluppo;
- sui 1.500 esempi held-out:
  - prompt letti senza problemi: 1.500 / 1.500;
  - gold tutti PASS: 1.500 / 1.500;
  - accordo con l'exact match ufficiale sulle risposte di Gemini: 99,3%.

I report sono in `results/natural_plan_trip_reference_check_20261119/` e
`results/natural_plan_trip_onboarding_check_20261119/`.

**Cosa resta da dimostrare per la tesi:**
- che un **modello vero** proponga artefatti che superano i controlli, e con quanti
  round e quante chiamate;
- che lo stesso funzioni su un secondo e un terzo benchmark (Calendar, Meeting, TravelPlanner).

### Come si aggiunge un benchmark nuovo

Con l'onboarding automatico, la strada principale:
1. Caricare i record.
2. Scegliere una frase di descrizione del task, ed eventualmente la funzione
   dell'evaluator ufficiale e risposte già valutate.
3. Eseguire `Onboarding(model, dev_records, description, evaluator=..., graded=...).run()`.
4. Se è accettato, il manifest risultante si usa direttamente con `Benchmark(manifest)`
   e `run_campaign` sullo held-out.

A mano, come riferimento o se non c'è un modello: scrivere gli stessi artefatti nel
manifest (`spec`, `extract`, `read_gold`, `export`, `data`) e controllarli con le
stesse funzioni di controllo.

Per un run live serve un adattatore `ChatBackend(send)`, dove `send` avvolge il
trasporto rivisto di `src/`, con protocollo, ledger e autorizzazione propri.
**Non è incluso:** nessun programma di questa cartella riceve chiavi.

## 6. Prova su dati reali: parità con il verificatore congelato

Il verificatore generico, con la specifica `domains/travelplanner_public.py` e lo
strato di formato `parity/tp_io.py`, è stato confrontato offline con quello congelato
sui 516 stati di costruzione del blocco 1 di Qwen.

- **Coppie di finding:** 14.964 confrontate, con accordo del 94,1%.
- **Differenze:** quasi tutte sono una convenzione sui valori vuoti (762) oppure il
  difetto noto della lista di attrazioni (115).
- **Verdetto per piano:** 516 su 516, una volta tolti i FAIL dovuti alle liste.
- **Report:** `results/rq0/qwen_v3_block1_generic_verifier_parity_20261119/spec-45bded6a03a3/report.md`.

## 7. Limiti attuali, da dichiarare

- **Nessun LLM vero.** Il modello finto sceglie il primo candidato, quindi i
  recuperi e i fallimenti delle demo descrivono la meccanica, non le prestazioni.
  Un esempio: su `b2` (blocco b sopra a) non recupera, perché sceglie sempre "a" per primo.
- **Potatura locale.** I candidati sono filtrati con i vincoli già valutabili, senza
  lookahead, e gli slot dello stesso gruppo non si vedono fra loro.
- **Linguaggio.** Copre cataloghi, aritmetica, aggregazioni, sequenze, insiemi e
  quantificatori. Mancano le preferenze morbide pesate, le distanze geometriche e
  il testo libero da giudicare: ognuno sarebbe un operatore generico in più.
- **Orizzonte fisso.** Il numero di passi, giorni o riunioni viene da un requisito o
  dal contesto. Per i problemi PDDL a lunghezza ignota si usa un orizzonte massimo
  con no-op finali.
- **Strato di formato.** Il parser TravelPlanner di `parity/` riusa i parser congelati
  di `src/`; i benchmark di prova usano solo `ingest.py`.
- **Specifiche non indotte.** Sono scritte a mano. L'induzione da parte del modello
  è implementata e testata solo con un modello finto.
- **NATURAL PLAN.** La regola delle finestre degli eventi (contenimento) e la
  lettura dei giorni dichiarati sono state decise guardando il file di test, quindi
  vanno dichiarate come sviluppo su quei dati.
  - Sulle risposte di Gemini restano 10 differenze su 1.500 rispetto all'ufficiale:
    2 piani validi diversi dal gold, che l'exact match rifiuta, e 8 risposte
    incoerenti al loro interno, che l'ufficiale accetta perché legge solo i voli.
  - Lo script ufficiale non è stato eseguito (richiede `absl`): la sua logica è
    re-implementata in `formats/natural_plan.py:evaluator_view`.
- **L'onboarding è provato solo con un proponente scritto a mano.** Nessun modello
  ha ancora proposto artefatti.

## 8. Prossimi passi proposti, ognuno con la propria autorizzazione

1. **Onboarding con un modello vero** su NATURAL PLAN Trip. È la prova centrale del
   metodo generale.
   - Sviluppo: 100 esempi. Held-out: 1.500.
   - Misure: round e chiamate fino all'accettazione, controllo che ferma ogni proposta,
     accordo con il riferimento e con l'ufficiale sullo held-out.
   - Requisiti: chiamate live, quindi protocollo, ledger e autorizzazione nuovi.
2. **Lo stesso onboarding, senza toccare il nucleo**, su Calendar Scheduling e Meeting
   Planning (stesso repository), e su TravelPlanner, dove il riferimento è già
   verificato dallo studio di parità.
3. **Campagna di pianificazione** B0 / DAG / selettivo / globale sui benchmark
   onboardati, con lo stesso modello e budget.
4. **Rieseguire la parità** sui blocchi 2 e 3 di Qwen a campagna chiusa.

## 9. Struttura

```
generalization/
  gplan/      nucleo: dsl, spec, decompose, planner, verify, repair, induce,
              ingest, rules, export, benchmark, pipeline, onboard, run, model, fake
  domains/    specifiche (travel, meetings, car, blocksworld, natural_plan_trip, travelplanner_public)
              build_toy_benchmarks.py  -> domains/benchmarks/<nome>/{benchmark.json, data.jsonl}
  formats/    parser Python di riferimento per NATURAL PLAN (sostituito dalle regole)
  parity/     controlli offline su dati reali (TravelPlanner blocco 1, NATURAL PLAN)
  tests/      507 test offline
```

```bash
cd generalization && python3 -m unittest tests/test_generalization.py tests/test_parity_io.py tests/test_end_to_end.py tests/test_natural_plan.py tests/test_onboarding.py
cd generalization && python3 -m unittest discover -s tests   # tutti i test
```
