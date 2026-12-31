"""Admin RCON for the LOCAL TEST server only (debug/verification, never used by the player)."""
import os, socket, struct, sys
_PW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server_test', 'data', 'config', 'rconpw')
def cmd(text, host='127.0.0.1', port=27110, pw=None):
    pw = pw or open(_PW).read().strip()
    s = socket.create_connection((host, port), timeout=10)
    def send(i, t, body):
        b = struct.pack('<ii', i, t) + body.encode() + b'\0\0'
        s.sendall(struct.pack('<i', len(b)) + b)
    def recv():
        n = struct.unpack('<i', s.recv(4))[0]; d = b''
        while len(d) < n: d += s.recv(n - len(d))
        return d[8:-2].decode('utf-8', 'replace')
    send(1, 3, pw); recv()
    send(2, 2, text); r = recv(); s.close(); return r
if __name__ == '__main__':
    print(cmd(sys.argv[1]))
