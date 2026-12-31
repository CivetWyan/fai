"""Save-file surgery for the local mirror (works on a COPY of a downloaded map only).

make_replay_start(src_zip, dst_zip, replay_bytes=b""):
    flips the replay switch in the map header on, stores the current level as level-init.dat
    and writes replay.dat. Layout per Factorio 2.0/2.1 saves (see gerksterr/factorio-replay-reenabler).
"""
import io
import zipfile
import zlib


def parse_header(b):
    version = tuple(b[i] | (b[i + 1] << 8) for i in (0, 2, 4, 6))
    p = 9

    def s():
        nonlocal p
        n = b[p]
        t = b[p + 1:p + 1 + n]
        p += 1 + n
        return t
    s()                      # campaign
    scenario = s()
    base = s()
    p += 3                   # difficulty, finished, player_won
    s()                      # next level
    p += 2                   # can_continue, finished_but_continuing
    flag_offset = p
    if version[0] < 2 or base != b"base" or b[p] > 1 or b[p + 1] > 1:
        raise ValueError("unrecognised save header")
    return {"version": version, "scenario": scenario, "flag_offset": flag_offset, "replay": b[p], "debug": b[p + 1]}


def _level_entries(z, root):
    names = z.namelist()
    chunks = sorted((n for n in names if n.startswith(root + "/level.dat") and n[len(root) + 10:].isdigit()),
                    key=lambda n: int(n[len(root) + 10:]))
    return chunks


def read_level(z, root):
    """Decompressed level parts (list of bytes) and their entry names."""
    chunks = _level_entries(z, root)
    if chunks:
        return [zlib.decompress(z.read(n)) for n in chunks], chunks
    return [z.read(root + "/level.dat")], [root + "/level.dat"]


def make_replay_start(src, dst, replay=b""):
    with zipfile.ZipFile(src) as z:
        root = z.namelist()[0].split("/")[0]
        parts, names = read_level(z, root)
        first = bytearray(parts[0])
        h = parse_header(first)
        first[h["flag_offset"]] = 1
        parts[0] = bytes(first)
        out = io.BytesIO()
        script_dat = None
        with zipfile.ZipFile(out, "w") as w:
            for info in z.infolist():
                n = info.filename
                if n in (root + "/level-init.dat", root + "/replay.dat", root + "/script-init.dat"):
                    continue
                data = z.read(n)
                if n == root + "/script.dat":
                    script_dat = data
                if n == names[0]:
                    data = zlib.compress(parts[0]) if n != root + "/level.dat" else parts[0]
                    w.writestr(zipfile.ZipInfo(n, info.date_time), data, compress_type=zipfile.ZIP_STORED
                               if n != root + "/level.dat" else zipfile.ZIP_DEFLATED)
                else:
                    w.writestr(info, data, compress_type=info.compress_type)
            w.writestr(root + "/level-init.dat", b"".join(parts), compress_type=zipfile.ZIP_DEFLATED)
            # replays start from level-init.dat + script-init.dat; without the latter the
            # scenario script re-runs on_init and its storage diverges (found via mirror desync)
            if script_dat is not None:
                w.writestr(root + "/script-init.dat", script_dat, compress_type=zipfile.ZIP_DEFLATED)
            w.writestr(root + "/replay.dat", replay, compress_type=zipfile.ZIP_DEFLATED)
    with open(dst, "wb") as f:
        f.write(out.getvalue())
    return h


def read_replay(path):
    with zipfile.ZipFile(path) as z:
        root = z.namelist()[0].split("/")[0]
        parts, _ = read_level(z, root)
        h = parse_header(parts[0])
        rep = z.read(root + "/replay.dat") if root + "/replay.dat" in z.namelist() else None
        init = z.read(root + "/level-init.dat") if root + "/level-init.dat" in z.namelist() else None
    return h, rep, init
