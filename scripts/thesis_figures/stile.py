"""Shared style of the thesis figures: fonts from pdflatex, sizes of the UniRoma3 template, colours and names.

Every thesis figure script imports this module, so a change here (a colour, a name) reaches all figures.
Colours follow the entity, never the position in a chart:
    RBC (code R5, R5-P1)    blue      selective repair by benefit/cost
    RB  (code R4, R4-P0)    aqua      selective repair by benefit only
    RG  (code R0, Global)   orange    global repair
    construction only       yellow    GC, GM, construction without repair
    LLM alone (B0)          grey      the baseline
    deterministic search    magenta   S_search (the model only extracts the constraints)
Names: GI/GC/GM/GV for the plan graph, RS/RV/RB/RBC/RG for repair, 'LLM da solo' for the baseline.
"""
from pathlib import Path

import matplotlib
matplotlib.use('pgf')
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FIG_DIR = ROOT / 'tesi/figure/grafici'
TEXT_WIDTH_IN = 15 / 2.54   # \textwidth of TesiDiaUniroma3: A4 with margins 3.5 cm and 2.5 cm

INK, MUTED, GRID, PALE = '#1a1a1a', '#55534f', '#dcdad5', '#c9c7c1'
RBC, RB, RG = '#2a78d6', '#1baf7a', '#eb6834'
COSTRUZIONE, B0, RICERCA = '#eda100', '#8a8883', '#e87ba4'
# status colours, only for outcomes (valid / failed), always with a legend
VALIDO, SOLO_HARD, COMMONSENSE = '#0ca30c', '#fab219', '#d03b3b'

# thesis names; the code names stay in the data and in the correspondence table of appendix A
LLM_SOLO = 'LLM da solo'
GRAFO = {'D-fixed': 'GI', 'D-chain': 'GC', 'D-auto': 'GM', 'guards': 'GV', 'chain': 'GC'}
RIPARAZIONE = {'R1': 'RS', 'R2': 'RV', 'R4': 'RB', 'R5': 'RBC', 'global': 'RG', 'globale': 'RG',
               'R4-P0': 'RB', 'R5-P1': 'RBC', 'Global': 'RG'}
COSTRUZIONE_TRIP = {'main': 'costruzione con backtracking', 'A_greedy': 'costruzione greedy',
                    'S_search': 'ricerca deterministica'}
RUN = {'v1.1': 'run pilota', 'v1.3': 'run principale', 'v1.4': 'replica'}
NOMI = dict(RIPARAZIONE, B0=LLM_SOLO, **COSTRUZIONE_TRIP)

# (name in the code, name in the thesis, meaning): the correspondence table of appendix A
CORRISPONDENZA = [
    ('B0', LLM_SOLO, 'il modello scrive il piano in una sola risposta, con il prompt ufficiale'),
    ('D-fixed', 'GI', 'grafo a giorni indipendenti: nessun arco fra un giorno e l\'altro'),
    ('D-chain, chain', 'GC', 'grafo a catena: ogni giorno dipende dal precedente'),
    ('D-auto', 'GM', 'grafo scelto dal modello'),
    ('guards', 'GV', 'grafo costruito dai vincoli del problema (Trip)'),
    ('-nc', 'senza contesto', 'i nodi non vedono le decisioni dei nodi da cui dipendono'),
    ('S0, initial', 'senza riparazione', 'il piano prodotto dalla costruzione, così com\'è'),
    ('R1', 'RS', 'riparazione selettiva dei nodi dove compare la violazione (sintomi)'),
    ('R2', 'RV', 'riparazione selettiva del vicinato: i nodi a un arco di distanza dai sintomi'),
    ('R4, R4-P0', 'RB', 'riparazione selettiva in ordine di beneficio atteso'),
    ('R5, R5-P1', 'RBC', 'riparazione selettiva in ordine di beneficio/costo'),
    ('R0, global, Global', 'RG', 'riparazione globale: il modello riscrive tutto il piano'),
    ('main', COSTRUZIONE_TRIP['main'], 'candidati vincolanti e backtracking guidato dal verificatore (Trip)'),
    ('A_greedy', COSTRUZIONE_TRIP['A_greedy'], 'la stessa costruzione senza tornare indietro (Trip)'),
    ('S_search', COSTRUZIONE_TRIP['S_search'], 'il modello estrae i vincoli, un algoritmo trova la soluzione (Trip)'),
    ('v1.1', RUN['v1.1'], '30 record di Trip, prima prova preregistrata'),
    ('v1.3', RUN['v1.3'], '60 record nuovi di Trip, ipotesi fissate prima del lancio'),
    ('v1.4', RUN['v1.4'], 'altri 60 record nuovi di Trip, stessa configurazione'),
]


def nome_tp(key):
    """TravelPlanner configuration in thesis words: 'D-chain-R5' -> 'GC + RBC', 'D-fixed-nc-initial' -> 'GI senza contesto'."""
    if key.startswith('B0'):
        return LLM_SOLO
    for code, g in GRAFO.items():
        if key.startswith(code + '-'):
            rest = key[len(code) + 1:]
            nc = rest.startswith('nc-')
            rest = rest[3:] if nc else rest
            base = g + (' senza contesto' if nc else '')
            return base if rest == 'initial' else f'{base} + {RIPARAZIONE[rest]}'
    raise KeyError(key)


def nome_trip(cfg):
    """Trip configuration 'construction/graph/repair' in thesis words; the graph is named only when it is GC."""
    cons, graph, rep = cfg.split('/')
    base = LLM_SOLO if graph == 'direct' else COSTRUZIONE_TRIP[cons] + (', GC' if graph == 'chain' else '')
    return base if rep == 'S0' else f'{base} + {RIPARAZIONE[rep]}'


def setup():
    plt.rcParams.update({
        'pgf.texsystem': 'pdflatex', 'pgf.rcfonts': False, 'font.family': 'serif',
        'pgf.preamble': r'\usepackage[utf8]{inputenc}\usepackage[T1]{fontenc}',
        'font.size': 9, 'axes.labelsize': 9, 'xtick.labelsize': 8.5, 'ytick.labelsize': 8.5,
        'legend.fontsize': 8.5, 'axes.edgecolor': MUTED, 'axes.labelcolor': INK,
        'xtick.color': MUTED, 'ytick.color': MUTED, 'axes.linewidth': 0.6,
        'xtick.major.width': 0.6, 'ytick.major.width': 0.6, 'legend.frameon': False})


def assi(ax, griglia='y'):
    """Recessive axes: no top/right spines, light grid behind the data."""
    ax.spines[['top', 'right']].set_visible(False)
    if griglia:
        ax.grid(axis=griglia, color=GRID, linewidth=0.5)
    ax.set_axisbelow(True)


def etichetta(ax, testo, x=0.0, y=1.02):
    """Panel label above the axes, e.g. '(a) TravelPlanner, Qwen'. The caption carries the title."""
    ax.text(x, y, testo, transform=ax.transAxes, ha='left', va='bottom', fontsize=8.5, color=INK)


def salva(fig, nome):
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    out = FIG_DIR / nome
    fig.savefig(out, metadata={'Creator': None, 'Producer': None, 'CreationDate': None})
    plt.close(fig)
    print(out.relative_to(ROOT))
    return out


def pct(x):
    """Percent sign for text that goes through LaTeX."""
    return f'{x:.0f}\\%'
