# Una struttura di pianificazione per qualsiasi benchmark, con Qwen

Documento di riferimento, aggiornato al 21/11/2026. Spiega che cosa è la nuova
struttura in `generalization/`, come funziona, in che cosa differisce dalla
struttura TravelPlanner della tesi e a che punto è l'esperimento che la mette alla
prova. Il codice è in questa cartella.

**Stato in breve:**
- codice scritto e testato offline: 93 test;
- aggiunti l'**obiettivo** (max/min) e i **piani di lunghezza variabile** (sezione 4c);
  il congelamento v1.1 non corrisponde più al codice: va rifatto come v1.2 (sezione 8);
- benchmark nuovo (Meeting Planning) scaricato e diviso alla cieca; il test è sigillato;
- **pilota live su NATURAL PLAN Trip**, il benchmark di sviluppo, prima della v1.2 (sezione 8b).

---

## 1. Il problema

La pipeline della tesi (costruzione per passi, verifica, riparazione selettiva)
funziona su TravelPlanner. La conoscenza di TravelPlanner, però, sta in codice
Python scritto a mano:
- l'interprete della query;
- il catalogo dei nodi (trasferimenti, alloggio, pasti);
- il verificatore;
- i profili di riparazione;
- l'export.

Per usare un altro benchmark bisognerebbe riscrivere tutto questo. La richiesta è
una struttura che, **scelto un benchmark qualsiasi di pianificazione**, produca il
piano con lo stesso ciclo costruisci → verifica → ripara, **usando Qwen come modello**,
senza scrivere codice nuovo per quel benchmark.

## 2. L'idea: tre livelli

| Livello | Che cos'è | Cambia con il benchmark? | Chi lo scrive |
|---|---|---|---|
| **1. Nucleo** | linguaggio dei vincoli, grafo dei passi ricavato dai vincoli, costruzione, verificatore, risalita al passo responsabile, riparazione con costo, export | **no** | scritto una volta, poi congelato |
| **2. Scheda del benchmark** | campi del dataset, specifica dei vincoli, regole di lettura del contesto e del piano, template di output | sì, ma sono **dati** (JSON e regex) | **Qwen** |
| **3. Onboarding** | Qwen propone la scheda, 7 controlli deterministici la accettano o la rifiutano con il motivo | **no** | scritto una volta, poi congelato |

Il paragone è un motore standard che legge il libretto dell'auto: il motore lavora
sempre allo stesso modo, e il libretto di ogni auto lo scrive Qwen.

## 3. Come funziona, passo per passo

```
benchmark scelto ──► onboarding: Qwen propone, i controlli accettano      [sviluppo]
                         │ manifest congelato
                         ▼
test sigillato ──► estrazione ─► costruzione ─► verifica ─► riparazione ─► export   [Qwen]
                                                                              │
                                                     evaluator ufficiale ◄────┘   [solo alla fine]
```

### 3.1 Onboarding: Qwen impara il benchmark

Qwen riceve una descrizione generica del compito e alcuni esempi della parte di
sviluppo. Deve produrre cinque cose, ognuna con il suo controllo automatico:

| Proposta di Qwen | Esempio (NATURAL PLAN Trip) | Controllo |
|---|---|---|
| 1. campi | `prompt_0shot` è la richiesta, `golden_plan` il gold | i campi esistono in tutti gli esempi |
| 2. specifica | piano = sequenza di città; vincoli: volo diretto, somma dei giorni, finestre degli eventi | è scritta correttamente nel linguaggio dei vincoli |
| 3. regole di estrazione | "from A to B" → volo A→B | ogni numero del testo viene letto; nessun catalogo vuoto; nessun valore inventato |
| 4. regole di lettura del piano | "Day 1-3: Visit Rome" → città 1 = Rome | ogni passo del gold viene ritrovato ed è un valore del catalogo |
| 5. template di output | `**Day {start}-{end}:** Visiting {city}…` | il gold, scritto e poi riletto, torna identico; l'evaluator ufficiale lo accetta |

Due controlli valutano la specifica nel suo insieme:
- **Correttezza:** i piani gold devono superare tutti i vincoli. Inoltre si
  inseriscono valori inventati nei gold, e la specifica deve accorgersene.
- **Accordo:** sulle risposte già valutate nel dataset, il nostro verificatore deve
  dare lo stesso giudizio dell'evaluator ufficiale almeno nel 95% dei casi. Questo
  controllo trova le regole troppo permissive, che i gold da soli non mostrano.

Se un controllo fallisce, il motivo torna a Qwen (per esempio "il numero 5 alla
posizione 312 non è stato letto") e Qwen riprova, per al massimo 3 round. Se tutto
passa, la scheda diventa il **manifest** e viene congelata.

### 3.2 Pianificazione: il ciclo originale

Per ogni esempio del test:

1. **Estrazione.** Qwen legge la richiesta e riporta i requisiti, ognuno con il
   pezzo di testo da cui viene. Il codice controlla che quel pezzo esista davvero.
2. **Costruzione.** Il codice ricava dai vincoli l'ordine dei passi: se un vincolo
   lega il passo 2 al passo 1, il 2 viene dopo. Poi chiede a Qwen un passo alla
   volta, offrendo **solo candidati che non violano già un vincolo**.
3. **Verifica.** Ogni vincolo dà PASS, FAIL o UNKNOWN, senza modello.
4. **Riparazione.** Se c'è un FAIL, il codice risale al passo che l'ha causato e
   chiede a Qwen di rifare solo quello. Accetta il nuovo stato solo se è
   strettamente migliore. Si confrontano tre bracci di riparazione:
   - `global`: ripianificazione intera;
   - `cost_aware`: riparazione selettiva R5;
   - `cost_aware+fallback`.

   Come baseline c'è `direct` (B0), il piano scritto in una sola chiamata.
5. **Export.** Il piano viene scritto nel formato del benchmark.

**Solo alla fine**, a episodi chiusi, l'evaluator ufficiale dà il voto. Non entra
mai nella riparazione.

## 4. La parte deterministica non sparisce

L'efficienza della tesi viene dal fatto che il codice calcola tutto ciò che non
richiede una scelta, e Qwen decide solo le scelte vere. **Questo resta identico.**

Per esempio, in un piano di NATURAL PLAN Trip:

| Parte del piano | Chi la produce |
|---|---|
| ordine delle città | **Qwen** |
| giorni per città, giorno di inizio e di fine, volo, testo "Fly from…" | codice |
| scelta dei candidati validi, verifica dei vincoli, individuazione del passo da riparare | codice |

Cambia solo **chi scrive le regole che il codice deterministico esegue**: prima
Python scritto a mano, ora una specifica scritta da Qwen **una volta per benchmark**.
Il costo in più (≤ 800 chiamate di onboarding) si paga una sola volta e si spalma su
tutti gli esempi.

**Il rischio:** il risparmio dipende dalla qualità della specifica. Se Qwen dimentica
un vincolo, il codice non pota quei candidati e non trova quell'errore. Per questo
nell'esperimento si contano anche le chiamate per piano.

## 4b. Due verificatori, con ruoli diversi

| | Verificatore locale (`gplan/verify.py`) | Evaluator ufficiale del benchmark |
|---|---|---|
| vede il gold? | **no**: solo richiesta e dati del problema | sì |
| da dove viene | dalla scheda scritta da Qwen, eseguita dal nostro codice | dagli autori del benchmark |
| quando | in tutta la pianificazione: pota i candidati, verifica, indica il passo da riparare, calcola l'obiettivo | alla fine, per il voto; in onboarding, solo sugli esempi di sviluppo, per collaudare la scheda |
| usato come feedback di riparazione? | **sì** | **mai** |

È la stessa divisione della tesi su TravelPlanner, dove il verificatore locale è
`operational_verifier_v2`, scritto a mano. Qui il verificatore locale nasce dalla
scheda.

## 4c. Obiettivo e piani di lunghezza variabile (21/11/2026)

Molti benchmark chiedono il piano **migliore**, non solo un piano valido. Meeting
Planning chiede di incontrare più amici possibile, Calendar Scheduling l'orario più
presto, TravelPlanner di stare nel budget. La richiesta è nella **descrizione del
compito**, cioè nel prompt e nel paper, non nei dati. Il nucleo prima non la
gestiva; ora la gestisce in modo generico:

- **nella scheda**, una voce opzionale `objective: {sense: max|min, value: espressione, label}`,
  proposta da Qwen e controllata come i vincoli;
- **nel confronto tra piani**, l'ordine è (FAIL, UNKNOWN, obiettivo): un piano valido batte
  sempre uno non valido;
- **nei prompt**, Qwen riceve l'obiettivo a ogni scelta, nel piano in una chiamata (B0) e
  nella ripianificazione;
- **nella riparazione**, tolti i FAIL, fino a 2 round di miglioramento: un passo alla volta
  nel braccio selettivo, partendo dai passi vuoti; tutto il piano nel braccio globale.
  Il nuovo piano si tiene solo se resta valido e migliora davvero;
- **nei piani di lunghezza variabile**, un piano più corto lascia vuote per scelta le celle
  dopo l'ultima letta (per esempio 3 incontri su 5 possibili);
- **nell'onboarding e nelle misure**, una risposta è giudicata corretta se è valida **e**
  ha un obiettivo non peggiore del gold, come fa la metrica ufficiale. Il controllo di
  accordo verifica anche che Qwen abbia scelto l'obiettivo giusto, nella direzione giusta.

Senza obiettivo, il comportamento è identico a prima: su NATURAL PLAN Trip i 1.600
esempi danno esiti identici a quelli salvati.

## 5. Differenze esatte con la struttura TravelPlanner (`src/`)

Anche la struttura attuale ha un nucleo generico (`core/engine.py`,
`core/repair*.py`, ledger, trasporto). La differenza è **dove sta la conoscenza del
benchmark e chi la scrive**.

| Componente | TravelPlanner oggi | Struttura nuova |
|---|---|---|
| lettura della richiesta | Qwen più un `build_spec` Python con regole per TravelPlanner | Qwen più un controllo generico delle evidenze |
| lettura dei dati | funzioni Python sulle tabelle TravelPlanner | regole regex proposte da Qwen |
| scomposizione | catalogo di nodi e archi permessi scritto a mano (`decomposer_v43`) | passi e dipendenze ricavati dai vincoli |
| candidati | tabelle di opzioni e costi calcolate in Python | potatura generica sui vincoli |
| verificatore | `operational_verifier_v2`, Python | la stessa specifica, valutata |
| riparazione | motore generico più profili per dominio (lodging, diversity, envelope) | motore generico, nessun profilo |
| export | Python specifico | template proposto da Qwen |
| benchmark nuovo | si scrive un nuovo adapter | onboarding automatico |

**Uguale:**
- Qwen come modello, in modalità sole-planning;
- il ciclo e i bracci B0, globale e R5;
- evaluator solo offline;
- protocolli congelati e autorizzazioni separate.

**Differenza piccola, da dichiarare:** la struttura nuova accetta solo uno stato
strettamente migliore, quella attuale uno non peggiore.

**Cosa ha in più quella attuale:**
- replay senza reinvii;
- limiti in unità per ogni nodo;
- conoscenza fine del dominio, per esempio i costi in Decimal e la tabella dei costi
  minimi di viaggio passata nel prompt.

Sul blocco 1 di Qwen, la specifica pubblica di TravelPlanner scritta nel linguaggio
nuovo concorda con il verificatore congelato su 14.077 coppie su 14.964 (94,1%):
espressiva, ma non identica.

## 6. Separazione dal lavoro vecchio

Il lavoro vecchio è servito a progettare quello nuovo, ma **il nuovo non ne importa,
esegue o modifica nulla**:

- **Trasporto verso Qwen** (`live/https.py`, `live/transport.py`): riscritto qui con
  le stesse regole della campagna v3, cioè TLS verificato, nessun redirect, registro
  scritto prima di ogni invio, un secondo tentativo solo dopo una connessione fallita
  prima dell'invio, blocco su ogni dubbio.
- **Launcher del Portachiavi** (`live/with_keychain.py`): copia limitata a Qwen. Legge
  la stessa voce del Portachiavi.
- **Parser delle tabelle TravelPlanner** (`formats/travelplanner_tables.py`): copia
  verificata identica agli originali su tutti i 1.225 riferimenti e sulle 13.572
  stringhe stradali.
- **Studio di parità**: legge i file della run congelata come dati e ne controlla gli
  hash, senza eseguirne il codice. Rieseguito, dà lo stesso risultato salvato.
- **`tests/test_separation.py`** fa fallire i test se qualcosa importa il pacchetto
  della tesi, aggiunge percorsi verso `src/` o `scripts/`, o esegue file presi per
  percorso.

Nessun file versionato fuori da `generalization/` è stato modificato.

## 7. L'adattatore Qwen (`live/`)

È il collegamento tra la struttura e Qwen. Non contiene logica di pianificazione:

```
nucleo: "scegli la città 2 tra questi candidati"
  → render: messaggi di chat, uguali per ogni benchmark
  → registro "sending" su disco (prima di leggere la chiave e di inviare)
  → chiave da AILAB_QWEN_API_KEY, messa lì dal launcher; mai scritta su file
  → POST HTTPS a lab-qwen38: temperatura 0, ragionamento disattivato, una chiamata alla volta
  → risposta controllata: modello giusto, una scelta, JSON valido, nessuna eco della chiave
  → JSON al nucleo
```

| Caso | Che cosa succede |
|---|---|
| connessione fallita prima dell'invio | un secondo tentativo |
| timeout o interruzione a richiesta forse partita | **blocco totale**, anche dopo un riavvio; nessun reinvio |
| errore HTTP, risposta non valida, risposta troncata | risposta vuota registrata; il piano prosegue |
| tetto di chiamate raggiunto | stop |
| hash del protocollo diverso da quello autorizzato | nessuna chiamata parte |

I limiti di output per ogni tipo di chiamata sono in `live/backend.py` e sono
registrati nel protocollo.

## 8. L'esperimento: lobo_v1 ("leave-one-benchmark-out")

**Domanda:** con nucleo, adattatore e controlli congelati, Qwen adatta da solo la
struttura a un benchmark su cui il nucleo non è mai stato sviluppato, e lo risolve?

**Benchmark: NATURAL PLAN Meeting Planning.** 1.000 esempi, con risposte di Gemini
già valutate. È l'unico a portata che non ha mai guidato lo sviluppo, nemmeno come
dominio giocattolo. NATURAL PLAN Trip resta **di sviluppo**: la regola delle finestre
è stata scelta guardando il file intero, e sui soli primi 100 esempi la regola
sbagliata e quella giusta superano tutti i controlli.

**Regole contro la contaminazione**, imposte da un registro append-only:
`core_frozen → evaluator_frozen → split_done → manifest_frozen → test_opened → test_measured`.
- si congelano gli hash di `gplan/`, `live/` e `lobo/`: se un file cambia, il
  benchmark diventa di sviluppo;
- lo split avviene prima di leggere i dati e stampa solo conteggi e hash;
- il test si apre una sola volta, e solo dopo che il manifest è congelato;
- nessuna scheda viene scritta o corretta a mano: se l'onboarding fallisce, il
  fallimento è il risultato.

**Stato al 21/11/2026:**

| Fase | Stato |
|---|---|
| A0: protocollo congelato | v1.1 fatto (`ff6cd169…`), **superato dall'obiettivo**: va rifatto come v1.2 dopo il pilota |
| A1: download | fatto. Dati `cabd5537…` (1.000 esempi), evaluator ufficiale `0227d6ec…` |
| A2: wrapper dell'evaluator | fatto. `lobo/evaluators/meeting_planning.py` (`a9d60f1e…`), scritto dal solo codice ufficiale |
| A3: split alla cieca | fatto. 200 esempi di sviluppo e 800 di test sigillati, seed `lobo_v1_meeting` |
| B: onboarding con Qwen sui 200 di sviluppo | **da autorizzare** (live, ≤ 800 chiamate) |
| C+D: misure e pianificazione sul test | **da autorizzare** (live; con l'obiettivo fino a ~110 chiamate per esempio pianificato, numero di esempi da fissare nella v1.2, proposta 100) |

Il registro è in `results/lobo_v1/ledger.jsonl`, non versionato. Una copia è in
`protocols/lobo_v1/ledger_snapshot.jsonl`: contiene solo hash, nessun dato.

**Emendamento v1.1 (20/11/2026).** Un controllo a secco della fase B, fatto con
proposte finte e malformate (nessuna chiamata a Qwen, nessun contenuto del dataset,
test sigillato, onboarding mai eseguito), ha trovato due difetti generici del nucleo.
Avrebbero fatto fallire la fase B indipendentemente da Qwen:

1. un modello di chat risponde con un solo oggetto JSON, mentre le regole erano
   attese come lista, quindi ogni proposta di regole sarebbe risultata vuota. Ora
   viaggiano come `{"rules": [...]}`;
2. una proposta malformata faceva crashare l'onboarding (81 prove su 300) invece di
   essere rifiutata con il motivo. Ora è un rifiuto.

Il congelamento v1.0, mai consumato, è archiviato in `results/lobo_v1_0_superseded/`
e in `protocols/lobo_v1/ledger_v1_0_superseded.jsonl`. Lo split rifatto con lo
stesso seed è identico byte per byte.

**Criteri fissati in anticipo:**
- onboarding accettato;
- prompt del test letti senza problemi ≥ 98%;
- piani gold con tutti i controlli PASS ≥ 98%;
- accordo con i voti ufficiali ≥ 95%;
- successo ufficiale per condizione e braccio, con le chiamate. Ipotesi:
  `guards`+`cost_aware` ≥ `direct`, con chiamate ≤ `global`.

Un fallimento si pubblica così com'è.

**Osservazioni dichiarate prima del congelamento**, ricavate dal codice ufficiale e
non dai dati:
1. L'evaluator ufficiale legge il piano gold così com'è salvato, quindi come lista di
   passi, mentre il nucleo legge i campi gold come testo.
2. La metrica ufficiale confronta il **numero di incontri** con quello del gold:
   premia l'ottimalità, e il nucleo non ha un obiettivo globale esplicito.

Se l'esperimento fallisce per uno di questi due motivi, è un risultato sul nucleo,
non qualcosa da correggere durante il protocollo.

## 8b. Pilota live su NATURAL PLAN Trip (prima della v1.2)

Prima di congelare la v1.2 si prova la struttura end to end con **Qwen vero**, in
piccolo, sul benchmark di **sviluppo**. Se Qwen inciampa, si può correggere il codice
senza contaminare Meeting Planning, che resta intatto.

- **Protocollo:** `pilot/trip_live_protocol.json`; **lanciatore:** `pilot/trip_live.py`.
- **Onboarding:** su 20 esempi di Trip, con l'accordo verificato sulle risposte di Gemini.
- **Pianificazione:** 3 esempi diversi da quei 20, con `direct` (B0) e `guards`, poi i bracci
  `global` e `cost_aware` (R5); voto ufficiale alla fine.
- **Tetto:** 300 chiamate, una alla volta, circa 15–40 minuti.
- **Prova offline con il modello finto:** onboarding accettato in 25 chiamate; i piani girano
  in tutte le combinazioni con 20–30 chiamate a esempio.
- **Output:** `results/pilot_trip_live_v1/` (non versionata).

## 9. Come si avvia (quando autorizzato)

Dalla cartella `generalization/`. L'hash del protocollo fa da autorizzazione:
avere la chiave non basta. La chiave è disponibile solo al processo figlio del
launcher.

**Fase B: onboarding sui 200 esempi di sviluppo.** Il test non viene letto.

```bash
GPLAN_PROTOCOL=protocols/lobo_v1/protocol.json GPLAN_AUTHORIZED_SHA256=98a3e7e11de11f41cf013b1ab71776c122027ef2654edcbec7da6e55b71272ad GPLAN_AUDIT_DIR=../results/lobo_v1/audit_B GPLAN_MAX_CALLS=800 python3 live/with_keychain.py -- python3 -m lobo.onboard_dev --ledger ../results/lobo_v1/ledger.jsonl --split ../results/lobo_v1/split --protocol protocols/lobo_v1/protocol.json --out ../results/lobo_v1/onboarding_Q --arm Q --model-factory live.backend:from_environment --evaluator lobo.evaluators.meeting_planning:grade --evaluator-path lobo/evaluators/meeting_planning.py
```

**Fasi C+D: test aperto una sola volta.** Prima si misurano gli artefatti, poi si
pianifica su 200 esempi del test.

```bash
GPLAN_PROTOCOL=protocols/lobo_v1/protocol.json GPLAN_AUTHORIZED_SHA256=98a3e7e11de11f41cf013b1ab71776c122027ef2654edcbec7da6e55b71272ad GPLAN_AUDIT_DIR=../results/lobo_v1/audit_CD GPLAN_MAX_CALLS=12800 python3 live/with_keychain.py -- python3 -m lobo.test_once --ledger ../results/lobo_v1/ledger.jsonl --split ../results/lobo_v1/split --manifest ../results/lobo_v1/onboarding_Q/manifest_Q.json --arm Q --out ../results/lobo_v1/test_Q --model-factory live.backend:from_environment --evaluator lobo.evaluators.meeting_planning:grade --evaluator-path lobo/evaluators/meeting_planning.py --graded-field pred_5shot_pro --planning '{"conditions": ["direct", "guards", "chain"], "arms": ["global", "cost_aware", "cost_aware+fallback"], "limit": 200, "seed": "lobo_v1_meeting", "call_budget": 12}'
```

Un primo congelamento, fatto prima di aggiungere il lanciatore della fase B, è stato
rifatto con lo stesso seed: lo split è risultato identico byte per byte, e nessun
dato era stato letto o eseguito. Il registro di quel primo congelamento è conservato
a parte.

## 10. Limiti

- Finora ogni prova usa un **Qwen finto** che dà le risposte giuste. Non sappiamo
  ancora se Qwen sappia scrivere schede che superano i controlli: è proprio questo
  che l'esperimento misura.
- Conosco il paper NATURAL PLAN: è conoscenza a priori del compito, non dei dati.
- 200 esempi di sviluppo potrebbero non contenere i casi limite.
- La guida del linguaggio inviata a Qwen contiene l'esempio generico `["req", "days"]`.
- I budget delle fasi live sono stime.

## 11. Mappa dei file

| Cartella | Contenuto |
|---|---|
| `gplan/` | nucleo: linguaggio dei vincoli, specifica, verificatore, grafo, planner, riparazione, onboarding, regole, export, pipeline |
| `live/` | adattatore Qwen: HTTPS, trasporto, backend, launcher del Portachiavi |
| `lobo/` | protocollo alla cieca: registro, split, fase B (`onboard_dev`), fasi C+D (`test_once`), wrapper dell'evaluator |
| `domains/`, `formats/` | adattatori di riferimento scritti a mano (sviluppo) e giocattoli |
| `parity/` | confronti offline con il verificatore congelato e con NATURAL PLAN Trip |
| `protocols/lobo_v1/` | protocollo, parametri, copia del registro |
| `pilot/` | pilota live su Trip (sviluppo) |
| `tests/` | 93 test offline |

I test si eseguono così:

```bash
cd generalization && python3 -m unittest tests/test_generalization.py tests/test_parity_io.py tests/test_end_to_end.py tests/test_natural_plan.py tests/test_onboarding.py tests/test_lobo.py tests/test_live.py tests/test_separation.py
```
