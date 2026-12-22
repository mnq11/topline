"""Tiny publish/subscribe bus so business modules do not import the accounting module (and cannot create import cycles)."""
_HANDLERS = {}


def on(name, fn):
    _HANDLERS.setdefault(name, []).append(fn)


def emit(name, conn, *args):
    for fn in _HANDLERS.get(name, ()):
        fn(conn, *args)
