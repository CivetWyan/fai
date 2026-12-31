"""B1-3 T4 only. Install the fixture on a copy of a fresh test save.

The test fixture writes evidence to script-output/take-fuel.jsonl. Nothing
from RCON is sent to the player or the model.
"""

import argparse
from pathlib import Path
import socket
import struct
import zipfile


FIXTURE = r"""
script.on_nth_tick(17, function()
  storage.fuel_test = storage.fuel_test or {}
  local test = storage.fuel_test
  for _, f in pairs(game.surfaces.nauvis.find_entities_filtered{
      name="stone-furnace", force="player"}) do
    local fuel = f.get_fuel_inventory()
    local plates = f.get_output_inventory().get_item_count("iron-plate")
    local function record(event)
      helpers.write_file("take-fuel.jsonl", helpers.table_to_json{
        event=event, tick=game.tick, unit=f.unit_number, pos=f.position,
        finished=f.products_finished, plates=plates, fuel=fuel.get_contents(),
        burning=f.burner.remaining_burning_fuel, energy=f.energy,
        working=f.status == defines.entity_status.working
      } .. "\n", true)
    end
    if not test.unit and plates > 0 and f.status == defines.entity_status.working then
      test.unit, test.finished = f.unit_number, f.products_finished
      record("before")
      fuel.clear()
      f.burner.remaining_burning_fuel = 0
      f.energy = 0
      record("removed")
    elseif test.unit == f.unit_number then
      if not test.stopped and f.status == defines.entity_status.no_fuel then
        test.stopped = true
        record("no_fuel")
      end
      if not test.relit and f.burner.remaining_burning_fuel > 0 then
        test.relit = true
        record("relit")
      end
      if f.products_finished > test.finished and plates > 0 then
        record("production_resumed")
        script.on_nth_tick(17, nil)
      end
    end
  end
end)
"""


def install(source, destination):
    """Every peer must register the same callback. RCON alone would desync."""
    with zipfile.ZipFile(source) as base:
        scripts = [name for name in base.namelist() if name.endswith("/control.lua")]
        if len(scripts) != 1 or b"storage.fuel_test" in base.read(scripts[0]):
            raise ValueError("expected an unmodified fresh test save")
        with zipfile.ZipFile(destination, "x") as copy:
            for entry in base.infolist():
                data = base.read(entry)
                if entry.filename == scripts[0]:
                    data += FIXTURE.encode()
                copy.writestr(entry, data)


def command(port, password_file, lua):
    """Local Factorio RCON. Never print a packet, password or raw server error."""
    def exchange(kind, text):
        body = struct.pack("<ii", 1, kind) + text.encode() + b"\0\0"
        sock.sendall(struct.pack("<i", len(body)) + body)
        size, = struct.unpack("<i", stream.read(4))
        if not 10 <= size <= 65536:
            raise ValueError("invalid RCON packet size")
        data = stream.read(size)
        if len(data) != size or struct.unpack_from("<i", data)[0] != 1:
            raise ValueError("RCON request rejected")
        return data[8:-2].decode().strip()

    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock, sock.makefile("rb") as stream:
        exchange(3, password_file.read_text().strip())
        # The first console command on a new save can be consumed by the
        # achievement warning. Only send a read-only probe at this point.
        exchange(2, "/silent-command rcon.print(game.tick)")
        return exchange(2, "/silent-command " + " ".join(lua.splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    install(args.source, args.destination)
