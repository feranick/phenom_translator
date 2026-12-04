"""What PyPhenom is on this PC and what its simulator and instrument say, read only -> two files here:
    py -3.12 probe_pyphenom.py            (or: & "C:\\Program Files\\Python312\\python.exe" probe_pyphenom.py)
    probe_<PC>_<date>.json   everything, for phnt (compare two PCs: the XL's and the Pure's)
    api_<PC>_<date>.txt      every PyPhenom class and function with its docstring (which calls this build has)

Read only: only calls named Get*, Is*, Has*, Can* with no arguments, on the simulator (Phenom('Simulator', '', ''))
and, if a PPI license is installed here, on the instrument (Phenom()). Nothing is set, moved, acquired or
changed; nothing on phnt's forbidden list is called. Licenses: their number and instrument IDs only, never a
username or password. Takes about a minute. Run it as yourself; no admin needed.
"""
import datetime
import hashlib
import inspect
import json
import os
import platform
import socket
import sys
import time

# never called, whatever their name (phnt's PPI_FORBIDDEN, and anything about users, passwords or licenses' details)
NEVER = {
    "SetHFWCalibration", "SetImageDeviceCalibration", "SetNavCamRotationCalibration", "SetStageCenterCalibration",
    "SetStageCorrectionCalibration", "SetVFWCalibrationRatio", "SetSemSourceTilt", "SemAutoSourceTilt",
    "AutoSourceTilt", "SetSemStigmate", "PowerOff", "Reboot", "Hibernate", "SetInstrumentMode", "AddUser",
    "RemoveUser", "ChangePassword", "Login", "Logout", "ActivateFeature", "InstallLicense", "UninstallLicense",
    "GetLicenses", "GetLicenseExpiryDate", "ConfirmBakeout", "OverruleSafeStartupTime", "ResetSpectrometer",
    "SavePulseProcessorSettingsOnInstrument", "RegisterSampleHolder", "SampleHolderSetValue",
    "SampleHolderCallOperation", "SetSemScanDefinition", "SetSemScanLines", "Patterning", "SemDegauss",
    "CreateNewSourceStatistics", "SetStandbyTimeout", "ApplySettings", "SetDatabarFields", "SetDatabarLabel",
    "GenerateSysInfo", "MultiStageSetCenterCalib", "MultiStageSetSampleRadius", "Unload",
    # named like reads, but not: GetExclusiveAccess takes the instrument's exclusive access; the login events and
    # users are people's names
    "GetExclusiveAccess", "GetLoginEvents", "GetUsers", "GetCurrentUser",
}
# named like reads but take an argument (seen on PyPhenom 2.1.0): called bare they only raise ArgumentError
NEEDS_ARGS = {"CanJogInWorkArea", "GetPropertyBool", "GetPropertyDouble", "GetPropertyInt", "GetPropertyString",
              "HasApiExtension", "HasProperty"}
SECRET_WORDS = ("password", "user", "license", "licence", "credential", "token", "key")
READ_PREFIXES = ("Get", "Is", "Has", "Can")
OUT = {}


def note(key, fn):
    t0 = time.time()
    try:
        v = fn()
        OUT[key] = {"ok": True, "value": v}
    except Exception as e:  # noqa: BLE001 - every answer kept, errors too
        OUT[key] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}
    OUT[key]["s"] = round(time.time() - t0, 2)
    print(f"{key}: {'ok' if OUT[key]['ok'] else OUT[key]['error']}")


def plain(v, depth=0):
    """A JSON-able picture of a PyPhenom value: its public attributes (no callables), a few levels deep."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if depth > 3:
        return repr(v)[:200]
    if isinstance(v, (list, tuple)):
        return [plain(x, depth + 1) for x in list(v)[:50]]
    if isinstance(v, dict):
        return {str(k): plain(x, depth + 1) for k, x in list(v.items())[:50]}
    out = {}
    for a in dir(v):
        if a.startswith("_") or any(w in a.lower() for w in ("password", "username", "credential", "token")):
            continue
        try:
            x = getattr(v, a)
        except Exception:  # noqa: BLE001
            continue
        if callable(x):
            continue
        out[a] = plain(x, depth + 1)
    return out or repr(v)[:200]


def reads(p, label):
    """Every no-argument Get/Is/Has/Can call of a connection, read only."""
    res = {}
    for name in sorted(dir(p)):
        if not name.startswith(READ_PREFIXES) or name in NEVER or name in NEEDS_ARGS or any(w in name.lower() for w in SECRET_WORDS):
            continue
        fn = getattr(p, name, None)
        if not callable(fn):
            continue
        t0 = time.time()
        try:
            res[name] = {"ok": True, "value": plain(fn())}
        except Exception as e:  # noqa: BLE001 - a call that needs arguments, or refused: kept as such
            msg = f"{type(e).__name__}: {e}"
            res[name] = {"ok": False, "error": msg[:300]}
        res[name]["s"] = round(time.time() - t0, 2)
    print(f"{label}: {sum(1 for r in res.values() if r['ok'])} of {len(res)} reads answered")
    return res


def main():
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    pc = socket.gethostname()
    OUT["probe"] = {"pc": pc, "when": stamp, "python": sys.version, "executable": sys.executable,
                    "platform": platform.platform()}
    try:
        import PyPhenom as ppi
    except Exception as e:  # noqa: BLE001
        OUT["import"] = f"{type(e).__name__}: {e}"
        print(f"PyPhenom does not import here: {e}")
        return write(pc, stamp)
    f = getattr(ppi, "__file__", None)
    info = {"version": getattr(ppi, "__version__", None), "file": f}
    if f and os.path.exists(f):
        b = open(f, "rb").read()
        info.update(size=len(b), sha256=hashlib.sha256(b).hexdigest(),
                    modified=datetime.datetime.fromtimestamp(os.path.getmtime(f)).isoformat(timespec="seconds"))
    info["names"] = sorted(n for n in dir(ppi) if not n.startswith("_"))
    OUT["pyphenom"] = info
    print(f"PyPhenom {info['version']} at {f}")
    # the license store: how many, for which instruments (never the username or password)
    note("licenses", lambda: [str(getattr(x, "instrumentId", "?")) for x in ppi.GetLicenses()])
    feats = getattr(ppi, "Features", None)
    if feats is not None and hasattr(ppi, "HasLicense"):
        note("features_licensed", lambda: {n: bool(ppi.HasLicense(getattr(feats, n)))
                                           for n in dir(feats) if not n.startswith("_")})
    note("phenoms_on_the_network", lambda: [plain(x) for x in ppi.FindPhenoms(1.0)])
    # the simulator: no license needed
    try:
        sim = ppi.Phenom("Simulator", "", "")
        OUT["simulator"] = {"connected": True, "reads": reads(sim, "simulator")}
    except Exception as e:  # noqa: BLE001
        OUT["simulator"] = {"connected": False, "error": f"{type(e).__name__}: {e}"[:400]}
        print(f"simulator: {e}")
    # the instrument, if a license is installed here (else 'No license', kept as the answer)
    try:
        inst = ppi.Phenom()
        OUT["instrument"] = {"connected": True, "reads": reads(inst, "instrument")}
    except Exception as e:  # noqa: BLE001
        OUT["instrument"] = {"connected": False, "error": f"{type(e).__name__}: {e}"[:400]}
        print(f"instrument: {e}")
    # the API this build has
    api = [f"PyPhenom {info['version']} {f}"]
    for name, obj in sorted(vars(ppi).items()):
        if name.startswith("_"):
            continue
        api.append(f"\n== {name} ({type(obj).__name__})\n{(inspect.getdoc(obj) or '').strip()}")
        if inspect.isclass(obj):
            for m, mo in sorted(vars(obj).items()):
                if not m.startswith("__"):
                    api.append(f"  .{m}: {(inspect.getdoc(mo) or '').strip()}")
    with open(f"api_{pc}_{stamp}.txt", "w", encoding="utf-8") as fh:
        fh.write("\n".join(api))
    return write(pc, stamp)


def write(pc, stamp):
    name = f"probe_{pc}_{stamp}.json"
    with open(name, "w", encoding="utf-8") as fh:
        json.dump(OUT, fh, indent=1, default=repr)
    print(f"written: {name}" + (f" and api_{pc}_{stamp}.txt" if "pyphenom" in OUT else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
