"""Observatory palettes with a persistent override and live system appearance."""

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


NIGHT = "#151c1e"
NIGHT_TEXT = "#f4f0dd"
NIGHT_MUTED = "#bdc7c2"
NIGHT_RULE = "#495855"
SIGNAL = "#f0c68b"

COLORS = {
    "dark": dict(
        window="#1b2324",
        surface="#222c2d",
        base="#162022",
        text=NIGHT_TEXT,
        muted=NIGHT_MUTED,
        border=NIGHT_RULE,
        button="#293536",
        hover="#354745",
        selected="#344543",
        primary=SIGNAL,
        primary_hover="#ffe0ad",
        primary_text="#272019",
        accent=SIGNAL,
        disabled="#a0aaa5",
    ),
    "light": dict(
        window="#f5f2e9",
        surface="#faf7ef",
        base="#fffcf5",
        text="#202725",
        muted="#515b55",
        border="#c3beb1",
        button="#eae3d6",
        hover="#ddd4c4",
        selected="#e8d9c7",
        primary=NIGHT,
        primary_hover="#394747",
        primary_text=NIGHT_TEXT,
        accent="#8d3927",
        disabled="#6e7167",
    ),
}

def stylesheet(c):
    return f"""QWidget {{ background: {c["surface"]}; color: {c["text"]}; font-size: 13px; }}
QMainWindow, QStackedWidget {{ background: {c["window"]}; }}
QLabel[secondary="true"] {{ color: {c["muted"]}; }}
QLabel#pageTitle {{ font-family: Georgia, "Times New Roman", serif; font-size: 34px; }}
QWidget#navigation {{ background: {NIGHT}; border-right: 1px solid {NIGHT_RULE}; }}
QWidget#navigation QLabel {{ background: transparent; color: {NIGHT_MUTED}; }}
QWidget#navigation QLabel#brandName {{ color: {NIGHT_TEXT}; font-family: Georgia, "Times New Roman", serif; font-size: 21px; }}
QGroupBox {{ border: 1px solid {c["border"]}; border-radius: 0; margin-top: 14px; padding: 15px 10px 10px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 5px; }}
QPushButton {{ background: {c["button"]}; border: 1px solid {c["border"]}; padding: 9px 13px; border-radius: 0; }}
QPushButton:hover {{ background: {c["hover"]}; }}
QPushButton:disabled {{ color: {c["disabled"]}; background: {c["button"]}; }}
QPushButton[primary="true"] {{ background: {c["primary"]}; color: {c["primary_text"]}; border-color: {c["primary"]}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {c["primary_hover"]}; }}
QPushButton[primary="true"]:disabled {{ background: {c["button"]}; color: {c["disabled"]}; border-color: {c["border"]}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{ background: {c["base"]}; border: 1px solid {c["border"]}; border-radius: 0; padding: 6px; selection-background-color: {c["selected"]}; selection-color: {c["text"]}; }}
QComboBox::drop-down {{ width: 22px; border: 0; }}
QComboBox QAbstractItemView {{ background: {c["base"]}; selection-background-color: {c["selected"]}; selection-color: {c["text"]}; }}
QListWidget#workspaceNavigation {{ background: {NIGHT}; border: 0; font-size: 14px; }}
QListWidget#workspaceNavigation::item {{ color: {NIGHT_MUTED}; padding: 12px 9px; border-left: 2px solid transparent; }}
QListWidget#workspaceNavigation::item:hover {{ background: #223031; color: {NIGHT_TEXT}; }}
QListWidget#workspaceNavigation::item:selected {{ background: #273536; border-left-color: {SIGNAL}; color: {SIGNAL}; }}
QListWidget#workspaceNavigation::item:focus {{ border-bottom: 1px solid {NIGHT_RULE}; }}
QComboBox#appearanceMode {{ background: #222c2d; color: {NIGHT_TEXT}; border-color: {NIGHT_RULE}; }}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {c["accent"]}; }}
QComboBox#appearanceMode:focus {{ border-color: {SIGNAL}; }}
QProgressBar {{ border: 1px solid {c["border"]}; border-radius: 0; text-align: center; height: 19px; }}
QProgressBar::chunk {{ background: {c["accent"]}; }}
QScrollArea, QGraphicsView, QTableWidget {{ border: 1px solid {c["border"]}; border-radius: 0; }}
QScrollBar:vertical {{ background: {c["window"]}; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: {c["window"]}; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {c["border"]}; border-radius: 0; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {c["muted"]}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QHeaderView::section {{ background: {c["button"]}; border: 0; padding: 8px; }}
QCheckBox {{ spacing: 8px; }}
QSlider::groove:horizontal {{ height: 4px; background: {c["border"]}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c["accent"]}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {c["text"]}; width: 14px; margin: -5px 0; border-radius: 6px; }}
QSlider::handle:horizontal:disabled {{ background: {c["disabled"]}; }}
QTextBrowser {{ background: {c["surface"]}; padding: 12px; border: 0; }}
QStatusBar {{ background: {c["window"]}; color: {c["muted"]}; border-top: 1px solid {c["border"]}; }}
QToolTip {{ background: {c["base"]}; color: {c["text"]}; border: 1px solid {c["border"]}; }}
"""


class ThemeController(QObject):
    changed = Signal(str)

    def __init__(self, window, settings, hints=None):
        super().__init__(window)
        self.window, self.settings = window, settings
        self.mode = settings.value("appearance", "system")
        if self.mode not in ("system", "light", "dark"):
            self.mode = "system"
        self.hints = hints if hints is not None else QApplication.instance().styleHints()
        self.hints.colorSchemeChanged.connect(self.system_changed)
        self.apply()

    @property
    def effective_mode(self):
        if self.mode != "system":
            return self.mode
        return "dark" if self.hints.colorScheme() == Qt.ColorScheme.Dark else "light"

    def set_mode(self, mode):
        if mode not in ("system", "light", "dark"):
            raise ValueError("Choose System, Light, or Dark appearance.")
        self.mode = mode
        self.settings.setValue("appearance", mode)
        self.apply()

    def system_changed(self, *_):
        if self.mode == "system":
            self.apply()

    def apply(self):
        c = COLORS[self.effective_mode]
        palette = QPalette()
        roles = {
            "Window": "window",
            "WindowText": "text",
            "Base": "base",
            "AlternateBase": "window",
            "Text": "text",
            "Button": "button",
            "ButtonText": "text",
            "ToolTipBase": "base",
            "ToolTipText": "text",
            "PlaceholderText": "muted",
            "Highlight": "selected",
            "HighlightedText": "text",
            "Accent": "accent",
            "Link": "accent",
            "LinkVisited": "muted",
        }
        for role, color in roles.items():
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(c[color]))
        for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
            palette.setColor(QPalette.Disabled, role, QColor(c["disabled"]))
        QApplication.instance().setPalette(palette)
        self.window.setPalette(palette)
        self.window.setStyleSheet(stylesheet(c))
        self.changed.emit(self.mode)
