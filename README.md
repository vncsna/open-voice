# Open Voice

Answer your Anki cards out loud. Open Voice records your spoken answer, compares
it with the card's reference answer using an AI model, and shows a clear diff
with feedback and suggested ratings.

![Open Voice result panel in the Anki reviewer](docs/screenshot.png)

Works with **Anki Desktop 24.04+**. Uses your own OpenRouter API key and has no
extra dependencies (no ffmpeg or portaudio).

## Install

You need two things: the add-on file and an OpenRouter API key.

### 1. Get an OpenRouter API key

1. Sign in at [openrouter.ai](https://openrouter.ai/keys).
2. Create an API key (`sk-or-...`) and add a small amount of credit.

Each recording makes one paid request. Costs depend on the model and recording
length.

### 2. Get the add-on file

1. Download this repository: click **Code → Download ZIP** on
   [GitHub](https://github.com/vncsna/open-voice), or run:

   ```bash
   git clone https://github.com/vncsna/open-voice.git
   ```

2. Unzip the folder if needed. The ready-to-install file is:

   ```text
   dist/open_voice-0.1.0.ankiaddon
   ```

<details>
<summary>Prefer to build it yourself?</summary>

Requires Python 3.

```bash
cd open-voice
python3 tools/package_addon.py
```

This rebuilds `dist/open_voice-0.1.0.ankiaddon`.
</details>

### 3. Install it in Anki

1. Open Anki Desktop.
2. Go to **Tools → Add-ons**.
3. Click **Install from file…**.
4. Choose the `.ankiaddon` file you downloaded or built.
5. Restart Anki if prompted.

### 4. Configure it

1. In Anki, go to **Tools → Add-ons → Open Voice → Config**.
2. Paste your API key into `openrouter_api_key`.
3. *(Optional)* Change `model`, `feedback_language`, or `hotkey`.
4. Click **Save**.
5. Go to **Tools → Open Voice: Test connection** to confirm it works.

Default model: `qwen/qwen3.8-omni-flash`. If it is slow, unavailable, or
inaccurate, switch `model` to `google/gemini-3.8-flash`.

## Use it

1. Open the Anki Reviewer.
2. Click the microphone button, or press your configured hotkey.
3. Speak your answer, then click stop, press the hotkey again, or wait for the
   10-minute limit.
4. Anki flips to the answer side and shows your transcript, matched and missed
   points, a coaching note, and suggested ratings.
5. Type a follow-up question in the result panel if you want the model to
   explain a missed point or expand on the card. Follow-ups use the card,
   reference answer, transcript, and grading feedback as context.
6. Click a rating button to grade the card. Nothing is rated automatically
   unless you enable `auto_rate`.

## Supported cards

Basic, reversed, and cloze cards with text work. Image-only, audio-only, and
empty cards are skipped with a message.

## Privacy and cost

- Your audio and card text (without HTML or images) are sent to OpenRouter and
  the selected model provider.
- Your API key is stored locally in Anki's add-on config, not in the webview or
  logs. For extra safety, avoid shared keys.
- Each recording costs one paid API request. Each follow-up question is a
  separate text-only request and may also incur a cost.

## Troubleshooting

- **"Test connection" fails:** Check that your key is pasted correctly and has
  OpenRouter credit.
- **Microphone does not work:** Make sure Anki has microphone permission in
  your operating system settings.
- **Feedback is poor or requests fail:** Try `google/gemini-3.8-flash` as the
  model.
- **Need details for a failure:** Check Anki's add-on log at
  `<Anki base>/logs/addons/open_voice/open_voice.log` (on Linux:
  `~/.local/share/Anki2/logs/addons/open_voice/open_voice.log`).
