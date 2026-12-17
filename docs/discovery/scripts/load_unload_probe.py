"""phnt discovery (2026-12-17): how PyPhenom's UnloadSample() and Load() behave on the XL, before phnt offers them.

Run at the Phenom PC by the person who swaps the sample, with phnt installed and no phnt request running (the
Phenom UI may stay open; leave it alone during the run):

    & "C:\\Program Files\\phnt\\python\\python.exe" load_unload_probe.py

It asks before each step: UNLOAD (UnloadSample), OPEN (OpenDoor: the XL's door has a motor and opens only so),
then the person takes the holder out and puts it back (or swaps the sample) with hands clear of the door, CLOSE
(CloseDoor), LOAD (Load). At OPEN and CLOSE, typing SKIP goes on without that call. Nothing else is changed: no beam
setting, no stage move. A second connection reads the instrument every 0.25 s (phnt's own reads) and logs every
change, so the run shows:

  - whether UnloadSample(), OpenDoor(), CloseDoor() and Load() return at once or when done, and what they raise;
  - what the door and the holder read while the door is open and the holder out;
  - every operating mode on the way (Unloading, Loadpos, SelectingNavCam, ...), the door, the holder, the pressure;
  - whether either call needs exclusive access (tried without first; with it only if refused);
  - how long each part takes, and where Load leaves the sample (NavCam or SEM).

Writes load_unload_<time>/results.json and console.txt next to itself, also when stopped with Ctrl+C (nothing more
is called then). The Phenom must be awake: in Standby UnloadSample() does not work (X1, 2026-12-17), so the probe
stops before calling anything.

Run 1 (2026-12-17, from the NavCam, door left shut): UnloadSample() returned after 4.0 s (Unloading, then Loadpos
0.1 s after it returned), Load() after 3.8 s (SelectingNavCam, then LiveNavCam 0.3 s after); both without exclusive
access; Load leaves the sample under the NavCam. Run 2 (X1b, from the SEM): UnloadSample() 32.9 s, Load() 3.1 s;
the door was not opened (it opens only by its motor, the UI's button: Nicola), so it read Closed throughout. Run 3
(X1c): with OpenDoor() and CloseDoor().
"""
import json
import sys
import threading
import time
import traceback
from pathlib import Path

from phenom_translator import adapter as A

OUT = Path(__file__).resolve().parent / f"load_unload_{time.strftime('%Y%m%d_%H%M%S')}"
OUT.mkdir()
T0 = time.time()
LOG, CONSOLE = [], []
STEPS = {}


def say(msg):
    line = f"[{time.time() - T0:7.2f} s] {msg}"
    print(line, flush=True)
    CONSOLE.append(line)


def snapshot(a):
    """The reads that matter here, each on its own so one refused read does not hide the others."""
    out = {}
    for k, fn in (("instrument_mode", a.instrument_mode), ("operational_mode", a.operational_mode),
                  ("door", a.door), ("holder", a.holder), ("sem_mode", a.sem_mode)):
        try:
            out[k] = fn()
        except Exception as e:  # noqa: BLE001
            out[k] = f"refused: {e}"
    try:
        out["pressure_pa"] = a.charge_reduction().get("pressure_pa")
    except Exception as e:  # noqa: BLE001
        out["pressure_pa"] = f"refused: {e}"
    return out


class Watch(threading.Thread):
    def __init__(self):
        super().__init__(name="watch", daemon=True)
        self.a = A.PhenomAdapter()
        self.stop = threading.Event()
        self.last = None
        self.reads = 0
        self.slowest = 0.0

    def run(self):
        while not self.stop.is_set():
            t = time.time()
            s = snapshot(self.a)
            dt = time.time() - t
            self.reads += 1
            self.slowest = max(self.slowest, dt)
            key = json.dumps({k: v for k, v in s.items() if k != "pressure_pa"}, sort_keys=True, default=str)
            if key != self.last:
                self.last = key
                LOG.append({"t": round(t - T0, 2), "read_s": round(dt, 2), **s})
                h = s.get("holder") if isinstance(s.get("holder"), dict) else {}
                say(f"  {s.get('instrument_mode')} / {s.get('operational_mode')}, door {s.get('door')}, holder "
                    f"{h.get('status', s.get('holder'))} ({h.get('type_name')}), sem {s.get('sem_mode')}, "
                    f"{s.get('pressure_pa')} Pa")
            self.stop.wait(0.25)

    def mode(self):
        return json.loads(self.last).get("operational_mode") if self.last else None


def ask(word, what, skip=False):
    """True when the person typed the word; False when they typed SKIP (only where skip is allowed)."""
    extra = ", or SKIP to go on without it" if skip else ""
    say(f"{what}\n    Type {word} and Enter to go ahead{extra} (Ctrl+C to stop here).")
    while True:
        try:
            got = input("> ").strip()
        except EOFError:
            raise KeyboardInterrupt from None
        if got == word:
            return True
        if skip and got == "SKIP":
            say(f"{word} skipped")
            return False
        print(f"    (type {word}{' or SKIP' if skip else ''}, in capitals)")


def call(name, fn, phenom_adapter):
    """fn() without exclusive access; with it only if refused for access. Returns the step's record."""
    rec = {"call": name, "tries": []}
    for exclusive in (False, True):
        if exclusive:
            try:
                phenom_adapter.exclusive_get(f"phnt load/unload probe: {name}")
            except Exception as e:  # noqa: BLE001
                rec["tries"].append({"exclusive": True, "error": f"exclusive access refused: {e}"})
                break
        t = time.time()
        try:
            ret = fn()
            rec["tries"].append({"exclusive": exclusive, "returned_after_s": round(time.time() - t, 2),
                                 "returned": repr(ret), "mode_when_returned": watch.mode()})
            say(f"{name}() returned after {time.time() - t:.2f} s ({'with' if exclusive else 'without'} exclusive "
                f"access); mode then: {watch.mode()}")
            return rec
        except Exception as e:  # noqa: BLE001
            rec["tries"].append({"exclusive": exclusive, "raised_after_s": round(time.time() - t, 2),
                                 "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]})
            say(f"{name}() raised after {time.time() - t:.2f} s: {type(e).__name__}: {e}")
            if "access" not in str(e).lower() and "exclusive" not in str(e).lower():
                break
        finally:
            if exclusive:
                try:
                    phenom_adapter.exclusive_release()
                except Exception:  # noqa: BLE001
                    pass
    return rec


def wait_for(modes, limit_s, label):
    t = time.time()
    while time.time() - t < limit_s:
        if watch.mode() in modes:
            say(f"{label}: {watch.mode()} after {time.time() - t:.1f} s")
            return round(time.time() - t, 1)
        time.sleep(0.1)
    say(f"{label}: not reached in {limit_s} s (mode {watch.mode()})")
    return None


def wait_door(state, limit_s):
    t = time.time()
    while time.time() - t < limit_s:
        if watch.last and json.loads(watch.last).get("door") == state:
            say(f"door {state} after {time.time() - t:.1f} s")
            return round(time.time() - t, 1)
        time.sleep(0.1)
    say(f"door not {state} in {limit_s} s")
    return None


def finish():
    watch.stop.set()
    watch.join(5)
    res = {"started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(T0)), "steps": STEPS, "log": LOG,
           "watch": {"reads": watch.reads, "slowest_read_s": round(watch.slowest, 2)}}
    (OUT / "results.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    (OUT / "console.txt").write_text("\n".join(CONSOLE) + "\n", encoding="utf-8")
    print(f"\nWritten: {OUT}")


main = A.PhenomAdapter()
p = main._p
say(f"phnt load/unload probe; PyPhenom from {getattr(main.ppi, '__file__', '?')}")
STEPS["before"] = snapshot(main)
say(f"before: {STEPS['before']}")
if STEPS["before"].get("instrument_mode") != "Operational":
    say(f"the Phenom is {STEPS['before'].get('instrument_mode')}: wake it first (UnloadSample does not work in "
        "Standby). Nothing called.")
    sys.exit(1)
watch = Watch()
watch.start()
time.sleep(1.0)


def steps():
    ask("UNLOAD", "Step 1: UnloadSample() moves the sample to the unloading position and unlocks the door; the chamber "
                  "vents (~35 s from the UI).")
    STEPS["unload"] = call("UnloadSample", p.UnloadSample, main)
    STEPS["unload"]["to_loadpos_s"] = wait_for(("Loadpos",), 180, "unloaded")
    STEPS["at_loadpos"] = snapshot(main)

    if ask("OPEN", "Step 2: OpenDoor() opens the door with its motor. Keep clear of it.", skip=True):
        STEPS["open"] = call("OpenDoor", p.OpenDoor, main)
        STEPS["open"]["to_open_s"] = wait_door("Open", 60)
    STEPS["door_open"] = snapshot(main)

    say("Step 3: take the holder out and put it back (or swap the sample). The reads go on: the door, the holder.")
    if ask("CLOSE", "Step 4: CloseDoor() closes the door with its motor. Hands clear of the door first.", skip=True):
        STEPS["close"] = call("CloseDoor", p.CloseDoor, main)
        STEPS["close"]["to_closed_s"] = wait_door("Closed", 60)
    STEPS["before_load"] = snapshot(main)

    ask("LOAD", f"Step 5: Load() loads the sample and pumps down (the door reads {STEPS['before_load'].get('door')}).")
    STEPS["load"] = call("Load", p.Load, main)
    STEPS["load"]["to_live_s"] = wait_for(("LiveNavCam", "LiveSem"), 240, "loaded")
    time.sleep(2.0)                    # Load leaves the sample under the NavCam (run 1): no wait for the SEM
    STEPS["after"] = snapshot(main)
    say(f"after: {STEPS['after']}")


try:
    steps()
except KeyboardInterrupt:
    say("stopped with Ctrl+C: nothing more is called")
except Exception:  # noqa: BLE001
    say("the probe failed:\n" + traceback.format_exc())
finally:
    finish()
