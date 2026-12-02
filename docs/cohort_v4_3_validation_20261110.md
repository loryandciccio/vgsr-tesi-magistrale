# Coorte v4.3 su validation (held-out): metodo congelato, analisi pre-registrata

Data: 2026-11-10. Stato: implementata e qualificata offline, manifest congelato,
**non eseguita live**. Serve un'autorizzazione separata.

## Metodo congelato

Il metodo validato è la v4.3, così come è stata sviluppata ed eseguita sul train
(commit `3e9b043`, manifest train `f11e8ca7…b32a`).

- I file `decomposer_v40`–`v43` e `cohort_profile_v40`–`v43` sono identici byte per
  byte al run di train. Lo verificano il diff vuoto e un test sugli hash.
- Le tre condizioni sono:
  - **D-fixed**: giorni indipendenti;
  - **D-chain**: giorni a catena;
  - **D-auto**: task graph generato da Qwen.
- Le sole differenze stanno fuori dal metodo, come nella coorte v3.0:
  - input da righe validation fissate;
  - artefatto `specification` = replay dell'interprete LLM v3.0 già congelato, con
    0 chiamate nuove. Il parser a regole del train non regge la formulazione delle
    query di validation;
  - etichette di versione, radici e prefissi propri;
  - radice `results/rq0/v4_3_validation/cohort`.

## Righe

- **Universo**: le 60 righe validation di tre giorni (`cohort_v30.UNIVERSE`). Sono le
  uniche a destinazione singola, perché in TravelPlanner le righe da 5 e 7 giorni
  sono multi-città.
- **Righe eseguite**: le 43 rese eleggibili dall'interprete v3.0.
- **Righe escluse**: 17 (11 per policy del benchmark, 6 con interpretazione
  incompleta). Valgono come non consegnate in ogni condizione, come in v3.0.
- Il test set non è utilizzabile: le sue etichette non sono pubbliche.
- **Avvertenza**: queste righe sono già state valutate offline per la v3.0 (B0, S0,
  R0). Nessuna decisione della serie v4.x ha usato quegli esiti: tutto lo sviluppo
  v4.0–v4.3 è guidato dal train. Restano comunque righe già osservate a livello di
  progetto, ed è un limite da dichiarare.

## Analisi pre-registrata (nel manifest, prima di qualunque esito)

- **Endpoint primario**: full pass ufficiale per riga sulle 60 righe.
- **Ipotesi**:
  - H1: D-chain vs D-fixed;
  - H2: D-auto vs D-fixed;
  - H3: D-auto vs D-chain.
- **Test**: test dei segni esatto a due code sulle righe discordanti (McNemar
  esatto), α = 0,05, correzione di Holm su H1–H3.
- **Secondari**:
  - CS micro e macro, hard macro, consegna, chiamate;
  - confronto descrittivo, con test dei segni, con **B0** (planning diretto) e
    **R0** (repair v2.5) della v3.0 sulle stesse 60 righe. Sono riletti dalla
    collection consumata in sola lettura, con hash verificati, e valutati nello
    stesso run dell'evaluator.
- **Vincoli**: nessuna esclusione di righe, nessun rerun, nessuna modifica del
  metodo dopo il freeze.

## Qualificazione offline

- Suite completa: 676/676. In `tests/test_cohort_v43_validation.py` ci sono 5 test
  nuovi. Coprono:
  - righe eleggibili;
  - specifica uguale al replay dell'interprete;
  - hash del metodo uguali al train;
  - piano di analisi nel manifest;
  - prova a secco;
  - test dei segni e correzione di Holm.
- Prova a secco con produttori sintetici sulle 43 righe: 129/129 esecuzioni.
- La catena di scoring è stata provata end to end sulla collection sintetica
  (`scripts/evaluate_cohort_v43_validation.py`). I riferimenti v3.0 riproducono
  esattamente i valori pubblicati: B0 15/60, R0 8/60.

## Protocollo

- Manifest: `protocols/cohort_v4_3_validation_frozen.json`, SHA-256
  `adbd1d57372573b12c7d2affb4f427d616d43b7e532a365afa48b13e78d14690`.
- Dimensione: 43 righe × 3 condizioni = 129 esecuzioni.
- Budget di chiamate: **al massimo 989 chiamate** (D-fixed 7, D-chain 7, D-auto 9
  per riga).
- Esecuzione: concorrenza 1, nessun retry, nessun fallback. Stop alla prima
  anomalia sistemica di trasporto o di credenziali.
- Lancio, solo dopo autorizzazione esplicita:
  `PYTHONPATH=src .venv/bin/python scripts/with_lab_keychain.py qwen -- env PYTHONPATH=src .venv/bin/python scripts/cohort_v43_validation.py run-construction --manifest protocols/cohort_v4_3_validation_frozen.json --authorize-manifest-sha256 adbd1d57372573b12c7d2affb4f427d616d43b7e532a365afa48b13e78d14690 --accept-unverified-limits`
- Scoring offline:
  1. `scripts/cohort_v43_validation.py collect --output results/rq0/v4_3_validation/final/collection.json`;
  2. `scripts/evaluate_cohort_v43_validation.py` con `--reference-collection
     results/rq0/v3_0/repair_final/collection.json` e la relativa ricevuta.
