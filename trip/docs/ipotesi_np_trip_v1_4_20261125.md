# Ipotesi della run NATURAL PLAN Trip v1.4, fissate prima dei risultati (bozza)

Data: 25/11/2026. **Bozza da approvare** (STOP 1). Le ipotesi si fissano prima del freeze e del lancio. Nessun esito
dei 60 record di test della v1.4 è noto a chi le scrive.

- Protocollo: `generalization/protocols/kernel_v1/protocol_live_np_trip_v1_4.json` (bozza; hash al freeze).
- Test: 60 record nuovi, i successivi ai 40 di sviluppo, ai 30 della v1.0/v1.1 e ai 60 della v1.3 nello stesso
  ordinamento. Nessuna run e nessuna scelta di sviluppo li ha usati.
- Modello: Qwen `lab-qwen38`, temperatura 0, concorrenza 1.
- Configurazione: quella della v1.3, con `swap_on_collision` (F1) e `suffix_escalation` (F2) accese in
  `pipeline.repair_search`.

Le basi sono i numeri salvati della v1.3 (60 record diversi) e la prova offline sui 40 di sviluppo con lo stand-in
casuale, più la prova offline della bozza con lo stand-in oracle. Questo file non fa parte del protocollo congelato: aggiungerlo ne cambierebbe l'hash.

**Il confronto con la v1.3 è tra campioni diversi.** I record della v1.4 hanno più viaggi lunghi (28 su 60 con 8 o
più città, contro 19 su 60 nella v1.3). Per questo le ipotesi sulle mosse nuove usano quote sugli episodi da
riparare, non conteggi assoluti, e non hanno un test statistico.

## Regole di lettura

- **Metrica primaria.** Successo consegnato per episodio: `kernel_pass` dello stato finale più il gate di consegna
  (`export_roundtrip.ok`).
- **Episodi da riparare.** Episodi con S0 non valido, per variante e condizione. **Salvati:** episodi da riparare
  con stato finale valido. **Quota di salvataggio:** salvati / episodi da riparare.
- **Tentativi invariati.** Nelle tracce di R4-P0 e R5-P1, sugli episodi da riparare, la quota di tentativi
  (`accepted` presente) con `unchanged` vero. Base v1.3 con lo stesso calcolo (dalle tracce salvate):
  A_greedy guards 245/362 = 68 % (R4-P0) e 310/458 = 68 % (R5-P1); A_greedy chain 100/177 = 56 % e 152/268 = 57 %.
- **Confronti a coppie.** Sugli stessi 60 episodi della v1.4, test dei segni esatto a due code sui discordanti, con i
  conteggi sempre riportati.
- **Ipotesi confermative.** Solo H1 e H2 (repliche della v1.3), significative con α = 0,05 dopo Holm su 2 test. Le
  altre sono **esplorative**: conteggi e soglie, senza parlare di conferma statistica.
- **Confermata / smentita / non conclusiva** come nella v1.3: per le esplorative, confermata se il valore cade
  nell'intervallo o supera la soglia dichiarata, smentita se cade dove indicato, non conclusiva altrimenti.
- **Esito sfavorevole.** Si riporta come tale, senza riformularlo a posteriori.
- **Run fermata.** Se la run si ferma (POST incerto, `model unreachable`, tetto), non ci sono risultati da leggere: si
  riporta l'interruzione.

## Ipotesi confermative (repliche)

**H1. La struttura batte il modello da solo.** In main, S0 di `guards` e S0 di `chain` hanno più successi dello S0
di `direct` (B0). Base v1.3: 50 contro 28, discordanti 23 a 1.

**H2. La costruzione guidata dal verificatore batte quella ingenua.** Lo stato finale di main ha più successi di
quello di A_greedy per ogni braccio (Global, R4-P0, R5-P1) e condizione (guards, chain), di almeno 20 episodi su 60.
Base v1.3: differenza minima 28. Soglia abbassata a 20 perché le mosse nuove possono far salire A_greedy R4/R5.

## Ipotesi esplorative sulle mosse nuove

**H3. R4/R5 salvano chiaramente di più su A_greedy.**
- guards: quota di salvataggio ≥ 10 % per R4-P0 e per R5-P1 (v1.3: 0 %, 0/53);
- chain: quota ≥ 15 % per R4-P0 e per R5-P1 (v1.3: 7,5 %, 4/53).
- **Confermata** se tutte e quattro le soglie sono raggiunte. **Smentita** se in guards la quota resta 0 % per
  entrambi i bracci oppure se in chain non supera il 7,5 % per entrambi. **Non conclusiva** altrimenti.

**H4. I tentativi invariati crollano.** In A_greedy, per ogni condizione e braccio R4/R5, la quota di tentativi
invariati è al più metà di quella della v1.3: guards ≤ 34 %, chain ≤ 28 %.
- **Confermata** se vale in tutti e quattro i casi; **smentita** se in nessuno scende sotto il 50 % (guards) o il
  45 % (chain); non conclusiva altrimenti. Base offline sui 40 di sviluppo con lo stand-in casuale: A_greedy guards
  R4-P0 da 107 a 16 con F1 (meccanica, non un risultato).

**H5. Con chain gli scambi si applicano meno che con guards.** In A_greedy, per R4-P0 e R5-P1, gli scambi applicati
per tentativo sono meno con `chain` che con `guards`. Motivo: con chain la chiusura invalidata contiene di solito già
il partner o altre decisioni, quindi lo scambio non scatta o si salta (`decision_downstream_of_partner`). Nella prova
offline con lo stand-in oracle: guards 44 e 33 scambi applicati, chain 0. Gli scambi saltati si riportano per motivo.

**H6. Global resta uguale o migliore di R4/R5.** In A_greedy (guards e chain) e in main, il numero di salvati di
Global è ≥ quello di R4-P0 e di R5-P1 sugli stessi S0. Smentita se R4-P0 o R5-P1 salvano più di Global in una cella
con differenza a coppie significativa (p < 0,05, senza correzione, esplorativo). Si riportano anche le chiamate di
riparazione per braccio: nella v1.3 R4/R5 ne spendevano circa sei volte Global.

## Ipotesi esplorative ereditate dalla v1.3

**H7. In main la riparazione ha poco margine.** Al più 3 salvati per braccio e condizione.

**H8. S_search fa da tetto.** S_search ≥ 58/60 `kernel_pass`; exact match ≤ `kernel_pass`.

**H9. Il verificatore è d'accordo con l'evaluator ufficiale.** Nessun piano con exact match senza `kernel_pass`.
Ogni piano con `kernel_pass` ed exact match 0 si controlla a mano sul prompt. Un solo errore del kernel la smentisce.

**H10. chain contro guards.** Su main e S_search differenza al più di 2 episodi per braccio; su A_greedy R4/R5
`chain` ≥ `guards` nei conteggi (le chiusure più larghe di chain danno più libertà anche con F2).

**H11. La run è pulita.** `replay_identical: true`, nessun POST incerto, nessun arresto `model unreachable`,
chiamate sotto il tetto di 20.000. Stima: 4.000–7.000 chiamate, 3–4,5 ore compreso il replay finale.

## Descrittivo, senza soglia

- Escalation per suffisso: quante volte scatta, per variante, condizione e braccio, e da che posizione parte
  (`suffix_from:<passo>` in rapporto al numero di tappe).
- Scambi saltati per motivo; chiamate di riparazione per episodio; motivi di stop di R4/R5.
- Tabella affiancata v1.3 / v1.4 per variante, condizione e braccio, con la nota che i campioni sono diversi.

## Cosa direbbe ciascun esito per la tesi

- **H3 e H4 confermate.** Il blocco della v1.3 era il vincolo di unicità sulle singole celle: con scambio ed
  escalation la riparazione selettiva torna a funzionare su un dominio a permutazione, senza codice specifico.
- **H4 confermata e H3 no.** Le mosse sbloccano i tentativi, ma i nuovi tentativi non bastano a chiudere i FAIL:
  il limite è la qualità delle proposte del modello o il budget, non la meccanica.
- **H6 confermata.** Su Trip la riscrittura completa (Global) resta la riparazione più efficace; il campo della
  riparazione selettiva resta delimitato agli errori locali.
- **H6 smentita a favore di R4/R5.** Risultato più forte del previsto, da replicare.

Limiti: 60 record, un solo modello, confronto con la v1.3 tra campioni diversi. È un risultato su piccola scala,
non una stima sul benchmark intero.
