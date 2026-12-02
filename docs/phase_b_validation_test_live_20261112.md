# Fase B — test held-out sulla validation: risultati (2026-11-12)

## Esecuzione
- Manifest padre `85d48516…9919`, eseguito in due run:
  - run 1: 184 episodi, arrestato per timeout all'episodio 45 R0;
  - continuazione 1 (`05c02ded…9e26`): 116 episodi, 1.010 chiamate, nessun errore.
- In totale 300 episodi: 299 completati, 1 errore (timeout, R0, D-chain riga 71),
  che conta come non superato. 2.616 chiamate generative su un massimo di 3.600.
  Nessun retry.
- Collection in sola lettura (`results/rq0/phase_b/validation_test/final/collection.json`).
  Scoring ufficiale offline con `scripts/evaluate_phase_b_validation.py`, che
  implementa l'analisi congelata. L'evaluator non è mai stato usato come feedback.

## Endpoint primario (pre-registrato)
**R5 vs R4, full pass ufficiale: 7 vittorie e 0 sconfitte, p = 0,0156 (test dei
segni esatto a due code), significativo ad α = 0,05.**

## Secondari (Holm sui tre)
| Contrasto | Vittorie–sconfitte | p | p Holm |
|---|---|---|---|
| R4 vs R1 | 1–1 | 1,0 | 1,0 |
| R1 vs R0 | 0–0 | 1,0 | 1,0 |
| R5 vs R0 | 7–0 | 0,0156 | **0,047** |

## Descrittive
| | R0 | R1 | R4 | R5 |
|---|---|---|---|---|
| Full pass (75 stati; S0: 0) | 4 | 4 | 4 | **11** |
| D-fixed (42) | 0 | 0 | 0 | 2 |
| D-chain (17) | 0 | 0 | 1 | 3 |
| D-auto (16) | 4 | 4 | 3 | 6 |
| Chiamate | 631 | 431 | 833 | 721 |
| Token di output | 82.119 | 64.344 | 112.218 | 110.147 |
| Recupero operativo entro 4 chiamate | 0 | 3 | 0 | 8 |
| Recupero operativo entro 12 chiamate | 3 | 3 | 3 | 10 |
| Regole ufficiali regredite rispetto a S0 | 0 | 0 | 0 | 0 |

- **R5 vs R4 per strato** (descrittivo): D-fixed 2–0, D-chain 2–0, D-auto 3–0.
- **Famiglie bloccanti**:
  - famiglie dell'alloggio (34–37 stati): R5 5, gli altri 1;
  - diversità dei ristoranti (43): R5 3, R0/R1 1, R4 0;
  - budget (8): R4 1, R5 1.
- **Primo candidato**: P0 e P1 divergono in 75 stati su 75.
- **Concordanza operativo/ufficiale**: 74 su 75 per braccio. Lo stato D-auto riga
  68 passa ufficialmente in tutti i bracci, mentre il v2.1 lo classifica FAIL: il
  verificatore è conservativo, non ha dato falsi recuperi.
- **RQ0** (R4 o R5 superano e R1 no): 7/75 = 9,3%, IC esatto al 95% 3,8–18,3%.
  Una soglia di rilevanza non era stata congelata nel manifest. Rispetto al 10%
  proposto nel progetto l'intervallo è a cavallo, quindi l'esito è inconclusivo.

## Lettura
1. **Contributo principale (RQ2)**: a parità di candidati, screening, verificatore e
   wallet, l'ordinamento cost-aware P1 recupera più piani di P0 (11 contro 4), senza
   sconfitte, con meno chiamate (721 contro 833) e prima (8 recuperi entro 4 chiamate
   contro 0). Il risultato replica la direzione del pilot sul train (15 contro 9) su
   dati held-out.
2. **Selezione oltre il sintomo senza ordinamento cost-aware (RQ1)**: nessun vantaggio
   (R4 vs R1 1–1). R4 spende il wallet su candidati ampi e costosi. Il valore dei
   candidati dal supporto emerge solo con P1.
3. **R0 (replanning globale)** non supera R1 e costa di più. R5 lo batte 7–0 anche
   dopo Holm.
4. **Limiti**:
   - effetto assoluto modesto: 11 piani su 75;
   - D-fixed resta quasi irrecuperabile (2/42);
   - 7 stati discordanti;
   - un solo backbone (Qwen) e temperatura 0;
   - le diagnosi ufficiali v4.3 di queste righe erano già note, ma il metodo non
     contiene correzioni specifiche nate in validation.
