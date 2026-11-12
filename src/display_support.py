"""Render text at the monitor's native DPI instead of bitmap stretching."""

import os


def enable_native_dpi():
    """Select Per-Monitor V2 before creating any Tk windows on Windows."""
    if os.name != "nt":
        return
    import ctypes

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
        # An embedded host or a manifest may have set awareness already.
        if ctypes.get_last_error() == 5:
            return
    except (AttributeError, OSError):
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def ui_scale(widget):
    """Return physical pixels per 96-DPI layout pixel for this Tk display."""
    return max(1.0, round(widget.winfo_fpixels("1i") / 96.0, 2))


def pixels(scale, value):
    """Scale explicit geometry without changing point-sized text fonts."""
    if isinstance(value, (tuple, list)):
        return tuple(pixels(scale, part) for part in value)
    return round(value * scale)
