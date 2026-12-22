"""Sightline's shared desktop colors and Qt controls."""

from string import Template

BASE = "#0F1115"
PANEL = "#15181F"
INPUT = "#0B0D11"
INK = "#F2F4F8"
MUTED = "#ADB6C5"
ACCENTS = {"guide": "#60A5FA", "dry_run": "#F59E0B", "drive": "#34D399", "background": "#BDA9F8"}
ALERT = "#F87171"
MONO = "Consolas", "DejaVu Sans Mono", "monospace"

STYLE = Template("""
QDialog, QMenu { background: $base; }
QWidget { color: $ink; font: 14px "Inter", "Segoe UI", "DejaVu Sans"; }
QLabel { background: transparent; }
QLabel#title { font-size: 21px; font-weight: 600; }
QLabel#hint, QLabel[state] { color: $muted; }
QLabel#mono, QLineEdit#mono, QKeySequenceEdit QLineEdit {
 font-family: $mono; font-size: 13px; }
QFrame#metadata { background: $input; border: 1px solid $edge; border-radius: 8px; }
QLabel#dot { color: $green; font-size: 12px; }
QLabel#dot[state="missing"] { color: $amber; }
QLineEdit, QComboBox, QTextEdit, QAbstractItemView {
 background: $input; border: 1px solid $edge; border-radius: 6px; padding: 8px 10px;
 selection-background-color: #294867; }
QTabWidget::pane { border: 1px solid $edge; border-radius: 8px; background: $panel; }
QTabBar::tab { color: $muted; padding: 10px 14px; border-bottom: 2px solid transparent; }
QTabBar::tab:hover { color: $ink; }
QTabBar::tab:selected { color: $ink; border-bottom-color: $blue; }
QPushButton { background: transparent; padding: 8px 16px; border-radius: 6px; border: 1px solid $edge; }
QPushButton:hover, QMenu::item:selected { background: #22262E; border-color: $hover; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QLineEdit:hover, QComboBox:hover {
 border-color: $hover; }
QPushButton#primary { background: $blue; color: $input; font-weight: 600; }
QPushButton#primary:hover { background: #80B7FB; }
QProgressBar { background: #282D35; border: none; border-radius: 2px; max-height: 4px; }
QProgressBar::chunk { background: $blue; border-radius: 2px; }
QScrollBar:vertical { width: 10px; background: $input; }
QScrollBar::handle:vertical { background: #454C59; border-radius: 5px; min-height: 22px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
""").substitute(
    base=BASE,
    panel=PANEL,
    input=INPUT,
    ink=INK,
    muted=MUTED,
    mono=", ".join(f'"{name}"' for name in MONO),
    blue=ACCENTS["guide"],
    green=ACCENTS["drive"],
    amber=ACCENTS["dry_run"],
    edge="rgba(255,255,255,0.08)",
    hover="rgba(255,255,255,0.16)",
)
