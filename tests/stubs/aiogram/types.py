class _Base:
    def __init__(self, *args, **kw):
        self.__dict__.update(kw)
        self.args = args


_cache = {}


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    if name not in _cache:
        _cache[name] = type(name, (_Base,), {})
    return _cache[name]
