# Ablazione v4.3 su validation — esito live (struttura × contesto derivato)

Data: 2026-11-11.
- Manifest: `cb3cea52b6b4d2185be448272c73d0ec0326c9dceca6373e4a0371604497085a`
  (`protocols/cohort_v4_3_ablation_frozen.json`), autorizzato esplicitamente.
- Disegno e analisi pre-registrata: `docs/cohort_v4_3_ablation_20261111.md`.

## Esecuzione

- 86 esecuzioni su 86 e 571 POST su un massimo di 602 (D-fixed-nc 286, D-chain-nc 285).
- Nessun errore di trasporto o di credenziali, nessun retry, nessuno stop.
- La fase A si è completata in 86 esecuzioni su 86. La fase B si è completata in 35
  su 43 per D-fixed-nc e in 36 su 43 per D-chain-nc.
- 15 output sono stati rifiutati dalla validazione strutturale (`invalid_output`):
  - 11 nelle giornate;
  - 4 nelle tratte, tra cui la riga 11 già osservata nella v4.3.
  Senza liste candidate, i nomi e i formati non validi sono più frequenti.

## Ambiente dell'evaluator

- **Ricostruzione autorizzata dal proprietario.** L'ambiente è stato ricostruito in
  `build/evaluator-env/` (cartella ignorata da Git, non più in una cartella temporanea), con la
  procedura di `results/evaluation/b0_train12_official_20261103/reproduce.md`:
  - sorgente e database dalla provenienza conservata, verificati per SHA-256;
  - CPython 3.10.21;
  - 105 pacchetti dal lock, con `uv pip check` superato.
- **Riproduzione verificata.** Il punteggio della validation v4.3 ricalcolato con il
  nuovo ambiente è identico per riga e nell'analisi a quello del 10/11.

## Punteggio ufficiale (offline, dopo il freeze, mai feedback)

60 righe. Le righe non eseguite e quelle non consegnate contano come fallite.

| Condizione | Consegnati | CS micro | CS macro | Hard macro | **Full pass** |
|---|---:|---:|---:|---:|---:|
| D-fixed-nc | 35 | 0,363 | 0/60 | 0/60 | **0/60** |
| D-chain-nc | 36 | 0,500 | 0/60 | 0/60 | **0/60** |
| D-fixed (v4.3) | 42 | 0,502 | 0/60 | 28/60 | 0/60 |
| D-chain (v4.3) | 42 | 0,675 | 30/60 | 25/60 | **25/60** |

Nelle condizioni -nc l'hard macro vale 0 per effetto del gating ufficiale: senza
alloggio, Complete Information fallisce e i vincoli hard non vengono valutati.

### Analisi pre-registrata

| Ipotesi | Confronto | Vittorie–sconfitte | p | p Holm | Esito |
|---|---|---:|---:|---:|---|
| H4 | D-chain vs D-chain-nc | 25–0 | 6,0·10⁻⁸ | 1,2·10⁻⁷ | **significativo** |
| H5 | D-chain-nc vs D-fixed-nc | 0–0 | 1,0 | 1,0 | non significativo |

- **Interazione** (descrittiva, in full pass):
  - effetto della struttura: +25 con il contesto, 0 senza;
  - effetto del contesto: +25 con giorni collegati, 0 con giorni indipendenti.
  - Differenza delle differenze: 25.
- **Secondari**:
  - D-chain-nc vs B0: 0–15, p = 6·10⁻⁵;
  - D-auto vs D-chain-nc: 26–0.

### Violazioni ufficiali per regola (righe consegnate)

| Regola | D-fixed-nc | D-chain-nc | D-fixed | D-chain |
|---|---:|---:|---:|---:|
| Alloggio assente | 35/35 | 35/36 | 12/42 | 12/42 |
| Diversità dei ristoranti | 35/35 | **9/36** | 42/42 | 0/42 |
| Diversità delle attrazioni | 35/35 | **3/36** | 41/42 | 0/42 |
| `valid_cost` | — (gating) | 1 | 2 | 5 |

Senza contesto, Qwen si astiene sull'alloggio in 79 risposte su 82
(`lodging_unavailable_or_unverified`), anche quando esiste una stanza ammissibile.

## Lettura

1. **I due fattori sono complementari, non additivi.** Nessuno dei due da solo produce
   un piano che passa tutto: 0/60 sia per D-chain-nc sia per D-fixed. Insieme
   producono 25/60.
2. **Ogni fattore ripara una classe di vincoli diversa.**
   - Gli archi tra i giorni risolvono i vincoli globali tra nodi fratelli. Anche senza
     contesto, D-chain-nc porta la diversità violata da 35/35 a 9/36 (ristoranti) e a
     3/36 (attrazioni).
   - Il contesto deterministico risolve le scelte che richiedono di filtrare le
     tabelle: alloggio ammissibile (notti minime, regole della casa, occupazione) e
     costi. Senza contesto, l'alloggio manca in quasi tutti i piani.
   - Il full pass richiede tutte e due le classi.
3. **H5 non è significativa sul full pass, ma non va letta come "la struttura non
   conta senza contesto".**
   - L'endpoint binario è saturato dal fallimento dell'alloggio.
   - L'effetto della struttura senza contesto è visibile sulla regola che ci si
     aspetta (diversità) ed è grande. È però un'osservazione secondaria e non
     pre-registrata come test.
4. **Rispetto alla letteratura**: in HiMAP-Travel lo stato condiviso mescola le due
   funzioni (luoghi usati e budget cumulativo). Qui le due componenti sono separate,
   ciascuna ha un effetto misurato, e senza addestramento.
5. **Per il repair (fase B)**: le due classi di fallimento hanno rimedi diversi
   (contesto fra fratelli contro filtro delle tabelle). È un argomento in più per
   candidati legati al supporto dei vincoli invece che al solo nodo sintomatico.

## Limiti

- Le celle con contesto vengono dal run del 10/11: stesse righe e input, alias e
  temperatura, ma un'altra sessione.
- Rimuovere il contesto rimuove anche l'istruzione "never answer '-'", che
  accompagnava la lista delle stanze. L'astensione sull'alloggio senza contesto
  misura quindi il pacchetto intero (lista più istruzione), non la sola lista.
- Il dominio è uno solo e i viaggi sono di 3 giorni.

Artefatti non versionati: `results/rq0/v4_3_ablation/cohort/` e `results/rq0/v4_3_ablation/final/`.
