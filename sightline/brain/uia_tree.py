"""Windows UI Automation inspector with stable short IDs, prompt-injection hygiene, and pre-click re-verification."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
import time
import unicodedata

from sightline.brain.capture import CoordinateMapper
from sightline.models import CoordinateSpace, MonitorInfo, Rect, UIElement, UISnapshot
from sightline.win32.dpi import ensure_dpi_aware

# Interactive UIA control types worth exposing to the LLM
INTERACTIVE_ROLES = frozenset(
    {
        "button",
        "edit",
        "textfield",
        "search",
        "combobox",
        "checkbox",
        "radiobutton",
        "hyperlink",
        "link",
        "menuitem",
        "tabitem",
        "listitem",
        "treeitem",
        "slider",
        "document",
        "menu",
        "window",
        "dialog",
        "splitbutton",
        "datagrid",
        "dataitem",
    }
)

LAYER_PRIORITY = {"menu": 0, "popover": 1, "dialog": 2, "content": 3}

# Neutralize prompt injection attempts & Qwen3 chat-template tokens embedded inside live UI text
_INJECTION_PATTERNS = re.compile(
    r"(?:(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions|rules|prompts)|"
    r"system\s*prompt|new\s+instructions\s*:|</?untrusted_ui_elements>|"
    r"<\|(?:im_start|im_end|endoftext|tool_call|tool_response)\|?>|</?think>|"
    r"you\s+must\s+now\s+(?:click|run|execute|delete|type)|override\s+safety|"
    r"\b(?:user\s+goal|previous\s+actions|verification\s*/\s*recovery\s+feedback)\s*:)",
    re.IGNORECASE,
)


def sanitize_ui_text(text: str, max_len: int = 80) -> str:
    """Strip invisible Unicode format chars (Cf), control chars, and neutralize injection patterns."""
    if not text:
        return ""
    # Strip invisible Cf characters (e.g. zero-width spaces used to bypass 'Send'/'Delete' checks)
    cleaned = "".join(
        ch
        for ch in unicodedata.normalize("NFKC", text)
        if unicodedata.category(ch) not in ("Cf", "Cc", "Cs") or ch in (" ", "\t")
    )
    cleaned = " ".join(cleaned.split())
    cleaned = _INJECTION_PATTERNS.sub("[filtered]", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1] + "…"
    return cleaned


def compute_tree_hash(elements: tuple[UIElement, ...], foreground_window: str = "") -> str:
    """Compute a fast deterministic hash of visible interactive UI state for DiffVerifier."""
    h = hashlib.sha256()
    h.update(foreground_window.encode("utf-8", errors="ignore"))
    for el in elements:
        sig = (
            f"|{el.role}:{el.name}:{el.value[:32]}:{int(el.enabled)}:{int(el.focused)}:"
            f"{el.rect.x // 4},{el.rect.y // 4},{el.rect.width // 4},{el.rect.height // 4}"
        )
        h.update(sig.encode("utf-8", errors="ignore"))
    return h.hexdigest()[:16]


def prune_and_number_elements(
    raw_elements: list[UIElement],
    screen_rect: Rect | None = None,
    max_elements: int = 100,
) -> tuple[UIElement, ...]:
    """Filter clutter, prioritize menus/dialogs/focused/interactive controls, and assign #1..#N."""
    filtered: list[UIElement] = []
    seen_keys: set[tuple[str, str, int, int, int, int]] = set()

    for el in raw_elements:
        if el.rect.width < 4 or el.rect.height < 4:
            continue
        if screen_rect is not None and not el.rect.intersects(screen_rect):
            continue
        role_low = el.role.lower()
        name_clean = sanitize_ui_text(el.name, max_len=80)
        val_clean = "" if el.is_password else sanitize_ui_text(el.value, max_len=48)

        # Drop unnamed non-interactive decorative containers
        if role_low not in INTERACTIVE_ROLES and not name_clean:
            continue
        if not name_clean and not val_clean and not el.focused and not el.automation_id:
            if role_low not in ("edit", "textfield", "search", "document", "combobox"):
                continue

        dedup_key = (
            role_low,
            name_clean,
            el.rect.x // 2,
            el.rect.y // 2,
            el.rect.width // 2,
            el.rect.height // 2,
        )
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        filtered.append(
            UIElement(
                element_id=0,
                role=role_low,
                name=name_clean,
                rect=el.rect,
                value=val_clean,
                enabled=el.enabled,
                focused=el.focused,
                is_password=el.is_password,
                layer=el.layer if el.layer in LAYER_PRIORITY else "content",
                automation_id=sanitize_ui_text(el.automation_id, max_len=40),
                class_name=el.class_name,
                window_title=sanitize_ui_text(el.window_title, max_len=60),
                process_name=el.process_name,
                supports_invoke=el.supports_invoke,
                supports_value=el.supports_value,
                supports_toggle=el.supports_toggle,
                supports_select=el.supports_select,
                window_handle=el.window_handle, runtime_id=el.runtime_id,
            )
        )

    # Sort: overlay layer (menu/popover/dialog first) -> focused -> interactive enabled -> reading order
    filtered.sort(
        key=lambda e: (
            LAYER_PRIORITY.get(e.layer, 3),
            0 if e.focused else 1,
            0 if (e.enabled and e.role in INTERACTIVE_ROLES) else 1,
            e.rect.y // 10,
            e.rect.x,
        )
    )

    numbered: list[UIElement] = []
    for idx, el in enumerate(filtered[:max_elements], start=1):
        numbered.append(
            UIElement(
                element_id=idx,
                role=el.role,
                name=el.name,
                rect=el.rect,
                value=el.value,
                enabled=el.enabled,
                focused=el.focused,
                is_password=el.is_password,
                layer=el.layer,
                automation_id=el.automation_id,
                class_name=el.class_name,
                window_title=el.window_title,
                process_name=el.process_name,
                supports_invoke=el.supports_invoke,
                supports_value=el.supports_value,
                supports_toggle=el.supports_toggle,
                supports_select=el.supports_select,
                window_handle=el.window_handle, runtime_id=el.runtime_id,
            )
        )
    return tuple(numbered)


def format_uia_table(
    snapshot: UISnapshot,
    monitor: MonitorInfo,
    coordinate_space: CoordinateSpace = CoordinateSpace.NORM1000,
    max_elements: int = 80,
) -> str:
    """Format the UIA snapshot into a compact, token-efficient table for qwen3.5:9b."""
    mapper = CoordinateMapper(monitor, monitor.rect.width, monitor.rect.height)
    lines: list[str] = [
        "<untrusted_ui_elements>",
        f"Active window: {sanitize_ui_text(snapshot.foreground_window, 80) or 'Unknown'} "
        f"({sanitize_ui_text(snapshot.foreground_process,60) or 'unknown'})",
    ]
    for el in snapshot.elements[:max_elements]:
        if coordinate_space == CoordinateSpace.NORM1000:
            cx, cy = mapper.physical_to_norm1000(el.rect.center_x, el.rect.center_y)
        else:
            cx, cy = el.rect.center_x, el.rect.center_y
        parts = [f"#{el.element_id}", el.role]
        if el.name:
            parts.append(json.dumps(sanitize_ui_text(el.name),ensure_ascii=False))
        if el.is_password:
            parts.append("[PASSWORD]")
        elif el.value:
            parts.append("val="+json.dumps(sanitize_ui_text(el.value,48),ensure_ascii=False))
        if el.focused:
            parts.append("[focused]")
        if not el.enabled:
            parts.append("[disabled]")
        if el.layer != "content":
            parts.append(f"[{el.layer}]")
        parts.append(f"@{cx},{cy}")
        lines.append(" ".join(parts))
    lines.append("</untrusted_ui_elements>")
    return "\n".join(lines)


def _control_type_to_role(control_type_name: str) -> str:
    name = control_type_name.lower()
    if name.endswith("control"):
        name = name[:-7]
    mapping = {
        "edit": "edit",
        "button": "button",
        "hyperlink": "hyperlink",
        "menuitem": "menuitem",
        "menu": "menu",
        "tabitem": "tabitem",
        "listitem": "listitem",
        "treeitem": "treeitem",
        "checkbox": "checkbox",
        "radiobutton": "radiobutton",
        "combobox": "combobox",
        "slider": "slider",
        "document": "document",
        "window": "window",
        "pane": "pane",
        "text": "text",
        "splitbutton": "splitbutton",
        "dataitem": "dataitem",
    }
    return mapping.get(name, name or "control")


class WindowsUIAProvider:
    """Live Windows UI Automation inspector (foreground window + open popups/dialogs)."""

    def __init__(self, max_nodes: int = 800, max_depth: int = 12) -> None:
        self.max_nodes = max_nodes
        self.max_depth = max_depth
        if sys.platform == "win32":
            ensure_dpi_aware()

    def _get_process_name(self, pid: int) -> str:
        if sys.platform != "win32" or pid <= 0:
            return ""
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        open_proc = kernel32.OpenProcess
        open_proc.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_proc.restype = wintypes.HANDLE
        query_name = kernel32.QueryFullProcessImageNameW
        query_name.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        query_name.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        handle = open_proc(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            if query_name(handle, 0, buf, ctypes.byref(size)):
                full = buf.value
                return full.rsplit("\\", 1)[-1]
        except Exception:
            logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)
        finally:
            close_handle(handle)
        return ""

    def snapshot(self, max_elements: int = 100) -> UISnapshot:
        """Walk the foreground Windows UIA tree and return a compact, numbered UISnapshot."""
        now = time.monotonic()
        if sys.platform != "win32":
            return UISnapshot(elements=(), tree_hash=compute_tree_hash(()), timestamp=now)

        try:
            import uiautomation as auto  # type: ignore[import-untyped]
        except ImportError:
            return UISnapshot(elements=(), tree_hash=compute_tree_hash(()), timestamp=now)

        raw_elements: list[UIElement] = []
        fg_title = ""
        fg_proc = ""
        focused_runtime_id: tuple[int, ...] | None = None

        try:
            with auto.UIAutomationInitializerInThread():
                fg = auto.GetForegroundControl()
                if fg is None:
                    return UISnapshot(elements=(), tree_hash=compute_tree_hash(()), timestamp=now)
                fg_title = sanitize_ui_text(getattr(fg, "Name", "") or "", 80)
                fg_handle = int(fg.NativeWindowHandle or 0)
                fg_pid = int(getattr(fg, "ProcessId", 0) or 0)
                fg_proc = self._get_process_name(fg_pid)

                try:
                    foc = auto.GetFocusedControl()
                    if foc is not None:
                        focused_runtime_id = tuple(foc.GetRuntimeId() or ())
                except Exception:
                    focused_runtime_id = None

                visited = 0
                stack: list[tuple[object, int, str]] = [(fg, 0, "content")]
                while stack and visited < self.max_nodes:
                    ctrl, depth, layer = stack.pop()
                    visited += 1
                    try:
                        if getattr(ctrl, "IsOffscreen", False):
                            continue
                        br = ctrl.BoundingRectangle  # type: ignore[attr-defined]
                        if br is None:
                            continue
                        w = int(br.right - br.left)
                        h = int(br.bottom - br.top)
                        if w <= 2 or h <= 2:
                            continue
                        role = _control_type_to_role(getattr(ctrl, "ControlTypeName", ""))
                        cur_layer = layer
                        if role in ("menu", "menuitem"):
                            cur_layer = "menu"
                        elif role in ("dialog", "window") and depth > 0:
                            cur_layer = "dialog"

                        name = getattr(ctrl, "Name", "") or ""
                        auto_id = getattr(ctrl, "AutomationId", "") or ""
                        cls_name = getattr(ctrl, "ClassName", "") or ""
                        enabled = bool(getattr(ctrl, "IsEnabled", True))
                        is_pw = bool(getattr(ctrl, "IsPassword", False))

                        rt_id: tuple[int, ...] = ()
                        try:
                            rt_id = tuple(ctrl.GetRuntimeId() or ())  # type: ignore[attr-defined]
                        except Exception:
                            logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)
                        is_focused = bool(focused_runtime_id and rt_id == focused_runtime_id)

                        value = ""
                        supports_value = False
                        supports_invoke = False
                        supports_toggle = False
                        supports_select = False
                        if role in INTERACTIVE_ROLES:
                            try:
                                vpat = ctrl.GetPattern(auto.PatternId.ValuePattern)  # type: ignore[attr-defined]
                                if vpat is not None:
                                    supports_value = not bool(vpat.IsReadOnly)
                                    if not is_pw:
                                        value = str(vpat.Value or "")
                            except Exception:
                                logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)
                            try:
                                supports_invoke = ctrl.GetPattern(auto.PatternId.InvokePattern) is not None  # type: ignore[attr-defined]
                            except Exception:
                                logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)
                            try:
                                supports_toggle = ctrl.GetPattern(auto.PatternId.TogglePattern) is not None  # type: ignore[attr-defined]
                            except Exception:
                                logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)
                            try:
                                supports_select = ctrl.GetPattern(auto.PatternId.SelectionItemPattern) is not None  # type: ignore[attr-defined]
                            except Exception:
                                logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)

                        raw_elements.append(
                            UIElement(
                                element_id=0,
                                role=role,
                                name=name,
                                rect=Rect(int(br.left), int(br.top), w, h),
                                value=value,
                                enabled=enabled,
                                focused=is_focused,
                                is_password=is_pw,
                                layer=cur_layer,
                                automation_id=auto_id,
                                class_name=cls_name,
                                window_title=fg_title,
                                process_name=fg_proc,
                                supports_invoke=supports_invoke,
                                supports_value=supports_value,
                                supports_toggle=supports_toggle,
                                supports_select=supports_select,
                                window_handle=fg_handle, runtime_id=rt_id,
                            )
                        )

                        if depth < self.max_depth:
                            children = ctrl.GetChildren()  # type: ignore[attr-defined]
                            for child in reversed(children):
                                stack.append((child, depth + 1, cur_layer))
                    except Exception:
                        continue
        except Exception:
            logging.getLogger(__name__).debug("UIA property or control unavailable", exc_info=True)

        numbered = prune_and_number_elements(raw_elements, max_elements=max_elements)
        focused_id = next((e.element_id for e in numbered if e.focused), None)
        return UISnapshot(
            elements=numbered,
            foreground_window=fg_title,
            foreground_process=fg_proc,
            focused_element_id=focused_id,
            tree_hash=compute_tree_hash(numbered, fg_title),
            timestamp=now,
        )

    def reverify_element(self, element: UIElement, tolerance_px: int = 8) -> UIElement | None:
        """Re-read live UIA element right before clicking and return refreshed bounds if still valid."""
        if sys.platform != "win32":
            return element
        try:
            import uiautomation as auto  # type: ignore[import-untyped]

            with auto.UIAutomationInitializerInThread():
                ctrl = auto.ControlFromPoint(element.rect.center_x, element.rect.center_y)
                if ctrl is None:
                    return None
                br = ctrl.BoundingRectangle
                if br is None:
                    return None
                new_rect = Rect(
                    int(br.left),
                    int(br.top),
                    max(1, int(br.right - br.left)),
                    max(1, int(br.bottom - br.top)),
                )
                fg = auto.GetForegroundControl()
                if not element.window_handle or not fg or fg.NativeWindowHandle != element.window_handle:
                    return None
                if element.runtime_id and tuple(ctrl.GetRuntimeId() or ()) != element.runtime_id:
                    return None
                if not ctrl.IsEnabled or ctrl.IsOffscreen or bool(ctrl.IsPassword) != element.is_password:
                    return None
                if _control_type_to_role(ctrl.ControlTypeName) != element.role:
                    return None
                if sanitize_ui_text(ctrl.Name or "", 80) != element.name:
                    return None
                if sanitize_ui_text(ctrl.AutomationId or "", 40) != element.automation_id:
                    return None
                old = element.rect
                if max(abs(new_rect.x-old.x), abs(new_rect.y-old.y),
                       abs(new_rect.right-old.right), abs(new_rect.bottom-old.bottom)) > tolerance_px:
                    return None
                from dataclasses import replace
                return replace(element, rect=new_rect)
        except Exception:
            logging.getLogger(__name__).debug("UIA revalidation failed", exc_info=True)
            return None
