# Coorte v4.3 su validation (held-out) — esito live

Data: 2026-11-10. Manifest `adbd1d57372573b12c7d2affb4f427d616d43b7e532a365afa48b13e78d14690`
(`protocols/cohort_v4_3_validation_frozen.json`), autorizzato esplicitamente. Metodo
congelato dal train (commit `3e9b043`). Piano di analisi pre-registrato nel manifest
prima di qualunque esito (vedi `docs/cohort_v4_3_validation_20261110.md`).

## Esecuzione

- 958 POST su un massimo di 989 (D-fixed 296, D-chain 296, D-auto 366).
- Nessun errore di trasporto o di credenziali, nessun retry, nessuno stop sistemico.
- Fase A 43/43 in ogni condizione. Fase B 42/43 in ogni condizione.
- **Riga 11**: fase B interrotta in tutte e tre le condizioni al primo produttore
  (`transfer:01`, `invalid_output`). Qwen ha scelto il volo F3574992, partenza 22:51
  e arrivo 00:42 del giorno dopo, e la validazione strutturale ha rifiutato l'output.
  Come da protocollo la riga conta come non consegnata.

Artefatti non versionati: `results/rq0/v4_3_validation/cohort/`,
`results/rq0/v4_3_validation/final/`.

## Punteggio ufficiale (offline, dopo il freeze, mai feedback)

60 righe, con le non eseguite e le non consegnate contate come fallite. B0, S0 e R0
vengono dalla collection v3.0, letta in sola lettura e valutata nello stesso run.

| Condizione | Consegnati | CS micro | CS macro | Hard macro | **Full pass** |
|---|---:|---:|---:|---:|---:|
| D-fixed | 42 | 0,502 | 0/60 | 28/60 | **0/60** |
| D-chain | 42 | 0,675 | 30/60 | 25/60 | **25/60** |
| D-auto | 42 | 0,673 | 29/60 | 27/60 | **26/60** |
| B0 (planning diretto, v3.0) | 60 | 0,931 | 29/60 | 30/60 | 15/60 |
| S0 (costruzione v2.1, v3.0) | 34 | 0,356 | 0/60 | 0/60 | 0/60 |
| R0 (repair v2.5, v3.0) | 34 | 0,504 | 13/60 | 14/60 | 8/60 |

Sulle sole 43 righe eleggibili: D-chain 25/43 (58%), D-auto 26/43 (60%), B0 11/43,
R0 8/43. Il dato è descrittivo e non è pre-registrato.

## Analisi pre-registrata (full pass per riga, 60 righe)

| Ipotesi | Confronto | Vittorie–sconfitte | p | p Holm | Esito (α = 0,05) |
|---|---|---:|---:|---:|---|
| H1 | D-chain vs D-fixed | 25–0 | 6,0·10⁻⁸ | 1,2·10⁻⁷ | **significativo** |
| H2 | D-auto vs D-fixed | 26–0 | 3,0·10⁻⁸ | 8,9·10⁻⁸ | **significativo** |
| H3 | D-auto vs D-chain | 4–3 | 1,0 | 1,0 | non significativo |

Secondari (test dei segni, senza correzione):

| Confronto | Vittorie–sconfitte | p |
|---|---:|---:|
| D-chain vs B0 | 16–6 | 0,052 |
| D-auto vs B0 | 17–6 | 0,035 |
| D-chain vs R0 | 17–0 | 1,5·10⁻⁵ |
| D-auto vs R0 | 19–1 | 4,0·10⁻⁵ |

- In H3, D-chain vince le righe 0, 5 e 16; D-auto vince le righe 120, 128, 136 e 138.
- Contro B0, 4 delle 6 righe vinte da B0 (6, 7, 9, 13) sono tra le 17 non eleggibili,
  dove le condizioni v4.3 non vengono eseguite. Le altre due sono 66 e 135.

## Diagnosi dei fallimenti (righe consegnate ma non full pass)

| Causa | D-fixed | D-chain | D-auto |
|---|---:|---:|---:|
| Lodging assente (`is_not_absent`, alloggio) | 12 | 12 | 10 |
| `valid_cost` | 2 | 5 | 3 |
| Diversità ristoranti e attrazioni | 42 | 0 | 1 |
| Pasto assente il giorno 2 | — | 0 | 2 |

1. **Lodging assente: la prima causa di fallimento nelle condizioni collegate.** Le
   righe sono le stesse in tutte le condizioni: 61, 66, 68, 71, 74, 75, 120, 124, 128,
   131, 134, 135. In D-auto le righe 120 e 128 si salvano. I sottotipi sono due.
   - **(a) Difetto deterministico del catalogo, 4 righe (61, 68, 124, 135).**
     - In validation l'interprete v3.0 codifica "camere non condivise" come
       `room=shared` con `polarity=forbid`. `decomposer_v41.eligible_rooms` ignora la
       polarità e tratta il vincolo come "solo camere condivise". La lista delle
       stanze ammissibili risulta vuota, e il prompt chiede correttamente di astenersi.
     - Sul train questo caso non compariva: tutti i vincoli di stanza erano
       `requested`. È un **difetto di interfaccia tra l'interprete di validation e il
       catalogo**, che la validation ha fatto emergere.
   - **(b) Astensione di Qwen con stanze elencate, 8 righe in D-chain (66, 71, 74,
     75, 120, 128, 131, 134).**
     - La lista è non vuota (da 2 a 5 stanze), e l'istruzione dice "never answer
       '-'". Qwen risponde comunque `lodging_unavailable_or_unverified`.
     - Tutte queste righe hanno un permesso esplicito della casa: fumo, feste, ospiti,
       animali o bambini.
     - È lo stesso schema della riga 31 del train.
2. **`valid_cost`** (righe 77, 79, 125 in entrambe le condizioni; 136 e 138 solo in
   D-chain). Sono sforamenti del budget residuo, coerenti con il caso della riga 1 del
   train.
3. **D-fixed**: la diversità è violata in 42/42 righe, come sul train. È l'effetto
   atteso di giorni indipendenti.

## Lettura per la tesi

1. **L'effetto della struttura delle dipendenze si replica su dati held-out.**
   - Con lo stesso catalogo, lo stesso modello e le stesse chiamate, collegare i giorni
     porta il full pass da 0/60 a 25–26/60. Lo confermano H1 e H2, significative dopo
     Holm, senza nessuna sconfitta.
   - Il train dava 0 → 9–11 su 14: la direzione e l'ordine di grandezza sono
     confermati.
2. **Il decomposer LLM non aggiunge valore misurabile rispetto alla catena fissa**
   (H3: 4–3, p = 1,0). Costa il 24% di chiamate in più (366 contro 296). La differenza
   sta tutta nel rumore delle singole righe.
3. **Il metodo v4.3 supera il planning diretto e il repair della v3.0** sulle stesse
   righe:
   - D-auto vs B0 17–6 (p = 0,035), D-chain vs B0 16–6 (p = 0,052): secondari, senza
     correzione;
   - contro R0 il vantaggio è netto in entrambe le condizioni.
   - Il confronto con B0 è prudente: B0 viene eseguito anche sulle 17 righe non
     eleggibili, che per la v4.3 contano come fallite.
4. **I limiti residui sono localizzati e spiegabili.**
   - Circa due terzi dei fallimenti delle condizioni collegate sono lodging assenti.
   - Un terzo di questi è un difetto deterministico (polarità del vincolo di stanza);
     il resto è un'astensione dell'LLM legata ai permessi della casa.
   - Nessuna correzione è stata applicata: il metodo resta congelato e questi esiti
     non vanno usati per modificarlo e poi rivalutarlo sulle stesse righe.

## Raccomandazione

- Riportare nella tesi questo risultato come evidenza principale held-out:
  - struttura (H1/H2) sì;
  - decomposizione LLM (H3) no;
  - confronto descrittivo con B0 e R0.
- Un'eventuale v4.4 (polarità del vincolo di stanza, astensione sul lodging) è
  sviluppo nuovo:
  - va fatta sul train;
  - la validation è ormai consumata per la v4.3 e non va riusata come test della v4.4;
  - un confronto held-out per la v4.4 richiederebbe righe nuove, che in TravelPlanner
    sono limitate: il test set non ha etichette pubbliche e le righe validation da 5 e
    7 giorni sono multi-città.
