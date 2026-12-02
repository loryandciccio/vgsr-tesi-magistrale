# Ablazione v4.3 su validation: struttura × contesto derivato (2×2)

Data: 2026-11-11. Stato: implementata e qualificata offline, manifest congelato,
**non eseguita live**. Serve un'autorizzazione separata.

## Perché

La validation v4.3 conferma H1 e H2: collegare i giorni porta il full pass da 0 a
25–26 su 60. Il confronto però non separa due fattori, perché D-fixed e D-chain
ricevono entrambe il contesto calcolato dalle tabelle pubbliche (catalogo v4.1–v4.3):
- archi di dipendenza: quali uscite di altri nodi un produttore vede;
- contratto deterministico: candidati, nomi già usati, stanze ammissibili, opzioni
  e famiglie di mezzi, budget impliciti e budget dei pasti.

Il precedente più vicino, HiMAP-Travel (arXiv 2603.04750), usa uno stato
condiviso scritto dagli agenti e un addestramento RL con reward dalle regole del
benchmark. Questa ablazione rende C1 un risultato sul meccanismo (vedi
`docs/research_program_20261111.md`).

## Disegno

| | Senza contesto derivato | Con contesto derivato (v4.3 congelata) |
|---|---|---|
| Giorni indipendenti | **D-fixed-nc** (nuova) | D-fixed (validation v4.3 consumata) |
| Giorni collegati | **D-chain-nc** (nuova) | D-chain (validation v4.3 consumata) |

- **Condizioni -nc** (`cohort_profile_v43_ablation.py`):
  - uguali al profilo di validation v4.3 della topologia base: nodi, genitori, input,
    cap, validatori, verificatore, replay dell'interprete v3.0, righe eleggibili;
  - unica differenza: ogni produttore riceve `decomposer_v40.node_instructions`, e
    le tratte anche la regola pubblica statica `MODE_RULE`;
  - le uscite dei nodi a monte restano nel corpo della richiesta: si toglie il
    contesto derivato, non le dipendenze.
- **Celle con contesto**: rilette in sola lettura dalla collection v4.3 consumata.
  L'hash (`f1b6fcff…f347`) è fissato nel manifest e ricontrollato dall'evaluator.
- **Invariato rispetto alla validation v4.3**: rotazione delle condizioni per
  riga mod 2, concorrenza 1, nessun retry, stop alla prima anomalia sistemica.

## Analisi pre-registrata (nel manifest)

- **Endpoint**: full pass ufficiale per riga sulle 60 righe. Le righe non eseguite
  contano come non consegnate.
- **Ipotesi**:
  - **H4**: D-chain vs D-chain-nc, effetto del contesto derivato con topologia
    collegata;
  - **H5**: D-chain-nc vs D-fixed-nc, effetto della struttura senza contesto.
- **Test**: test dei segni esatto a due code, correzione di Holm su H4–H5.
- **Secondari**:
  - D-fixed vs D-fixed-nc;
  - interazione descrittiva (differenza delle differenze);
  - D-chain-nc vs B0;
  - D-auto vs D-chain-nc;
  - metriche CS e hard, chiamate, fallimenti per regola.
- **Limite dichiarato**: le celle con contesto vengono da una sessione live
  precedente (stesse righe e input, stesso alias, temperatura 0). Le righe sono
  appaiate, ma i run sono diversi.
- **Natura dello studio**: è un'ablazione e non modifica il metodo, quindi usare le
  righe di validation è lecito. Nessuna esclusione, nessun rerun.

## Qualificazione offline

- Suite completa: 682/682. I 6 test nuovi sono in `tests/test_cohort_v43_ablation.py`
  e verificano:
  - file del metodo identici alla v4.3;
  - stessi input e antenati delle condizioni base;
  - manifest con H4 e H5 e riferimento consumato;
  - prova a secco con produttori sintetici: 12 prompt dei produttori senza alcun
    marcatore di contesto derivato, `MODE_RULE` su ogni tratta, topologie identiche
    alle condizioni base, che invece portano il contesto in ogni prompt;
  - analisi (Holm, interazione);
  - integrità del riferimento.
- **Catena di scoring non ancora provata end to end**: l'ambiente pinned
  dell'evaluator (in una cartella temporanea) è stato
  cancellato con la pulizia dei file temporanei. Per ricostruirlo bisogna scaricare
  CPython 3.10.21 e 105 pacchetti dal lock, il che richiede un'autorizzazione di
  download distinta. Procedura in
  `results/evaluation/b0_train12_official_20261103/reproduce.md`.

## Protocollo

- Manifest: `protocols/cohort_v4_3_ablation_frozen.json`, SHA-256
  `cb3cea52b6b4d2185be448272c73d0ec0326c9dceca6373e4a0371604497085a`.
- Dimensione: 43 righe × 2 condizioni = 86 esecuzioni, **al massimo 602 chiamate**.
- Lancio, solo dopo autorizzazione esplicita:
  `PYTHONPATH=src .venv/bin/python scripts/with_lab_keychain.py qwen -- env PYTHONPATH=src .venv/bin/python scripts/cohort_v43_ablation.py run-construction --manifest protocols/cohort_v4_3_ablation_frozen.json --authorize-manifest-sha256 cb3cea52b6b4d2185be448272c73d0ec0326c9dceca6373e4a0371604497085a --accept-unverified-limits`
- Scoring offline:
  1. `scripts/cohort_v43_ablation.py collect --output results/rq0/v4_3_ablation/final/collection.json`;
  2. `scripts/evaluate_cohort_v43_ablation.py` con `--context-collection
     results/rq0/v4_3_validation/final/collection.json`, `--reference-collection
     results/rq0/v3_0/repair_final/collection.json` e le relative ricevute.
