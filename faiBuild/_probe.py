import sys,os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "faiDo", "client"))
import rcon_admin
print(rcon_admin.cmd("/sc "+sys.stdin.read().replace("\n"," ")))
