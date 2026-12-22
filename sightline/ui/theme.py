"""Sightline's shared desktop colors and Qt controls."""

ACCENTS = {"guide": "#70CCFF", "dry_run": "#FFBF59", "drive": "#54E1BE", "background": "#C1A7FF"}
ALERT = "#FF8087"
INK = "#F5F8FD"
MUTED = "#B6C4D6"
PANEL = "#192331"

STYLE = """
QDialog, QMenu { background: #101721; color: #F5F8FD; }
QWidget { color: #F5F8FD; font: 14px "Segoe UI Variable", "Segoe UI", "DejaVu Sans"; }
QLabel { background: transparent; }
QLabel#title { font-size: 24px; font-weight: 600; }
QLabel#hint { color: #B6C4D6; }
QLabel#badge { min-height: 21px; padding: 8px; color: #90DEFF; background: #142F42; border-radius: 6px; }
QLineEdit, QComboBox, QTextEdit, QAbstractItemView, QKeySequenceEdit {
 background: #101721; border: 1px solid #435369; border-radius: 6px; padding: 8px;
 selection-background-color: #29587C; }
QTabWidget::pane { border: 1px solid #344153; border-radius: 10px; background: #192331; }
QTabBar::tab { color: #B6C4D6; padding: 12px 14px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #90DEFF; border-bottom-color: #70CCFF; }
QPushButton { background: #253348; padding: 9px 15px; border-radius: 6px; border: 1px solid #435369; }
QPushButton:hover, QMenu::item:selected { background: #335173; }
QPushButton:default { background: #90DEFF; color: #101721; border-color: #90DEFF; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border-color: #70CCFF; }
QProgressBar { background: #253348; border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #54E1BE; border-radius: 3px; }
QScrollBar:vertical { width: 10px; background: #101721; }
QScrollBar::handle:vertical { background: #52657F; border-radius: 5px; min-height: 22px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""
