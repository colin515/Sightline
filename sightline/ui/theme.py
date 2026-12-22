"""Sightline's shared desktop colors and Qt controls."""

from string import Template

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen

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
QMenu { background: $base; }
QDialog { background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #19314B,stop:0.32 #121F31,stop:0.66 #121624,stop:1 #302748); }
QCheckBox { spacing: 10px; }
QCheckBox::indicator { width: 17px; height: 17px; border: 1px solid rgba(255,255,255,0.42); border-radius: 9px; background: $input; }
QCheckBox::indicator:checked { background: $blue; border: 3px solid #26466A; width: 13px; height: 13px; }
QWidget { color: $ink; font: 14px $sans, "DejaVu Sans"; }
QLabel { background: transparent; }
QLabel#title { font-size: 23px; font-weight: 600; }
QLabel#hint, QLabel[state] { color: $muted; }
QLabel#mono, QLineEdit#mono, QKeySequenceEdit QLineEdit {
 font-family: $mono; font-size: 13px; }
QFrame#metadata { background: $glass; border: 1px solid $hover; border-top-color: rgba(255,255,255,0.32); border-radius: 14px; }
QLabel#dot { color: $green; font-size: 12px; }
QLabel#dot[state="missing"] { color: $amber; }
QLineEdit, QComboBox, QTextEdit, QAbstractItemView {
 background: rgba(6,12,26,0.39); border: 1px solid $hover; border-bottom-color: rgba(255,255,255,0.24); border-radius: 15px; padding: 11px 14px;
 selection-background-color: #294867; }
QTabWidget::pane { border: none; }
QFrame#rail { background: rgba(5,12,25,0.45); border-right: 1px solid $edge; }
QLabel#brand { font-size: 18px; font-weight: 600; }
QLabel#section { color: $muted; font-size: 13px; }
QLabel#subtitle { color: $muted; font-size: 14px; padding-bottom: 10px; }
QPushButton { background: $glass; padding: 9px 18px; border-radius: 18px; border: 1px solid $hover; }
QPushButton#nav { background: transparent; text-align: left; border: 1px solid transparent; color: $muted; padding: 11px 12px; border-radius: 11px; }
QPushButton#nav:checked { color: $ink; background: $glass; border-color: $hover; border-top-color: rgba(255,255,255,0.38); }
QPushButton#nav:focus { border-color: $hover; }
QPushButton#nav:hover { background: #232326; color: $ink; }
QPushButton#quiet { background: transparent; border-color: transparent; color: $muted; }
QPushButton#quiet:hover { color: $ink; }
QTextEdit#checks { background: transparent; border: none; padding: 0; }
QPushButton:hover, QMenu::item:selected { background: #303033; border-color: $hover; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QLineEdit:hover, QComboBox:hover {
 border-color: $hover; }
QPushButton#primary { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #BCEBFF, stop:0.45 #83C7FF, stop:1 #6CA5F9); border-top-color: #E3F7FF; color: $input; min-width: 54px; font-weight: 600; }
QPushButton#primary:hover { background: #80B7FB; }
QProgressBar { background: #282D35; border: none; border-radius: 2px; max-height: 2px; }
QProgressBar::chunk { background: $blue; border-radius: 2px; }
QScrollBar:vertical { width: 10px; background: $input; }
QScrollBar::handle:vertical { background: #454C59; border-radius: 5px; min-height: 22px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
""").substitute(
    glass="qlineargradient(x1:0,y1:0,x2:0.3,y2:1,stop:0 rgba(210,236,255,0.17),stop:0.44 rgba(176,215,255,0.07),stop:1 rgba(186,184,255,0.11))",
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

def paint_glass(painter: QPainter, rect: QRectF, radius: float, *, modal: bool = False) -> None:
    """Draw a translucent lens with a bright rim. No desktop pixels are read back."""
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 4, 14, 48))
    painter.drawRoundedRect(rect.translated(0, 3), radius, radius)
    fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
    alpha = 247 if modal else 226
    fill.setColorAt(0, QColor(46, 66, 90, alpha))
    fill.setColorAt(0.45, QColor(16, 27, 45, alpha))
    fill.setColorAt(1, QColor(39, 36, 62, alpha))
    rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    rim.setColorAt(0, QColor(237, 249, 255, 140))
    rim.setColorAt(0.4, QColor(207, 228, 255, 47))
    rim.setColorAt(1, QColor(185, 200, 255, 83))
    painter.setBrush(fill)
    painter.setPen(QPen(rim, 1))
    painter.drawRoundedRect(rect, radius, radius)
    painter.restore()
