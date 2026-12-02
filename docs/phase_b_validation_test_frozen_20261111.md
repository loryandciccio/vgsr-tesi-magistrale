# Fase B — test held-out sulla validation (repair v3.0): manifest congelato — 2026-11-11

Stato: **CONGELATO, IN ATTESA DI AUTORIZZAZIONE SEPARATA**. 0 chiamate.

- Manifest: `protocols/phase_b_validation_test_frozen.json`, SHA-256
  `85d485162579c6ecf2b72abbe55d06c82f7ad66e5c7451b1c3e624aed5bf9919`.
- Codice: `adapters/travelplanner/phase_b_validation.py`, `scripts/phase_b_validation.py`
  (`freeze` / `run` / `collect`); test offline `tests/test_phase_b_validation.py`.
- Metodo congelato dopo il pilot sul train (manifest `6b04b5dc…e072`). Il pilot non ha
  indotto modifiche: dal commit del pilot nessun file di `src/` è cambiato, tranne il
  nuovo modulo di campagna. Motore `repair-v3.0`, profilo
  `tp-repair-v3.0-v43-substrate-v1`, verificatore v2.1 e wallet 12 sono identici.

## Popolazione
Comprende ogni costruzione v4.3 di validation consegnata che il verificatore v2.1
classifica come non RECOVERED. La popolazione è definita solo per via operativa:
nessuno score ufficiale letto, nessuna iniezione.

| Strato | Stati | Costo medio del primo candidato, P0 (R4) | P1 (R5) |
|---|---|---|---|
| D-fixed | 42 | 6,0 | 2,3 |
| D-chain | 17 | 6,0 | 3,4 |
| D-auto | 16 | 6,6 | 3,3 |
| **Totale** | **75** | | |

- P0 e P1 scelgono un primo candidato diverso in 75 stati su 75, quindi il
  contrasto è informativo per costruzione.
- Bracci: R0, R1, R4 e R5, ruotati per indice dello stato mod 4. In tutto 300
  episodi, al massimo 3.600 chiamate.
- Esecuzione: concorrenza 1, nessun retry, ledger nuovo per episodio, arresto al
  primo errore sistemico.

## Analisi pre-registrata (campo `analysis` del manifest)
- **Primaria**:
  - contrasto R5 vs R4;
  - endpoint: full pass ufficiale dell'export finale consegnato;
  - test dei segni esatto a due code sugli stati discordanti, α = 0,05;
  - un episodio non completato conta come non superato.
- **Secondarie**: R4 vs R1, R1 vs R0, R5 vs R0, con lo stesso test e correzione
  di Holm sulle tre.
- **Descrittive**:
  - full pass per braccio e per strato (topologia, famiglia bloccante);
  - curva anytime per b ∈ {2, 4, 6, 8, 10, 12};
  - chiamate e token;
  - regressioni;
  - concordanza fra esito operativo e ufficiale;
  - divergenza del primo candidato;
  - RQ0: quota di stati recuperati da R4 o R5 ma non da R1, con IC esatto al 95%.
- L'evaluator ufficiale gira solo offline dopo il run, sugli export congelati. Lo
  scorer di validation è da scrivere prima dello scoring e deve implementare
  esattamente questa analisi.

## Rischi dichiarati
- Nel pilot nessun braccio ha recuperato D-fixed (0/14). D-fixed vale 42 stati su
  75, quindi è plausibile un'ampia quota di stati concordanti a 0 che riduce la
  potenza del test primario. La scelta (d) di includerlo come strato resta valida
  e va riportata.
- Le diagnosi ufficiali v4.3 di queste righe sono già state viste. Il metodo di
  repair è generico e non contiene correzioni specifiche nate in validation.

## Run 1 (2026-11-11/12): arresto per timeout

- Il run autorizzato su `85d48516…9919` si è fermato dopo 184 episodi su 300, con
  1.606 chiamate. L'episodio 45 R0 (D-chain, riga 71) è andato in timeout dopo 3
  chiamate. Il timeout è un errore sistemico e il runner si è arrestato come previsto.
- Episodi eseguiti: tutti i 42 stati D-fixed, i primi 4 stati D-chain e i bracci R1,
  R4 e R5 della riga 71.
- Record: `results/rq0/phase_b/validation_test/run-85d485162579c6ec.json`.
- L'episodio in timeout resta consumato e non viene rilanciato. Nell'analisi
  pre-registrata conta come non superato.

## Continuazione 1 (congelata, 0 chiamate)

- Manifest: `protocols/phase_b_validation_test_continuation_1.json`, SHA-256
  `05c02ded8874028919dc47ded669f636a774e417dbd2cd38c5f449c801399e26`.
- Contenuto: i 116 episodi del manifest padre mai avviati (indici 46–74: D-chain 13
  stati, D-auto 16), invariati, cioè stessi hash di protocollo e di S0, stesso
  ordine dei bracci e stesso wallet. Al massimo 1.392 chiamate.
- Controlli prima di qualsiasi chiamata:
  - hash del manifest padre;
  - ogni voce coincide con il padre;
  - le voci della continuazione e quelle consumate partizionano il padre;
  - nessuna voce della continuazione ha una directory già consumata.
- Analisi: quella del padre, invariata. Lo scoring raccoglie con `collect` sul
  manifest padre (300 episodi).
- Comando, previa autorizzazione separata legata allo SHA:
  `scripts/with_lab_keychain.py qwen -- … scripts/phase_b_validation.py continuation-run --manifest protocols/phase_b_validation_test_frozen.json --continuation protocols/phase_b_validation_test_continuation_1.json --authorize-continuation-sha256 05c02ded… --accept-unverified-limits`.
- **Rischio**: un nuovo timeout arresta di nuovo il run. In quel caso servirà
  un'altra continuazione, con lo stesso procedimento.
