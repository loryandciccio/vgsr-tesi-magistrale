#!/bin/sh
# Compila tesi/main.tex in una cartella di build fuori dal sorgente, come farebbe Overleaf (pdfLaTeX + BibTeX).
# Uso: sh scripts/thesis_figures/compila_tesi.sh   ->  build/tesi/main.pdf (build/ è ignorata da Git)
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT="$ROOT/build/tesi"
mkdir -p "$OUT"
# I pacchetti mancanti nell'installazione di base (csvsimple, algorithm2e, footmisc, cm-super, ...)
# sono installati con: tlmgr --usermode install <pacchetto>. Overleaf li ha già.
export TEXINPUTS="$ROOT/tesi//:"
export BIBINPUTS="$ROOT/tesi:"
cd "$ROOT/tesi"
pdflatex -interaction=nonstopmode -halt-on-error -output-directory "$OUT" main.tex >/dev/null || { grep -n '^!' -A3 "$OUT/main.log"; exit 1; }
if grep -q '\\citation' "$OUT/main.aux"; then (cd "$OUT" && bibtex main >/dev/null) || true; fi
pdflatex -interaction=nonstopmode -halt-on-error -output-directory "$OUT" main.tex >/dev/null
pdflatex -interaction=nonstopmode -halt-on-error -output-directory "$OUT" main.tex >/dev/null
echo "pagine: $(python3 -I -c "import fitz,sys;print(fitz.open(sys.argv[1]).page_count)" "$OUT/main.pdf" 2>/dev/null)"
grep -E "Overfull|undefined|Citation .* undefined|multiply defined" "$OUT/main.log" | sort | uniq -c || echo "nessun overfull, riferimento o citazione mancante"
