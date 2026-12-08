"""Audio di prova: voce sintetica di Windows, distanza simulata, registrazione e segmentazione."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from .core import ROOT, TESTDATA, register_file

RATE = 16000


def load(path: Path) -> np.ndarray:
    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1)
    if rate != RATE:
        t = np.arange(int(len(mono) * RATE / rate)) * rate / RATE
        mono = np.interp(t, np.arange(len(mono)), mono).astype("float32")
    return mono


def save(path: Path, samples: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(samples, -1, 1), RATE, subtype="PCM_16")


def tts(text: str, out: Path, voice: str = "Microsoft Zira Desktop") -> None:
    """Sintesi locale con le voci installate in Windows: nessun servizio esterno."""
    out.parent.mkdir(parents=True, exist_ok=True)
    txt = out.with_suffix(".txt")
    txt.write_text(text, encoding="utf-8")
    quote = lambda s: str(s).replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SelectVoice('{quote(voice)}');"
        "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
        "16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,"
        " [System.Speech.AudioFormat.AudioChannel]::Mono);"
        f"$s.SetOutputToWaveFile('{quote(out)}', $f);"
        f"$s.Speak([IO.File]::ReadAllText('{quote(txt)}', [Text.Encoding]::UTF8));"
        "$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True)
    txt.unlink()


def simulate_distance(samples: np.ndarray, metres: float, seed: int = 7) -> np.ndarray:
    """Approssimazione di un microfono lontano: riverbero, attenuazione e rumore.

    E' una simulazione, non sostituisce una registrazione vera in aula.
    """
    rng = np.random.default_rng(seed)
    drr_db = float(np.interp(metres, [1, 3, 6], [10, 0, -6]))   # rapporto diretto/riverberato
    rt60 = 0.8
    t = np.arange(int(rt60 * RATE)) / RATE
    tail = rng.standard_normal(len(t)) * np.exp(-6.9 * t / rt60)
    tail[: int(0.008 * RATE)] = 0
    tail *= np.sqrt(10 ** (-drr_db / 10) / np.sum(tail ** 2))
    tail[0] = 1.0
    size = 1
    while size < len(samples) + len(tail):
        size *= 2
    wet = np.fft.irfft(np.fft.rfft(samples, size) * np.fft.rfft(tail, size), size)[: len(samples)]
    wet *= (np.std(samples) / (np.std(wet) + 1e-9)) / max(metres, 1) ** 0.8
    noise = rng.standard_normal(len(wet))
    noise = np.convolve(noise, np.ones(4) / 4, mode="same")
    noise *= 0.0025 / (np.std(noise) + 1e-9)
    return (wet + noise).astype("float32")


def split(samples: np.ndarray, seconds: float, overlap: float) -> list[tuple[float, np.ndarray]]:
    step, size = int((seconds - overlap) * RATE), int(seconds * RATE)
    if step <= 0:
        raise ValueError("la sovrapposizione deve essere piu' corta del segmento")
    out = []
    for start in range(0, len(samples), step):
        chunk = samples[start:start + size]
        if out and len(chunk) <= int(overlap * RATE) + RATE // 2:
            break
        out.append((start / RATE, chunk))
        if start + size >= len(samples):
            break
    return out


def entry(path: Path, **info) -> None:
    register_file({"path": path.relative_to(ROOT).as_posix(), **info})


def build_synthetic_audio(lectures: dict) -> list[str]:
    made = []
    voices = ["Microsoft Zira Desktop", "Microsoft David Desktop"]
    english = [k for k, v in lectures.items() if v["language"] == "en"]
    for i, key in enumerate(english):
        out = TESTDATA / "audio" / "synthetic" / f"{key}_clean.wav"
        tts(lectures[key]["text"], out, voices[i % 2])
        entry(out, origin="synthetic", kind="lecture", lecture=key, condition="voce sintetica, pulita")
        made.append(out.name)
        if key in ("calculus", "logic"):
            for metres in (3, 6):
                far = out.with_name(f"{key}_sim{metres}m.wav")
                save(far, simulate_distance(load(out), metres))
                entry(far, origin="synthetic", kind="lecture", lecture=key,
                      condition=f"voce sintetica, {metres} m simulati")
                made.append(far.name)
    silence = TESTDATA / "audio" / "synthetic" / "silence_noise.wav"
    save(silence, (np.random.default_rng(3).standard_normal(60 * RATE) * 0.003).astype("float32"))
    entry(silence, origin="synthetic", kind="silence", condition="60 s di solo rumore")
    made.append(silence.name)
    return made


def record(lecture: str, label: str, text: str) -> Path:
    """Registra la voce dell'utente mentre legge il testo. Invio per terminare."""
    import sounddevice as sd

    print("\nLeggi ad alta voce il testo seguente:\n")
    print(text, "\n")
    input("Premi Invio per iniziare a registrare...")
    chunks: list[np.ndarray] = []
    with sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                        callback=lambda data, *_: chunks.append(data.copy())):
        input("Registrazione in corso. Premi Invio quando hai finito. ")
    samples = np.concatenate(chunks)[:, 0] if chunks else np.zeros(0, dtype="float32")
    if len(samples) < RATE * 5:
        raise SystemExit("Registrazione troppo breve: non salvata.")
    peak = float(np.max(np.abs(samples)))
    out = TESTDATA / "audio" / "self" / f"{lecture}_{label}.wav"
    save(out, samples)
    entry(out, origin="self_recorded", kind="lecture", lecture=lecture, condition=f"voce reale, {label}")
    print(f"Salvato {out.name}: {len(samples) / RATE:.0f} s, picco {peak:.2f}"
          + ("  ATTENZIONE: segnale molto debole" if peak < 0.03 else ""))
    return out
