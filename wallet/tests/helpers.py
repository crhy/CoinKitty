"""Shared layout-test helpers: bounded widget-tree walks."""

from __future__ import annotations


def gtk_available() -> bool:
    """True when GTK really has a display to draw on.

    ``Gtk.init_check()`` alone returns True with no X11/Wayland connection, and
    the first ``Adw.init()``/``WalletWindow`` then segfaults the whole test run.
    Asking for the default display is what actually tells the two apart.
    """
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gtk

    return bool(Gtk.init_check()) and Gdk.Display.get_default() is not None


def is_inside(widget, ancestor) -> bool:
    """True if ``widget`` is a descendant of ``ancestor`` (bounded parent walk)."""
    steps = 0
    current = widget.get_parent()
    while current is not None and steps < 100:
        if current is ancestor:
            return True
        current = current.get_parent()
        steps += 1
    return False


def find_all(root, type_) -> list:
    """Every widget of ``type_`` at or below ``root`` (bounded tree walk)."""
    found = []
    budget = 5000
    stack = [root]
    while stack and budget > 0:
        widget = stack.pop()
        budget -= 1
        if isinstance(widget, type_):
            found.append(widget)
        child = widget.get_first_child()
        while child is not None and budget > 0:
            budget -= 1
            stack.append(child)
            nxt = child.get_next_sibling()
            if nxt is None or nxt is child:
                break
            child = nxt
    return found
