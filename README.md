# Open Voice (`open_voice`)

A lightweight Anki Desktop add-on that lets you answer flashcards out loud, then
compares the spoken answer against the card's reference answer using an
OpenRouter audio-native model and renders a structured diff panel.

- Default model: `qwen/qwen3.8-omni-flash`
- Fallback recommendation: `google/gemini-3.8-flash`
- Feedback language: English by default (`feedback_language: "en"`)
- Bring your own OpenRouter key; the key stays Python-side.
- No native dependencies (`ffmpeg`, `portaudio`) and no offline runtime.

![Open Voice result panel in the Anki reviewer showing a suggested rating, matched answer, coaching note, and transcript](docs/screenshot.png)

## Install

1. Build the package:

   ```bash
   python3 tools/package_addon.py
   ```

   This writes `dist/open_voice-0.1.0.ankiaddon`.

2. In Anki: **Tools → Add-ons → Install from file…** and pick the `.ankiaddon`.
3. Open **Tools → Add-ons → Open Voice → Config**, paste your OpenRouter API
   key, and optionally change the model or feedback language.
4. Run **Tools → Open Voice: Test connection**.
5. Open the Reviewer and click the mic button (or use a configured hotkey).

For development, symlink `src/` into Anki's `addons21/` directory as `open_voice`
instead of rebuilding the package each time:

```bash
ln -s "$(pwd)/src" ~/.local/share/Anki2/addons21/open_voice
```

## Reviewer behavior

1. Click the mic button and speak your answer.
2. Click stop, press the hotkey again, or reach `max_audio_seconds`.
3. The add-on stops the microphone, encodes a 16 kHz mono PCM16 WAV in
   JavaScript, and sends it to Python in chunks.
4. Python asks OpenRouter in a background `QueryOp` and flips to the answer side.
5. The panel shows the transcript, matched/missed/incorrect points, a coaching
   note, and suggested ease buttons. Clicking an ease button rates the card;
   the suggested ease is never submitted automatically unless `auto_rate` is
   explicitly enabled.

The recording flow never leaves the microphone active across cards. Starting a
new card discards in-flight results and cached audio.

## Supported cards

Basic, reversed, and cloze cards with text are supported. For cloze cards, the
active cloze answer is extracted. Image-only, audio-only, and empty cards are
skipped with an explanation.

## Privacy and cost notes

- Audio and sanitized card text (no HTML, no images) go to OpenRouter and the
  selected model provider.
- The API key is stored in Anki's add-on `meta.json` in plaintext unless you use
  the `OPENROUTER_API_KEY` environment variable override. It is never sent to
  the webview, logged, or included in the package.
- Each recording makes one paid API request. Keep `max_audio_seconds` modest.

## Development

Run the unit tests (standard library only):

```bash
python3 -m unittest discover -s tests -v
```

Useful manual tools:

```bash
# Local fake OpenRouter server
python3 tools/mock_openrouter.py --port 8765

# Build .ankiaddon
python3 tools/package_addon.py
```

Point `api_base_url` at `http://127.0.0.1:8765/api/v1` to exercise the full
pipeline without spending credits.

## Layout

```text
src/                   Add-on package (what ships in .ankiaddon)
  __init__.py          Hook registration, config, web exports
  config.py            Defaults/validation/secret redaction
  permissions.py       Qt legacy + modern microphone permission bridge
  reviewer_controller.py  Reviewer state machine, JS bridge, QueryOp grading
  audio_client.py      OpenRouter HTTP client and error mapping
  card_parser.py       HTML/cloze/sound sanitizer and unsupported detection
  grading_schema.py    Prompt, request body, response parser
  diff_renderer.py     Safe payload and escaped fallback HTML
  web/recorder.js      Mic capture, WAV encoding, chunk transport, panel UI
  web/diff_panel.css   Scoped light/dark styles
tests/                 unittest suite
tools/                 Packaging and mock server
```

## Known limitations

- Desktop Anki only (24.04+ tested target; no mobile support).
- One active recording/request per card; no silence detection (VAD).
- The audio upload uses chunked `pycmd` messages. A localhost upload fallback is
  intentionally left for Phase 0 benchmarking if this proves too slow.
- The default Qwen model has a single provider endpoint; switch to
  `google/gemini-3.8-flash` in config if it is unavailable or inaccurate.
- Pronunciation feedback is coaching only, not certified pronunciation scoring.
