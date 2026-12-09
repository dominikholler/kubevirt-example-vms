#!/usr/bin/env python3
"""Send key presses to a VM over VNC (RFB), via `virtctl vnc --proxy-only`.

Usage: vnc-key.py VM NAMESPACE [--count N] [--interval SECONDS] [--key space]
"""
import argparse, re, socket, struct, subprocess, sys, time

KEYS = {'space': 0x20, 'enter': 0xFF0D, 'esc': 0xFF1B}

ap = argparse.ArgumentParser()
ap.add_argument('vm'); ap.add_argument('namespace')
ap.add_argument('--count', type=int, default=1)
ap.add_argument('--interval', type=float, default=1.0)
ap.add_argument('--key', default=None, choices=KEYS, help='default: space')
ap.add_argument('--text', help='type this text (ASCII) instead of --key, then press Enter')
ap.add_argument('--cad', action='store_true', help='send Ctrl+Alt+Delete first')
ap.add_argument('--win-r', action='store_true', help='open the Run dialog (Win+R) first')
a = ap.parse_args()

proc = subprocess.Popen(['virtctl', 'vnc', a.vm, '-n', a.namespace, '--proxy-only'],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    port = None
    for line in proc.stdout:
        m = re.search(r'"port":\s*(\d+)', line) or re.search(r'127\.0\.0\.1:(\d+)', line)
        if m:
            port = int(m.group(1)); break
    if not port:
        sys.exit('could not find the proxy port')
    s = socket.create_connection(('127.0.0.1', port), timeout=10)
    def rd(n):
        b = b''
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c: raise EOFError
            b += c
        return b
    rd(12); s.sendall(b'RFB 003.008\n')
    n = rd(1)[0]; types = rd(n)
    if 1 not in types: sys.exit(f'no "None" security type offered: {list(types)}')
    s.sendall(b'\x01')
    if struct.unpack('>I', rd(4))[0] != 0: sys.exit('security handshake failed')
    s.sendall(b'\x01')                      # ClientInit: shared
    w, h, _pf, nl = struct.unpack('>HH16sI', rd(24)); rd(nl)
    def tap(key, shift=False, super_=False):
        mods = ([0xFFE1] if shift else []) + ([0xFFEB] if super_ else [])
        for m in mods: s.sendall(struct.pack('>BBHI', 4, 1, 0, m))
        for down in (1, 0): s.sendall(struct.pack('>BBHI', 4, down, 0, key)); time.sleep(0.03)
        for m in mods: s.sendall(struct.pack('>BBHI', 4, 0, 0, m))
        time.sleep(0.03)
    if a.cad:
        for k in (0xFFE3, 0xFFE9, 0xFFFF): s.sendall(struct.pack('>BBHI', 4, 1, 0, k))
        for k in (0xFFFF, 0xFFE9, 0xFFE3): s.sendall(struct.pack('>BBHI', 4, 0, 0, k))
        time.sleep(2)
    if a.win_r:
        tap(ord('r'), super_=True); time.sleep(1.5)
    if a.text is None and a.cad and a.key is None and a.count == 1:
        print('sent ctrl-alt-del'); sys.exit(0)
    if a.text is not None:
        for ch in a.text:
            tap(ord(ch), shift=ch.isupper() or ch in '~!@#$%^&*()_+{}|:"<>?')
        tap(KEYS['enter']); print('typed text'); sys.exit(0)
    keyname = a.key or 'space'
    key = KEYS[keyname]
    for i in range(a.count):
        for down in (1, 0):
            s.sendall(struct.pack('>BBHI', 4, down, 0, key))
            time.sleep(0.05)
        if i + 1 < a.count: time.sleep(a.interval)
    print(f'sent {a.count}x {keyname}')
finally:
    proc.terminate()
