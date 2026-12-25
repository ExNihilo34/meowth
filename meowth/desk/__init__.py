"""Meowth's desktop window (2.0.0): native Qt widgets, no browser inside.

    model.py    what each page says, worked out from one refresh (no Qt here, so it is tested without a screen)
    prefs.py    the window's own memory: size, page, text size (data/window.json; never a trading setting)
    theme.py    colours, type sizes and the drawn icons, in one place
    widgets.py  the shared parts: tables, chart, notices
    pages.py    the pages
    app.py      the window itself and its worker threads

Like the window before it (meowth/window.py, still there as the fallback), it is only a client of the running
Meowth's local dashboard: it holds no trading logic, cannot sell a position and cannot change a trading setting.
"""
