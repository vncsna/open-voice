# Open Voice configuration

Open Voice records your spoken answer in the Anki Reviewer, sends the audio and
sanitized card text to an OpenRouter audio-capable model, and renders a
structured diff on the answer side.

## Required

- **`openrouter_api_key`**: your own OpenRouter API key (`sk-or-...`).
  - Get one at https://openrouter.ai/keys.
  - Anki stores add-on config in `meta.json` in plaintext. Do not use a shared
    key. For advanced setups you can instead set the `OPENROUTER_API_KEY`
    environment variable before starting Anki; it overrides the config value.
  - The key is only used by Python. It is never sent to the webview, logged,
    or included in the packaged add-on.
- **`model`**: OpenRouter model ID. Default:
  `qwen/qwen3.8-omni-flash` (native audio input, low cost).
  - If Qwen is inaccurate, slow, or unavailable, switch to
    `google/gemini-3.8-flash` (quality/reliability fallback).
  - Other documented options: `google/gemini-3.5-flash-lite`,
    `openai/gpt-audio-mini`.
  - Pin an exact model ID; avoid moving aliases and `openrouter/auto`.

Test your key from **Tools → Open Voice: Test connection**.

## Optional

- **`api_base_url`**: default `https://openrouter.ai/api/v1`.
- **`feedback_language`**: feedback, coaching, and follow-up chat language,
  default `en`. The transcript stays verbatim in the language you spoke.
- **`rubric_mode`**: `auto` (default), `strict_technical`, `conceptual`, or
  `language_recall`.
- **`max_audio_seconds`**: recording cap, default 600 (10 minutes; range 5–600).
- **`timeout_seconds`**: OpenRouter request timeout, default 600 (10 minutes; range 5–600).
- **`auto_flip_on_submit`**: flip to the answer side after stopping the
  recording, default `true`.
- **`auto_rate`**: automatically submit the suggested rating, default `false`.
  Leave off unless you explicitly want hands-free rating.
- **`hotkey`**: optional keyboard shortcut, e.g. `Alt+V`. Empty means the mic
  button is the only trigger. Do not use `Space` or `R` (Anki shortcuts).
- **`fallback_stt_*`**: reserved for a future two-stage speech-to-text
  fallback. Not used by the MVP.

## Privacy and cost

- Audio is sent to OpenRouter and the selected model provider. Review their
  data-use policies before using sensitive cards.
- Open Voice sends sanitized card text (no HTML) plus the WAV audio. It does not
  send images or the rest of your collection.
- Every recording is one paid API request. Costs depend on the selected model
  and audio length; keep `max_audio_seconds` modest.
- Each follow-up chat question sends the card text, your transcript, the
  grading feedback, and the recent chat history to OpenRouter as a text-only
  paid API request.
- Diagnostic logs are written to Anki's add-on log folder
  (`<Anki base>/logs/addons/open_voice/open_voice.log`). Audio and API keys are
  never written to the log. When the model returns malformed output, a short
  preview of that response (which may contain the transcript) is logged to help
  diagnose the failure.
