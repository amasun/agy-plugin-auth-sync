#!/usr/bin/env python3
"""
agy-plugin-auth-sync: keep Antigravity plugin sign-ins shared across Google accounts.
macOS and Windows. Python 3.8+, standard library only.

Antigravity stores plugin credentials with go-keyring:
  macOS    login Keychain, service "antigravity.plugins", account "<scope>/<key>"
  Windows  Credential Manager, generic credential "antigravity.plugins:<scope>/<key>"
<scope> is the id in <config dir>/Antigravity/credential-user-scope and changes with the
signed-in Google account, so a fresh account starts with no plugin sign-ins.
<key> is "mcp-oauth:<plugin>:<url>" (MCP plugins) or "oauth2:<id>..." (CLI plugins).

This tool copies the newest credential of every plugin into the current scope.
The Antigravity Google sign-in itself is stored elsewhere and is never touched.
Credential values are never printed.

Commands:
  status      show what would be copied (default; changes nothing)
  sync        copy now
  watch       stay running and sync whenever the account changes
  install     run automatically from now on (launchd on macOS, login item on Windows)
  uninstall   remove the automatic run
Options:
  --scope-file PATH   override where credential-user-scope is read from
"""
import os, re, subprocess, sys, time
from datetime import datetime

SERVICE = "antigravity.plugins"
LABEL = "ai.agy.plugin-auth-sync"
SCOPE_RE = re.compile(r"u[0-9a-f]{8,}")
IS_MAC = sys.platform == "darwin"
IS_WIN = os.name == "nt"
SCRIPT = os.path.abspath(__file__)


def log_path():
    if IS_MAC:
        return os.path.expanduser("~/Library/Logs/agy-plugin-auth-sync.log")
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "agy-plugin-auth-sync", "sync.log")


def scope_file(override=None):
    if override:
        return override
    if IS_MAC:
        cands = ["~/Library/Application Support/Antigravity"]
    elif IS_WIN:
        cands = [os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", "")]
        cands = [os.path.join(c, "Antigravity") for c in cands if c]
    else:
        cands = ["~/.config/Antigravity"]
    paths = [os.path.join(os.path.expanduser(c), "credential-user-scope") for c in cands]
    for p in paths:
        if os.path.exists(p):
            return p
    return paths[0]


# ---------------------------------------------------------------- macOS backend
class MacKeychain:
    TRUSTED_APPS = [  # may read the copies without a Keychain prompt
        "/Applications/Antigravity.app",
        "/Applications/Antigravity.app/Contents/Resources/bin/language_server",
        "/Applications/Antigravity IDE.app",
        "/usr/bin/security",
    ]

    def _sh(self, args):
        return subprocess.run(args, capture_output=True, text=True)

    def items(self):
        out = self._sh(["security", "dump-keychain"]).stdout
        res = []
        for block in out.split("keychain: ")[1:]:
            if '"svce"<blob>="%s"' % SERVICE not in block:
                continue
            acct = re.search(r'"acct"<blob>="([^"]*)"', block)
            mdat = re.search(r'"mdat"<timedate>=0x[0-9A-F]+\s+"(\d+)', block)
            if acct:
                res.append((acct.group(1), int(mdat.group(1)) if mdat else 0))
        return res

    def read(self, acct):
        r = self._sh(["security", "find-generic-password", "-s", SERVICE, "-a", acct, "-g"])
        m = re.search(r'^password: (?:0x([0-9A-F]+)|"(.*)")', r.stderr, re.M | re.S)
        if r.returncode != 0 or not m:
            raise RuntimeError("could not read %s (Keychain access denied?)" % acct)
        return bytes.fromhex(m.group(1)) if m.group(1) else m.group(2).encode()

    def write(self, acct, value):
        # Items Antigravity created cannot be updated in place by `security`
        # (-U fails on their access list), so delete and add.
        self._sh(["security", "delete-generic-password", "-s", SERVICE, "-a", acct])
        args = ["security", "add-generic-password", "-s", SERVICE, "-a", acct, "-X", value.hex().upper()]
        for app in self.TRUSTED_APPS:
            if os.path.exists(app):
                args += ["-T", app]
        r = self._sh(args)
        if r.returncode != 0:
            raise RuntimeError("could not write %s: %s" % (acct, r.stderr.strip()))


# -------------------------------------------------------------- Windows backend
class WinCredentials:
    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.c = ctypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("lo", w.DWORD), ("hi", w.DWORD)]

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
                        ("Comment", w.LPWSTR), ("LastWritten", FILETIME),
                        ("CredentialBlobSize", w.DWORD),
                        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", w.DWORD), ("AttributeCount", w.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", w.LPWSTR),
                        ("UserName", w.LPWSTR)]

        self.CRED = CREDENTIAL
        self.api = ctypes.WinDLL("advapi32", use_last_error=True)
        self.api.CredFree.argtypes = [ctypes.c_void_p]
        self.prefix = SERVICE + ":"

    def _enum(self):
        c = self.c
        count = c.c_uint32()
        arr = c.POINTER(c.POINTER(self.CRED))()
        if not self.api.CredEnumerateW(self.prefix + "*", 0, c.byref(count), c.byref(arr)):
            if c.get_last_error() == 1168:  # ERROR_NOT_FOUND
                return []
            raise RuntimeError("CredEnumerateW failed: %d" % c.get_last_error())
        try:
            res = []
            for i in range(count.value):
                cr = arr[i].contents
                if cr.Type != 1 or not cr.TargetName.startswith(self.prefix):
                    continue
                mtime = (cr.LastWritten.hi << 32) | cr.LastWritten.lo
                blob = bytes(cr.CredentialBlob[:cr.CredentialBlobSize]) if cr.CredentialBlobSize else b""
                res.append((cr.TargetName[len(self.prefix):], mtime, blob))
            return res
        finally:
            self.api.CredFree(arr)

    def items(self):
        return [(a, m) for a, m, _ in self._enum()]

    def read(self, acct):
        for a, _, blob in self._enum():
            if a == acct:
                return blob
        raise RuntimeError("could not read %s" % acct)

    def write(self, acct, value):
        c = self.c
        buf = (c.c_ubyte * len(value)).from_buffer_copy(value)
        cred = self.CRED()
        cred.Type = 1  # CRED_TYPE_GENERIC
        cred.TargetName = self.prefix + acct
        cred.UserName = acct  # as go-keyring writes it
        cred.CredentialBlobSize = len(value)
        cred.CredentialBlob = c.cast(buf, c.POINTER(c.c_ubyte))
        cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE
        if not self.api.CredWriteW(c.byref(cred), 0):
            raise RuntimeError("could not write %s: error %d" % (acct, c.get_last_error()))


def backend():
    if IS_MAC:
        return MacKeychain()
    if IS_WIN:
        return WinCredentials()
    sys.exit("Only macOS and Windows are supported.")


# ------------------------------------------------------------------ sync logic
def group_of(key):
    """oauth2:<id>@1 / oauth2:<id>@1_IDENTITY / oauth2:<id>_ACCOUNTS -> oauth2:<id>"""
    m = re.match(r"(oauth2:[^@_]+)", key)
    return m.group(1) if m else key


def sync(apply, scope_path):
    print("[%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "sync" if apply else "status"))
    if not os.path.exists(scope_path):
        print("  no credential-user-scope at %s (Antigravity not signed in yet?)" % scope_path)
        return 1
    scope = open(scope_path).read().strip()
    kc = backend()

    # group -> scope -> {key: mtime}; a group is copied whole so an oauth2 token,
    # its _IDENTITY and _ACCOUNTS always come from the same sign-in.
    groups = {}
    for acct, mtime in kc.items():
        s, _, key = acct.partition("/")
        if SCOPE_RE.fullmatch(s) and key:
            groups.setdefault(group_of(key), {}).setdefault(s, {})[key] = mtime

    print("  current scope: %s" % scope)
    todo = []
    for g, by_scope in sorted(groups.items()):
        newest = max(by_scope, key=lambda sc: max(by_scope[sc].values()))
        mine = max(by_scope[scope].values()) if scope in by_scope else -1
        if newest == scope or mine >= max(by_scope[newest].values()):
            print("  ok      %s" % g)
            continue
        print("  copy    %s  <- %s" % (g, newest))
        todo.append((g, ["%s/%s" % (newest, k) for k in by_scope[newest]]))
    if not todo:
        print("  nothing to do")
        return 0
    if not apply:
        print("  (status only; run `sync` to copy)")
        return 0
    failed = 0
    for g, srcs in todo:  # one plugin failing must not stop the others
        try:
            values = [(src.partition("/")[2], kc.read(src)) for src in srcs]  # read all, then write
            for key, value in values:
                kc.write("%s/%s" % (scope, key), value)
            print("  copied  %s" % g)
        except RuntimeError as e:
            failed += 1
            print("  FAILED  %s: %s" % (g, e))
    print("  done. Restart Antigravity (or reload plugins) to pick up the sign-ins.")
    return 1 if failed else 0


def watch(scope_path, interval=3):
    last = None
    while True:
        try:
            cur = open(scope_path).read().strip() if os.path.exists(scope_path) else None
            if cur and cur != last:
                sync(True, scope_path)
                sys.stdout.flush()
                last = cur
        except Exception as e:  # keep watching whatever happens
            print("  error: %s" % e)
            sys.stdout.flush()
        time.sleep(interval)


# ------------------------------------------------------------ install / remove
def _mac_plist():
    return os.path.expanduser("~/Library/LaunchAgents/%s.plist" % LABEL)


def install(scope_path):
    os.makedirs(os.path.dirname(log_path()), exist_ok=True)
    if IS_MAC:
        import plistlib
        uninstall(quiet=True)
        # /usr/bin/python3 is a stable launcher; sys.executable may point inside
        # Xcode or a Homebrew version that moves on upgrade.
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
        with open(_mac_plist(), "wb") as f:
            plistlib.dump({
                "Label": LABEL,
                "ProgramArguments": [py, SCRIPT, "sync", "--scope-file", scope_path],
                "WatchPaths": [scope_path],  # Antigravity rewrites it on every account switch
                "RunAtLoad": True,
                "ThrottleInterval": 5,
                "StandardOutPath": log_path(),
                "StandardErrorPath": log_path(),
            }, f)
        r = subprocess.run(["launchctl", "bootstrap", "gui/%d" % os.getuid(), _mac_plist()],
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("launchctl failed: " + r.stderr.strip())
    elif IS_WIN:
        import winreg
        uninstall(quiet=True)
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = pyw if os.path.exists(pyw) else sys.executable
        cmd = '"%s" "%s" watch --log --scope-file "%s"' % (exe, SCRIPT, scope_path)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, LABEL, 0, winreg.REG_SZ, cmd)
        subprocess.Popen([exe, SCRIPT, "watch", "--log", "--scope-file", scope_path],
                         creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    print("installed. log: %s" % log_path())


def uninstall(quiet=False):
    if IS_MAC:
        subprocess.run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LABEL)], capture_output=True)
        if os.path.exists(_mac_plist()):
            os.remove(_mac_plist())
    elif IS_WIN:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, LABEL)
        except FileNotFoundError:
            pass
        pid_file = log_path() + ".pid"
        if os.path.exists(pid_file):
            subprocess.run(["taskkill", "/PID", open(pid_file).read().strip(), "/F"], capture_output=True)
            os.remove(pid_file)
    if not quiet:
        print("uninstalled. Copied sign-ins stay in place.")


def main():
    args = sys.argv[1:]
    override = None
    if "--scope-file" in args:
        i = args.index("--scope-file")
        override = args[i + 1]
        del args[i:i + 2]
    to_log = "--log" in args
    args = [a for a in args if a != "--log"]
    cmd = args[0] if args else "status"
    path = scope_file(override)

    if to_log:  # Windows background mode: no console, write to the log file
        os.makedirs(os.path.dirname(log_path()), exist_ok=True)
        sys.stdout = sys.stderr = open(log_path(), "a", buffering=1, encoding="utf-8")
        with open(log_path() + ".pid", "w") as f:
            f.write(str(os.getpid()))

    if cmd == "status":
        sys.exit(sync(False, path))
    if cmd == "sync":
        sys.exit(sync(True, path))
    if cmd == "watch":
        watch(path)
    elif cmd == "install":
        install(path)
    elif cmd == "uninstall":
        uninstall()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
