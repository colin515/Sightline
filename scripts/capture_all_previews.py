"""QT_QPA_PLATFORM=offscreen python -m scripts.capture_all_previews after scripts.verify."""

import json
import platform
from pathlib import Path
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton

from sightline import __version__
from sightline.brain.capture import CoordinateMapper
from sightline.config import SightlineConfig
from sightline.models import MonitorInfo, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.ui.doctor import DiagnosticCheck, DoctorReport
from sightline.ui.theme import ACCENTS, ALERT, BASE, INK, MONO, MUTED, PANEL, SANS
from sightline.ui.tray import OnboardingDoctorDialog, SettingsDialog

app = QApplication([])
out = Path("docs/previews")
out.mkdir(exist_ok=True, parents=True)
logs = Path("docs/verification")
checks = {}
names = [
    "guide_mode_crowded",
    "dry_run_preview",
    "drive_mode_active",
    "safety_confirm_modal",
    "settings_model_vram",
    "settings_voice_hotkeys",
    "onboarding_doctor",
    "dpi_scaling_matrix",
    "collision_stress_test",
    "test_results_dashboard",
]


def canvas(w, h):
    im = QImage(w, h, QImage.Format.Format_RGB32)
    im.fill(QColor(BASE))
    return im


def save(n, im):
    path = out / f"{n:02}_{names[n - 1]}_glass.png"
    assert im.save(str(path))
    loaded = QImage(str(path))
    assert loaded.size() == im.size()
    colors = {loaded.pixel(x, y) for x in range(0, im.width(), 11) for y in range(0, im.height(), 11)}
    assert len(colors) > 12
    checks[path.name] = [im.width(), im.height(), len(colors)]


def label(p, x, y, t, size=15, color=INK, bold=False, mono=False):
    f = QFont(list(MONO)) if mono else QFont(SANS)
    f.setPixelSize(size)
    f.setBold(bold)
    p.setFont(f)
    p.setPen(QColor(color))
    p.drawText(x, y, t)


def panel(p, r, color=PANEL, radius=10):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRect(r.x, r.y, r.width, r.height), radius, radius)


def lum(c):
    def linear(x):
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4

    return sum(
        a * linear(b) for a, b in zip((0.2126, 0.7152, 0.0722), QColor(c).getRgbF()[:3], strict=True)
    )


ratios = [(lum(c) + 0.05) / (lum(PANEL) + 0.05) for c in (INK, MUTED, ALERT, *ACCENTS.values())]
assert min(ratios) >= 6
checks["min_theme_text_contrast"] = round(min(ratios), 2)


def send(w, event, **data):
    w.apply_ipc_message({"type": "overlay." + event, "data": data}, now=1.0)


def verify(w, targets, key):
    cards = []
    fm = QFontMetrics(QFont(SANS, 11))
    for item in w.active_items:
        r = item.placed_card_rect
        if not r:
            continue
        assert (
            0 <= r.x < r.right <= w._virtual_rect.width and 0 <= r.y < r.bottom <= w._virtual_rect.height
        )
        assert not any(r.intersects(t) for t in cards + targets + [w._pill_stop_rect]), (r, targets)
        b = fm.boundingRect(QRect(0, 0, r.width - 24, 600), Qt.TextFlag.TextWordWrap, item.text)
        assert b.width() <= r.width - 24 and b.height() <= r.height - 12
        cards.append(r)
    if w.confirmation_modal:
        modal = w.confirmation_modal
        assert not modal.approve_rect.intersects(modal.deny_rect)
        for btn in (modal.approve_rect, modal.deny_rect):
            assert modal.card_rect.contains(btn.x, btn.y) and modal.card_rect.contains(
                btn.right, btn.bottom
            )
        assert not modal.card_rect.intersects(w._pill_stop_rect)
        checks["modal_buttons"] = 2
    checks[key] = {"cards": len(cards), "intersections": 0, "clipped_cards": 0}


def scene(n):
    im = canvas(1440, 900)
    p = QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    w = SightlineOverlayWindow(Rect(0, 0, 1440, 900))
    mode = {1: "guide", 2: "dry_run", 3: "drive", 4: "drive", 9: "guide"}[n]
    accent = ACCENTS[mode]
    send(
        w,
        "status",
        mode=mode,
        state="guide" if mode == "guide" else "acting",
        text={
            1: "Explore files",
            2: "Preview only",
            3: "Opening the project",
            4: "Review action",
            9: "12 controls",
        }[n],
    )
    # A quiet desktop file list leaves space for the actual overlay and its controls.
    paper, ink, secondary, rule = "#242426", "#FAFAFA", "#D5D5DA", "#414145"
    p.fillRect(im.rect(), QColor(paper))
    p.fillRect(0, 0, 252, 900, QColor("#19191B"))
    p.fillRect(251, 0, 1, 900, QColor(rule))
    panel(p, Rect(30, 31, 34, 34), ink, 10)
    label(p, 39, 55, "N", 21, paper, True)
    label(p, 76, 55, "Northwind", 20, ink, True)
    label(p, 36, 136, "Workspace", 15, secondary, True)
    for i, t in enumerate(["Overview", "Projects", "Shared", "Favorites", "Archive"]):
        y = 183 + 52 * i
        if i == 1:
            panel(p, Rect(20, y - 29, 211, 46), "#333336", 12)
        label(p, 71, y, t, 17, ink, i == 1)
        p.setPen(QPen(QColor(secondary), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        x = 37
        if i == 0:
            for dx in (0, 10):
                for dy in (0, 10):
                    p.drawRoundedRect(x + dx, y - 14 + dy, 7, 7, 2, 2)
        elif i == 1:
            p.drawRoundedRect(x, y - 11, 19, 13, 3, 3)
            p.drawLine(x + 2, y - 14, x + 8, y - 14)
        elif i == 2:
            p.drawEllipse(x + 5, y - 15, 8, 8)
            p.drawArc(x, y - 3, 18, 12, 0, 180 * 16)
        elif i == 3:
            label(p, 35, y + 1, "☆", 23, secondary)
        else:
            p.drawRoundedRect(x, y - 13, 18, 15, 2, 2)
            p.drawLine(x, y - 9, x + 18, y - 9)
            p.drawLine(x + 7, y - 5, x + 11, y - 5)
    label(p, 36, 841, "Local files", 15, secondary)
    label(p, 326, 58, "Projects    /    Design", 16, secondary)
    label(p, 326, 167, "Design", 36, ink, True)
    label(p, 327, 203, "7 files", 16, secondary)
    search = Rect(906, 135, 298, 46)
    panel(p, search, "#343437", 23)
    p.setPen(QPen(QColor(secondary), 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(925, 150, 13, 13)
    p.drawLine(936, 161, 941, 166)
    label(p, 954, 164, "Search files", 16, secondary)
    panel(p, Rect(1220, 135, 140, 46), ink, 23)
    label(p, 1246, 164, "+   New file", 17, paper)
    for x, t in [(332, "Name"), (870, "Owner"), (1080, "Modified")]:
        label(p, x, 281, t, 15, secondary)
    rows = [
        "Project brief",
        "Research notes",
        "Wireframes",
        "Design system",
        "Prototype",
        "Review notes",
        "Launch checklist",
    ]
    targets = []
    for i, t in enumerate(rows):
        y = 302 + 73 * i
        p.fillRect(324, y, 1036, 1, QColor(rule))
        p.setPen(QPen(QColor(secondary), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(335, y + 25, 18, 22, 3, 3)
        for offset, length in ((32, 9), (37, 9), (42, 5)):
            p.drawLine(340, y + offset, 340 + length, y + offset)
        label(p, 369, y + 42, t, 17, ink)
        label(p, 870, y + 42, ["Alex", "Jordan", "Morgan"][i % 3], 16, secondary)
        label(p, 1080, y + 42, ["Today", "Yesterday", "Monday"][i % 3], 16, secondary)
        label(p, 1332, y + 42, "•••", 14, secondary)
    if n == 1:
        targets = [Rect(318, 316 + i * 73, 258, 44) for i in range(7)]
        notes = [
            "Read the scope",
            "Check findings",
            "Compare layouts",
            "Review tokens",
            "Try the flow",
            "Resolve comments",
            "Confirm readiness",
        ]
    elif n == 9:
        panel(p, Rect(294, 242, 1092, 588), paper, 0)
        label(p, 338, 292, "Quick actions", 21, ink, True)
        targets = [Rect(594 + i % 2 * 280, 338 + i // 2 * 76, 200, 44) for i in range(12)]
        notes = [
            "Create a copy",
            "Update title",
            "Send a link",
            "Save offline",
            "Open details",
            "Move to folder",
            "See revisions",
            "Add a note",
            "Pin to top",
            "Export file",
            "View access",
            "Close panel",
        ]
        for r, t in zip(
            targets,
            [
                "Duplicate",
                "Rename",
                "Share",
                "Download",
                "Inspect",
                "Move",
                "History",
                "Comment",
                "Pin",
                "Export",
                "Permissions",
                "Close",
            ],
            strict=True,
        ):
            panel(p, r, "#303033")
            label(p, r.x + 20, r.y + 28, t, 16, ink)
    if n in (1, 9):
        for i, (r, note) in enumerate(zip(targets, notes, strict=True)):
            send(w, "draw", kind="highlight", rect=r.to_dict(), color=accent)
            send(
                w,
                "draw",
                kind="callout",
                target_rect=r.to_dict(),
                x=r.right if n == 1 or i % 2 else r.x,
                y=r.center_y,
                text=f"{i + 1:02}   {note}",
                color=accent,
            )
    elif n in (2, 3):
        r = search if n == 2 else Rect(318, 316, 258, 44)
        targets = [r]
        send(
            w,
            "draw",
            kind="highlight",
            rect=r.to_dict(),
            text="Click, then type “Zürich”" if n == 2 else "Open project brief",
            color=accent,
            dashed=n == 2,
        )
    else:
        send(
            w,
            "confirm",
            title="Delete project brief?",
            action_summary="Delete Project brief from Design.",
            reason="This will remove the shared file for everyone.",
        )
    w.render_to_image(now=1.7)
    w.render_overlay(p, now=1.7)
    p.end()
    verify(w, targets, str(n))
    save(n, im)
    w.close()


for n in (1, 2, 3, 4, 9):
    scene(n)
cfg = SightlineConfig()
demo = DoctorReport(
    __version__,
    "Preview",
    platform.python_version(),
    [
        DiagnosticCheck("Hardware profile", "ok", "Preview fixture   /   RTX 3060 Ti · 8 GB"),
        DiagnosticCheck("Local Model", "ok", "qwen3.5:9b   ·   Q4_K_M   ·   8 GB profile (estimate)"),
        DiagnosticCheck("Ollama", "ok", "Local endpoint   /   127.0.0.1"),
        DiagnosticCheck("Voice", "ok", "OpenAI Whisper small   ·   CPU"),
        DiagnosticCheck("Display", "ok", "2560 × 1440   /   Per-monitor v2"),
        DiagnosticCheck("Microphone", "warn", "Select an input device before dictation."),
    ],
    "RTX 3060 Ti",
    8192,
)


def check_controls(d, key):
    d.show()
    app.processEvents()
    d.layout().activate()
    rects = []
    for obj in d.findChildren(QCheckBox) + d.findChildren(QPushButton) + d.findChildren(QLineEdit) + d.findChildren(QLabel):
        if obj.isVisible():
            rect = QRect(obj.mapTo(d, obj.rect().topLeft()), obj.size())
            assert d.rect().contains(rect)
            assert not any(other.intersects(rect) for other in rects), (obj.text(), rect)
            rects.append(rect)
            if isinstance(obj, QPushButton):
                assert obj.fontMetrics().horizontalAdvance(obj.text()) < rect.width()
            if isinstance(obj, QLabel):
                required = obj.heightForWidth(rect.width()) if obj.wordWrap() else obj.sizeHint().height()
                assert rect.height() >= required, (obj.text(), rect, required)
                if not obj.wordWrap():
                    assert rect.width() >= obj.sizeHint().width(), (obj.text(), rect)
    checks[key] = {"checked_controls": len(rects), "intersections": 0, "clipped_labels": 0}


def grab(d, n):
    check_controls(d, f"dialog{n}")
    save(n, d.grab().toImage())


with (
    patch("sightline.ui.tray.run_doctor", AsyncMock(return_value=demo)),
    patch(
        "sightline.ui.tray._get_env_with_registry_fallback",
        lambda key: "q4_0" if key.endswith("TYPE") else "1",
    ),
):
    dlg = SettingsDialog(cfg)
    navigation = dlg.findChildren(QPushButton, "nav")
    assert len(navigation) == dlg.tabs.count()
    navigation[1].click()
    assert dlg.tabs.currentIndex() == 1
    dlg.refresh_vram_status()
    grab(dlg, 5)
    navigation[2].click()
    assert dlg.tabs.currentIndex() == 2
    grab(dlg, 6)
    for index in (0, 3, 4):
        navigation[index].click()
        assert dlg.tabs.currentIndex() == index
        check_controls(dlg, dlg.tabs.tabText(index))
    dlg.close()
    doc = OnboardingDoctorDialog(cfg)
    doc.refresh_diagnostics()
    grab(doc, 7)
    doc.close()
im = canvas(2480, 520)
p = QPainter(im)
label(p, 38, 54, "Overlay scaling   /   left display", 26, INK, True)
label(
    p, 38, 90, "Physical origin (−2560, 0)     ·     2560 × 1440     ·     Qt render samples", 17, MUTED
)
for i, scale in enumerate((1, 1.25, 1.5, 2)):
    x = 24 + i * 612
    panel(p, Rect(x, 128, 594, 360))
    label(
        p,
        x + 22,
        171,
        f"{int(scale * 100)}%     /     {int(scale * 96)} DPI",
        19,
        ACCENTS["guide"],
        True,
    )
    monitor = MonitorInfo(1, "Left", Rect(-2560, 0, 2560, 1440), int(96 * scale), int(96 * scale))
    mapper = CoordinateMapper(monitor, 1280, 720)
    px, py = mapper.norm1000_to_physical(500, 500)
    assert (px, py) == (-1280, 720)
    w = SightlineOverlayWindow(monitor.rect)
    target = Rect(px - 50, py - 20, 100, 40)
    send(
        w,
        "draw",
        kind="highlight",
        rect=target.to_dict(),
        text="Guide   ·   Zürich",
        color=ACCENTS["guide"],
    )
    card = w.active_items[0].placed_card_rect
    sample = canvas(582, 253)
    # Center the complete target and its side tag in the physical crop.
    origin = sample.width() / 2 - (card.right - 1330) * scale / 2
    sample.setDevicePixelRatio(scale)
    painter = QPainter(sample)
    painter.translate(origin / scale - 1280, 126 / scale - 720)
    panel(painter, Rect(1230, 700, 100, 40), "#343437")
    label(painter, 1258, 725, "Open", 16)
    w.render_overlay(painter, 1.7)
    painter.end()
    sample.setDevicePixelRatio(1)
    p.drawImage(x + 6, 181, sample)
    assert 0 < 126 + (card.y - 720) * scale < 126 + (card.bottom - 720) * scale < 253
    assert 0 < origin + (card.x - 1280) * scale < origin + (card.right - 1280) * scale < sample.width()
    verify(w, [w._to_local_rect(target)], f"dpi{scale}")
    label(p, x + 22, 464, "Target centre     −1280, 720", 14, MUTED)
    w.close()
p.end()
save(8, im)
r = json.loads((logs / "results.json").read_text())
suite = ElementTree.parse(logs / "junit.xml").getroot()[0].attrib
failed = int(suite["failures"]) + int(suite["errors"])
passed = int(suite["tests"]) - failed - int(suite["skipped"])
cov = float(ElementTree.parse(logs / "coverage.xml").getroot().attrib["line-rate"])
im = canvas(1100, 590)
p = QPainter(im)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
label(p, 48, 66, "Verification", 30, INK, True)
label(
    p,
    48,
    105,
    f"Linux   ·   Qt offscreen   ·   Python {platform.python_version()}   ·   {cov:.1%} line coverage",
    17,
    MUTED,
)
for i, k in enumerate(("pytest", "ruff", "mypy", "router")):
    y = 148 + i * 102
    p.fillRect(48, y, 1004, 1, QColor("#363639"))
    good = not r[k]["exit"] if i < 3 else r[k]["p99_ms"] < 2
    label(p, 70, y + 52, "PASS" if good else "FAIL", 15, ACCENTS["drive"] if good else ALERT, True)
    label(p, 172, y + 52, k.title(), 18, INK, True)
    summary = [
        f"{passed} passed   ·   {failed} failed   ·   {suite['skipped']} skipped",
        (logs / "ruff.txt").read_text().strip(),
        (logs / "mypy.txt").read_text().strip(),
        f"{r['router']['n']:,} matches   ·   p99 under 2 ms target",
    ][i]
    label(p, 336, y + 52, summary, 17, MUTED)
    label(
        p,
        888,
        y + 52,
        f"{r[k]['seconds']:.3f} s" if i < 3 else f"{r[k]['p99_ms']:.4f} ms",
        17,
        INK,
        True,
        mono=True,
    )
p.end()
save(10, im)
(logs / "layout.json").write_text(json.dumps(checks, indent=2))
