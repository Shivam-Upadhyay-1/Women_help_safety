"""Live SOS sound detection from the microphone (terminal test tool).

Listens continuously, scores the last 4 s of audio every 0.5 s with the trained model, and prints the class
probabilities. Raises SOS when P(crash) or P(scream) >= threshold in `consecutive` of the last `consecutive + 1`
windows (settings from the run's config.yaml, section `sos:`).

    cd sos_audio_model/src
    ..\\.venv\\Scripts\\python.exe live_mic.py                    # default microphone, final model
    ..\\.venv\\Scripts\\python.exe live_mic.py --list-devices     # show microphones
    ..\\.venv\\Scripts\\python.exe live_mic.py --device 3         # pick one
    ..\\.venv\\Scripts\\python.exe live_mic.py --file some.wav    # play a recording through the same pipeline
    ..\\.venv\\Scripts\\python.exe live_mic.py --threshold 0.65 --save-alerts

Stop with Ctrl+C. Audio is kept only in memory (last few seconds); with --save-alerts the 6 s around each SOS is
written to sos_audio_model/alerts/ so you can listen to what triggered it.
"""
import argparse
import collections
import sys
import threading
import time
import warnings

import numpy as np

warnings.filterwarnings("ignore", message=".*ConvNormActivation.*")   # harmless torchvision deprecation notice

import common  # noqa: F401  (keeps caches on D:)
from common import ROOT, RUNS

COLOR = sys.stdout.isatty()
RED, YEL, GRN, DIM, BOLD, RST = (("\033[91m", "\033[93m", "\033[92m", "\033[2m", "\033[1m", "\033[0m") if COLOR
                                 else ("",) * 6)


def bar(p, width=12):
    n = int(round(p * width))
    return "#" * n + "." * (width - n)


class Ring:
    """Thread-safe ring buffer of the most recent audio samples."""

    def __init__(self, n):
        self.buf = np.zeros(n, dtype=np.float32)
        self.filled = 0
        self.lock = threading.Lock()

    def push(self, x):
        with self.lock:
            k = len(x)
            if k >= len(self.buf):
                self.buf[:] = x[-len(self.buf):]
            else:
                self.buf = np.roll(self.buf, -k)
                self.buf[-k:] = x
            self.filled = min(len(self.buf), self.filled + k)

    def read(self):
        with self.lock:
            return self.buf.copy(), self.filled


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="final_model", help="run folder under runs/ (single model or ensemble)")
    ap.add_argument("--device", default=None, help="microphone index or name (see --list-devices)")
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--file", default=None, help="stream a WAV/MP3/OGG file in real time instead of the mic")
    ap.add_argument("--fast", action="store_true", help="with --file: do not wait in real time")
    ap.add_argument("--threshold", type=float, default=None, help="override sos.threshold")
    ap.add_argument("--consecutive", type=int, default=None, help="override sos.consecutive")
    ap.add_argument("--cpu", action="store_true", help="run the model on the CPU (like an ordinary laptop)")
    ap.add_argument("--save-alerts", action="store_true", help="save audio around each SOS to alerts/")
    ap.add_argument("--quiet", action="store_true", help="print only SOS events, not every window")
    args = ap.parse_args()

    import sounddevice as sd
    if args.list_devices:
        devs = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
        if not devs:
            print("No microphones found. Plug in a microphone/headset, check Windows privacy settings "
                  "(Settings > Privacy > Microphone > allow desktop apps), then try again.")
        for i, d in devs:
            print(f"{i:3d}  {d['name']}  ({sd.query_hostapis(d['hostapi'])['name']}, {int(d['default_samplerate'])} Hz)")
        return

    import soxr
    import torch
    from model import load_run

    device = torch.device("cuda" if torch.cuda.is_available() and not args.cpu else "cpu")
    torch.set_num_threads(max(1, min(4, torch.get_num_threads())))   # behave like a normal laptop on CPU
    model, cfg = load_run(RUNS / args.run, device)
    d, s = cfg["data"], cfg["sos"]
    classes = d["classes"]
    sos_idx = [classes.index(c) for c in d["sos_classes"]]
    SR, W, hop_s = d["sample_rate"], int(d["window_s"] * d["sample_rate"]), d["eval_hop_s"]
    thr = args.threshold if args.threshold is not None else s["threshold"]
    k = args.consecutive if args.consecutive is not None else s["consecutive"]
    n_members = len(getattr(model, "members", [model]))

    keep_s = d["window_s"] + 2.0
    in_sr = SR
    ring = None
    stream = None
    src_name = ""

    if args.file:
        import librosa
        audio, _ = librosa.load(args.file, sr=SR, mono=True)
        src_name = f"file {args.file} ({len(audio) / SR:.1f} s)"
        if len(audio) < 2 * W:          # short clip: add quiet lead-in/out so whole windows exist around it
            audio = np.pad(audio, (W, W // 2))
            src_name += f", padded with {d['window_s']:.0f} s silence before it"
        ring = Ring(int(keep_s * SR))
        pos = {"i": 0}
    else:
        dev = int(args.device) if args.device is not None and str(args.device).isdigit() else args.device
        try:
            info = sd.query_devices(dev, "input")
        except Exception as e:
            sys.exit(f"No usable microphone ({e}). Run with --list-devices, or use --file to test with a recording.")
        try:                                           # prefer 32 kHz directly, else the device's own rate
            sd.check_input_settings(device=dev, samplerate=SR, channels=1)
        except Exception:
            in_sr = int(info["default_samplerate"])
        ring = Ring(int(keep_s * in_sr))
        src_name = f"microphone '{info['name']}' at {in_sr} Hz"

        def callback(indata, frames, t, status):
            ring.push(indata[:, 0].astype(np.float32))

        stream = sd.InputStream(device=dev, samplerate=in_sr, channels=1, dtype="float32",
                                blocksize=int(in_sr * 0.1), callback=callback)
        stream.start()

    print(f"{BOLD}Haven SOS listener{RST}  model={args.run} ({n_members} network{'s' * (n_members > 1)}, {device.type})")
    print(f"source: {src_name}")
    print(f"SOS when P(crash) or P(scream) >= {thr} in {k} of the last {k + 1} windows "
          f"(window {d['window_s']} s, every {hop_s} s). Ctrl+C to stop.\n")
    hdr = "  ".join(f"{c[:9]:>9}" for c in classes)
    if not args.quiet:
        print(f"{'time':>7}  {'level':>6}  {hdr}   top")

    recent = collections.deque(maxlen=k + 1)
    in_alert, t0, n_alerts = False, time.time(), 0
    alerts_dir = ROOT / "alerts"
    latency = collections.deque(maxlen=50)
    try:
        while True:
            tick = time.time()
            if args.file:                                 # feed the next hop of the file, like a microphone would
                n = int(hop_s * SR)
                chunk = audio[pos["i"]:pos["i"] + n]
                if len(chunk) == 0:
                    break
                ring.push(chunk)
                pos["i"] += n
                now_s = pos["i"] / SR
            else:
                now_s = time.time() - t0
            buf, filled = ring.read()
            need = int(d["window_s"] * in_sr)
            if filled < need:
                if not args.quiet:
                    print(f"\r{DIM}filling buffer {filled / in_sr:.1f}/{d['window_s']} s ...{RST}", end="", flush=True)
            else:
                win = buf[-need:]
                if in_sr != SR:
                    win = soxr.resample(win, in_sr, SR, quality="HQ")
                win = win[:W] if len(win) >= W else np.pad(win, (W - len(win), 0))
                t_inf = time.time()
                with torch.no_grad():
                    p = torch.softmax(model(torch.from_numpy(win)[None].to(device)).float(), 1)[0].cpu().numpy()
                latency.append(time.time() - t_inf)
                level = 20 * np.log10(np.sqrt(np.mean(win[-int(hop_s * SR):] ** 2)) + 1e-9)
                sos_p = float(p[sos_idx].max())
                recent.append(sos_p >= thr)
                fire = sum(recent) >= k
                top = classes[int(p.argmax())]
                if not args.quiet:
                    cells = []
                    for i, c in enumerate(classes):
                        col = (RED if i in sos_idx and p[i] >= thr else YEL if p[i] >= 0.5 else "")
                        cells.append(f"{col}{p[i]:9.2f}{RST if col else ''}")
                    print(f"\r{now_s:7.1f}  {level:6.1f}  " + "  ".join(cells) +
                          f"   {top:<10} {bar(sos_p)}", flush=True)
                if fire and not in_alert:
                    n_alerts += 1
                    which = classes[sos_idx[int(np.argmax(p[sos_idx]))]]
                    print(f"{RED}{BOLD}>>> SOS #{n_alerts} at {now_s:.1f} s: {which.upper()} detected "
                          f"(P={sos_p:.2f}){RST}", flush=True)
                    if args.save_alerts:
                        import soundfile as sf
                        alerts_dir.mkdir(exist_ok=True)
                        f = alerts_dir / f"sos_{time.strftime('%Y%m%d_%H%M%S')}_{which}.wav"
                        sf.write(f, buf[-int(keep_s * in_sr):], in_sr)
                        print(f"    saved {f}")
                    in_alert = True
                elif not fire and in_alert and not any(recent):
                    in_alert = False
                    if not args.quiet:
                        print(f"{GRN}    (SOS condition cleared){RST}")
            if not (args.file and args.fast):
                time.sleep(max(0.0, hop_s - (time.time() - tick)))
    except KeyboardInterrupt:
        pass
    finally:
        if stream is not None:
            stream.stop()
            stream.close()
    ms = 1000 * float(np.median(latency)) if latency else 0
    print(f"\nstopped. {n_alerts} SOS event(s). model time per window: {ms:.1f} ms on {device.type}.")


if __name__ == "__main__":
    main()
