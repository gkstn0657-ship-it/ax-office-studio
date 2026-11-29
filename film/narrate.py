"""Generate a new Windows Korean narration take from the editable recording script."""
import json
import sys
import wave
from pathlib import Path

film = Path(__file__).resolve().parent
sys.path.insert(0, str(film.parent / "office"))
from local_tts import synthesize

output = film / ".build" / "audio"
output.mkdir(parents=True, exist_ok=True)
script = json.loads((film / "audio" / "narration.json").read_text(encoding="utf-8"))
for scene in script:
    wave_path = output / (scene["key"] + ".wav")
    wave_path.write_bytes(synthesize(scene["text"]))
    with wave.open(str(wave_path)) as sound:
        scene["voice_duration"] = sound.getnframes() / sound.getframerate()
(output / "narration.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"{len(script)} Korean narration takes written to {output}")
