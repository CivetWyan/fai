"""Project venv only. Reproduce the two archived blueprint encodings on macOS."""
import os
import sys

if sys.platform == "darwin":
    import zlib
    from zlib_ng import zlib_ng
    _compress = zlib.compress

    def _compatible_compress(data, level=-1, wbits=zlib.MAX_WBITS):
        # The older standalone faiBuild fixtures were authored with classic zlib.
        # The later faiThink game checkpoints use zlib-ng for blueprint strings.
        if ("faiThink" in sys.modules and level == 9 and isinstance(data,bytes)
                and data.startswith(b'{"blueprint":')):
            return zlib_ng.compress(data, level, wbits)
        return _compress(data, level, wbits)

    zlib.compress = _compatible_compress
    ips = (os.getenv('no_proxy') or os.getenv('NO_PROXY') or '').split(',')
    ips.extend(['localhost','127.0.0.1','::1'])
    os.environ['NO_PROXY'] = os.environ['no_proxy'] = ','.join(dict.fromkeys(filter(None, ips)))
