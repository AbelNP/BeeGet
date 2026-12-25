"""提示音。只在 Windows 播放；內建的聲音由程式產生，不需要音效檔。"""
import array
import io
import math
import os
import threading
import wave
from pathlib import Path

import log

RATE, MAX_BYTES = 44100, 5 * 1024**2            # 自選音效檔的大小上限
EVENTS = {"link": "ding", "file": "ding", "all": "chime", "fail": "low"}     # 各種情況預設的聲音；空字串是不播放
TONES = {                                       # 名稱：[(頻率, 開始秒數, 長度)]
    "ding": [(1319, 0, 0.35)],
    "chime": [(880, 0, 0.45), (1175, 0.16, 0.6)],
    "rise": [(784, 0, 0.3), (988, 0.12, 0.3), (1319, 0.24, 0.55)],
    "low": [(392, 0, 0.3), (294, 0.2, 0.5)],
}
_made, _busy = {}, threading.Lock()


def tone(name):
    """產生內建的聲音，回傳 16 位元單聲道的取樣。"""
    if name not in _made:
        notes = TONES[name]
        out = [0.0] * int(RATE * (max(at + long for _, at, long in notes) + 0.02))
        for freq, at, long in notes:
            first, n = int(at * RATE), int(long * RATE)
            for i in range(n):
                fade = min(1, i / 200) * math.exp(-5 * i / n) * min(1, (n - i) / 400)      # 開頭和結尾漸變，才不會有爆音
                x = 2 * math.pi * freq * i / RATE
                out[first + i] += fade * (math.sin(x) + 0.25 * math.sin(2 * x))
        top = max(map(abs, out))
        _made[name] = array.array("h", (int(v / top * 28000) for v in out))
    return _made[name]


def pack(samples, channels, rate, volume):
    """調整音量（0 到 100）後包成 wav。"""
    k = max(0, min(100, volume)) / 100
    data = io.BytesIO()
    with wave.open(data, "wb") as w:
        w.setnchannels(channels); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(array.array("h", (int(v * k) for v in samples)).tobytes())
    return data.getvalue()


def load(name, volume):
    """name 是內建聲音的名稱，或 .wav 的路徑；回傳可以播放的 wav 內容。讀不懂的檔案丟出例外。"""
    if name in TONES:
        return pack(tone(name), 1, RATE, volume)
    if os.path.getsize(name) > MAX_BYTES:
        raise ValueError("too big")
    with wave.open(str(name), "rb") as w:
        channels, wide, rate, raw = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(w.getnframes())
    raw = raw[:len(raw) - len(raw) % wide]
    if wide == 1:                               # 8 位元沒有正負號，128 是無聲
        samples = array.array("h", ((v - 128) << 8 for v in raw))
    else:                                       # 24、32 位元只取最高的 16 位元
        both = bytearray(len(raw) // wide * 2)
        both[0::2], both[1::2] = raw[wide - 2::wide], raw[wide - 1::wide]
        samples = array.array("h", bytes(both))
    if not samples:
        raise ValueError("empty")
    return pack(samples, channels, rate, volume)


def usable(name):
    """這個聲音能不能播放。"""
    try:
        return bool(load(name, 0))
    except (OSError, ValueError, EOFError, wave.Error):
        return False


def play(name, volume):
    """在背景播放；正在播放時略過，不會一直疊在一起。"""
    if not name or not volume or os.name != "nt" or not _busy.acquire(blocking=False):
        return

    def work():
        try:
            import winsound
            winsound.PlaySound(load(name, volume), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception as e:                  # 沒有音效裝置、檔案被移走：不影響下載
            log.error(f"sound {name if name in TONES else Path(name).suffix}", e)
        finally:
            _busy.release()
    threading.Thread(target=work, daemon=True).start()
