# Run live NATURAL PLAN Trip v1.1 (24/11/2026)

Primo esperimento live preregistrato del kernel di verifica su NATURAL PLAN Trip: 30 record di test reali,
modello Qwen del laboratorio, tre varianti (main, A_greedy, S_search) e in ognuna tre bracci (Global, R4-P0,
R5-P1) sullo stesso S0. È un risultato su piccola scala (30 istanze), non una stima sul benchmark intero.

## Identità della run

| Voce | Valore |
|---|---|
| Protocollo | `generalization/protocols/kernel_v1/protocol_live_np_trip_v1_1.frozen.json` |
| sha256 canonico (nominato dall'autorizzazione) | `b70587e26b4af336963663bcb889d558a4df43bbe20be014343fe10dc4a34a47` |
| sha256 dei byte del file | `238a60baddcd15b10569f846de22482fffe3ec589c05c19b1fc2f97bd2e97ac0` |
| code_sha256 | `581fad5f5afe098ed0110a60327ec6ef558dadfa903501cc61db0d668ec3a60a` |
| Commit del codice | `8f3ddf8` (branch `r5-kernel`, allineato con origin) |
| Dati di test | 30 record, sha256 `f701bd56…` (uguale a `split.data_sha256`) |
| Modello | `lab-qwen38`, temperatura 0, thinking disattivato, concorrenza 1 |
| Autorizzazione | Lorenzo Cozzolino, 2026-11-24, prima del lancio |
| Cartella | `results/kernel_v1_live_np_trip_v1_1/` (non versionata, come gli smoke) |
| Durata | 10:14:28 → 10:51:46, circa 37 minuti |

Controlli prima del lancio (offline): worktree pulito e allineato, hash canonico del protocollo ricalcolato da
`gplan.preregistration.canonical_sha256` uguale a quello scritto nel file, `live.run_live.code_sha256()` uguale,
cartella dei risultati inesistente.

## Infrastruttura

- `status: completed`, codice d'uscita 0, `replay_identical: true`.
- 1.284 chiamate logiche (tetto 5.000; attese 1.500–2.500), 1.312 tentativi fisici.
- 28 tentativi falliti, tutti HTTP 429 (rate limit) prima della risposta, regolarmente ritentati una volta con
  successo. Cadono circa ogni 40 chiamate (000040, 000080, …). Nessun POST incerto (`uncertain: 0`),
  nessun tentativo senza esito.
- Unità del trasporto: 1.063.736 in ingresso, 20.497 in uscita.

## Metrica primaria: successo consegnato (kernel_pass + gate di consegna)

Su questa run il successo consegnato coincide con `kernel_pass` in tutte le celle. Per R4-P0 e R5-P1 ogni
successo è anche `CERTIFIED_UNDER_ASSUMPTIONS` (assunzioni `requirement_grounding_weak:cities` e `:days`).

| Variante | Global | R4-P0 | R5-P1 | Risolti già in costruzione (S0) |
|---|---|---|---|---|
| main | 28/30 | 28/30 | 28/30 | 28/30 |
| A_greedy | 7/30 | 4/30 | 3/30 | 3/30 |
| S_search (riferimento, nessuna chiamata di pianificazione) | 30/30 | 30/30 | 30/30 | 30/30 |

Salvati dalla riparazione (S0 fallito, stato finale kernel_pass):

| Variante | Global | R4-P0 | R5-P1 |
|---|---|---|---|
| main | 0 su 2 | 0 su 2 | 0 su 2 |
| A_greedy | 4 su 27 | 1 su 27 | 0 su 27 |

Confronto a coppie sugli stessi episodi: in ogni braccio gli episodi risolti da A_greedy sono un sottoinsieme
di quelli risolti da main (nessun episodio risolto solo da A_greedy). main risolve in più 21 episodi con Global,
24 con R4-P0 e 25 con R5-P1.

## Chiamate per variante

| Variante | Estrazione | Costruzione | Global | R4-P0 | R5-P1 | Totale |
|---|---|---|---|---|---|---|
| main | 30 | 342 | 6 | 24 | 24 | 426 |
| A_greedy | 30 | 129 | 54 | 303 | 312 | 828 |
| S_search | 30 | 0 | 0 | 0 | 0 | 30 |

Totale 1.284, uguale al report del trasporto. Il riuso delle richieste identiche (`repeats_served`) ha evitato
chiamate soprattutto in Global: 18 richieste in main e 227 in A_greedy; in R4-P0 2 (A_greedy), altrove 0.
`campaigns.json` non riporta il riuso né le scelte forzate (`forced`) dentro la costruzione: queste due misure
non sono ricavabili dall'output senza modificare il codice e non sono riportate.

## Costruzione (main e S_search)

| Variante | complete | budget_exhausted | no_alternative | backtrack | passi |
|---|---|---|---|---|---|
| main (Qwen, 40 chiamate per record) | 28 | 2 | 0 | 556 | 1.300 |
| S_search (deterministica) | 30 | 0 | 0 | 1.614 | 3.429 |

In main i nodi segnalati sono soprattutto vicoli ciechi (`no_candidates`: 555), più 16 risposte fuori dai
candidati richieste una volta, 1 rifiutata e 13 fermate per fine budget. A_greedy non ha ricerca: S0 è completo
solo in 5 record su 30 e passa il kernel in 3; i fallimenti di S0 sono `direct_flight` (76), `city_set` (73) e
`event_window` (13).

I due record non risolti da main hanno esaurito il budget di costruzione (40 chiamate):

- `trip_planning_example_1068` (8 città): S0 vuoto; R4-P0 e R5-P1 esauriscono le 12 chiamate su `city_set` e
  `direct_flight`; Global usa 2 chiamate (10 richieste ripetute servite dal riuso) e resta su `event_window`.
- `trip_planning_example_1572` (10 città): S0 con 4 città su 10; stessi esiti, Global 4 chiamate (8 ripetute) e
  resta su `distinct_cities` ed `event_window`.

S_search risolve entrambi (170 e 693 backtrack).

Per numero di città, main fallisce solo un record da 8 città (su 7) e uno da 10 (su 3). A_greedy non risolve
nessun record con 6 o più città con R4-P0 e R5-P1; Global ne risolve uno da 9 città.

## Metrica secondaria: exact match ufficiale di NATURAL PLAN

Calcolato dopo la fine di tutti gli episodi, sul testo esportato dello stato finale, con `exact_match` di
`experiments/natural_plan_trip_live_split.py`; per ogni piano coincide con
`parity/natural_plan_check.py:official_score` sulla vista dell'evaluator. Mai usato come feedback.

| Variante | Global | R4-P0 | R5-P1 |
|---|---|---|---|
| main | 28/30 | 28/30 | 28/30 |
| A_greedy | 7/30 | 4/30 | 3/30 |
| S_search | 29/30 | 29/30 | 29/30 |

Accordo con il kernel: nessun piano ha exact match senza kernel_pass. L'unico disaccordo è
`trip_planning_example_1122` in S_search (kernel_pass, exact match 0). Il piano Frankfurt 4, Milan 3, Stuttgart 4,
Lisbon 3, Nice 2, Edinburgh 2, Geneva 5, Dubrovnik 4 rispetta durate, finestre (Milan 4–6, Stuttgart 6–9,
Edinburgh 12–13), 20 giorni totali e voli diretti (verificato a mano sul prompt). È un'alternativa valida
diversa dal gold, come le 2 eccezioni già viste sulle risposte Gemini.

## Lettura

1. **Nuova vs vecchia struttura (main vs A_greedy).** La costruzione con backtracking e candidati vincolanti
   porta S0 da 3/30 a 28/30 con meno chiamate in totale (426 contro 828). Il guadagno viene dalla costruzione,
   non dalla riparazione.
2. **Riparazione selettiva vs Global.** Con S0 buono (main) la riparazione non ha margine: i 2 fallimenti
   restano tali in tutti i bracci. Con S0 debole (A_greedy) Global salva più episodi (4) di R4-P0 (1) e R5-P1 (0),
   e costa meno (54 chiamate contro circa 300) anche grazie al riuso. Su questa run la riparazione selettiva
   R4/R5 non aggiunge successi rispetto a Global; i suoi successi però sono certificati sotto assunzioni.
   Su un benchmark dove il problema è l'ordine globale delle tappe, le unità locali di R4/R5 non bastano
   (vedi la voce smoke v2 in `docs/decisions.md`).
3. **Sola struttura (S_search).** La ricerca deterministica guidata dal verificatore risolve 30/30 senza chiamate
   di pianificazione. Su NATURAL PLAN Trip la struttura da sola basta; il contributo di Qwen in main è scegliere
   l'ordine dentro la ricerca, e con 40 chiamate non arriva in fondo su 2 record. S_search è un riferimento,
   non un metodo LLM.

## Limiti

- 30 istanze: le differenze piccole (per esempio 4 contro 3) non sono conclusive.
- Riuso e scelte forzate dentro la costruzione non sono registrati nell'output.
- Le assunzioni `requirement_grounding_weak` (città e giorni estratti dal modello) valgono per tutti i
  certificati.
- Nessun dato di sviluppo o di test è stato usato per modificare codice o protocollo dopo il congelamento.

L'analisi è stata eseguita offline su `results/kernel_v1_live_np_trip_v1_1/out/` con lo script di sola lettura
`generalization/experiments/analyze_np_trip_live_v1_1.py` (fuori dal perimetro di `code_sha256`, che resta
`581fad5f…`), senza modificare codice, test o protocolli. Da `generalization/`:
`python3 -I -B experiments/analyze_np_trip_live_v1_1.py > analisi.json`.
