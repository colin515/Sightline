"""Sightline's shared desktop colors and Qt controls."""

from string import Template

BASE = "#18181A"
PANEL = "#1C1C1F"
INPUT = "#101012"
INK = "#F2F4F8"
MUTED = "#B4B4BB"
ACCENTS = {"guide": "#60A5FA", "dry_run": "#F59E0B", "drive": "#34D399", "background": "#BDA9F8"}
ALERT = "#F87171"
SANS = ["Inter", "Segoe UI", "Liberation Sans"]
MONO = "Consolas", "DejaVu Sans Mono", "monospace"

STYLE = Template("""
QDialog, QMenu { background: $base; }
QWidget { color: $ink; font: 14px $sans, "DejaVu Sans"; }
QLabel { background: transparent; }
QLabel#title { font-size: 23px; font-weight: 600; }
QLabel#hint, QLabel[state] { color: $muted; }
QLabel#mono, QLineEdit#mono, QKeySequenceEdit QLineEdit {
 font-family: $mono; font-size: 13px; }
QFrame#metadata { background: #212124; border: 1px solid $edge; border-radius: 14px; }
QLabel#dot { color: $green; font-size: 12px; }
QLabel#dot[state="missing"] { color: $amber; }
QLineEdit, QComboBox, QTextEdit, QAbstractItemView {
 background: #232326; border: 1px solid $edge; border-radius: 11px; padding: 11px 14px;
 selection-background-color: #294867; }
QTabWidget::pane { border: none; }
QFrame#rail { background: #111113; border-right: 1px solid $edge; }
QLabel#brand { font-size: 18px; font-weight: 600; }
QLabel#section { color: $muted; font-size: 13px; }
QLabel#subtitle { color: $muted; font-size: 14px; padding-bottom: 10px; }
QPushButton { background: transparent; padding: 9px 18px; border-radius: 18px; border: 1px solid $hover; }
QPushButton#nav { text-align: left; border: 1px solid transparent; color: $muted; padding: 11px 12px; border-radius: 11px; }
QPushButton#nav:checked { color: $ink; background: #29292C; }
QPushButton#nav:focus { border-color: $hover; }
QPushButton#nav:hover { background: #232326; color: $ink; }
QPushButton#quiet { border-color: transparent; color: $muted; }
QPushButton#quiet:hover { color: $ink; }
QTextEdit#checks { background: transparent; border: none; padding: 0; }
QPushButton:hover, QMenu::item:selected { background: #303033; border-color: $hover; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QLineEdit:hover, QComboBox:hover {
 border-color: $hover; }
QPushButton#primary { background: $blue; color: $input; min-width: 54px; font-weight: 600; }
QPushButton#primary:hover { background: #80B7FB; }
QProgressBar { background: #282D35; border: none; border-radius: 2px; max-height: 2px; }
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
    sans=", ".join(f'"{name}"' for name in SANS),
    mono=", ".join(f'"{name}"' for name in MONO),
    blue=ACCENTS["guide"],
    green=ACCENTS["drive"],
    amber=ACCENTS["dry_run"],
    edge="rgba(255,255,255,0.08)",
    hover="rgba(255,255,255,0.16)",
)
