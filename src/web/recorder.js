(function () {
  "use strict";

  if (window.OpenVoice && window.OpenVoice.__loaded) {
    return;
  }

  var TARGET_RATE = 16000;
  var MAX_CHUNK_CHARS = 64 * 1024;
  var MIN_RECORDING_SECONDS = 0.5;
  var state = {
    phase: "idle",
    stream: null,
    recorder: null,
    recorderChunks: [],
    scriptNode: null,
    scriptSource: null,
    scriptContext: null,
    floatChunks: [],
    timer: null,
    startedAt: 0,
    maxSeconds: 600,
    hotkey: "",
    autoFlip: true,
    cardId: null,
    nonce: null,
    session: null,
    hotkeyHandler: null,
    lastPayload: null,
    dismissed: false,
    chatMessages: [],
    chatBusy: false,
    root: null,
    button: null,
    status: null,
    panel: null
  };

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function ensureRoot() {
    if (state.root && document.body.contains(state.root)) {
      return state.root;
    }
    var root = document.getElementById("openvoice-root");
    if (!root) {
      root = el("div");
      root.id = "openvoice-root";
      root.setAttribute("data-ov-root", "1");
      document.body.appendChild(root);
    }
    state.root = root;

    var panel = root.querySelector(".ov-panel-host");
    if (!panel) {
      panel = el("div", "ov-panel-host");
      panel.setAttribute("aria-live", "polite");
      root.appendChild(panel);
    }
    state.panel = panel;

    var bar = root.querySelector(".ov-controls");
    if (!bar) {
      bar = el("div", "ov-controls");
      root.appendChild(bar);
    }

    var button = root.querySelector(".ov-mic-button");
    if (!button) {
      button = el("button", "ov-mic-button");
      button.type = "button";
      button.setAttribute("aria-label", "Record an answer with Open Voice");
      button.title = "Open Voice: record answer";
      button.addEventListener("click", function (event) {
        event.preventDefault();
        toggleRecording();
      });
      bar.appendChild(button);
    }
    state.button = button;

    var status = root.querySelector(".ov-status");
    if (!status) {
      status = el("span", "ov-status");
      status.setAttribute("aria-hidden", "true");
      bar.appendChild(status);
    }
    state.status = status;

    updateControls();
    return root;
  }

  function updateControls() {
    if (!state.button) {
      return;
    }
    var recording = state.phase === "recording";
    var busy = state.phase === "requesting" || state.phase === "encoding" || state.phase === "grading";
    state.button.classList.toggle("is-recording", recording);
    state.button.classList.toggle("is-busy", busy);
    state.button.disabled = state.phase === "requesting" || state.phase === "encoding";
    state.button.textContent = recording ? "■" : "🎤";
    state.button.title = recording ? "Stop and grade this answer" : "Record answer";
    if (state.status) {
      if (recording) {
        state.status.textContent = elapsedLabel();
      } else if (state.phase === "grading") {
        state.status.textContent = "Grading…";
      } else if (state.phase === "encoding") {
        state.status.textContent = "Preparing…";
      } else if (state.phase === "requesting") {
        state.status.textContent = "Mic…";
      } else {
        state.status.textContent = "";
      }
    }
  }

  function setPhase(phase) {
    state.phase = phase;
    updateControls();
  }

  function elapsedSeconds() {
    if (!state.startedAt) {
      return 0;
    }
    return (performance.now() - state.startedAt) / 1000;
  }

  function elapsedLabel() {
    var seconds = Math.min(state.maxSeconds, Math.floor(elapsedSeconds()));
    return seconds + "s / " + state.maxSeconds + "s";
  }

  function tick() {
    if (state.phase !== "recording") {
      return;
    }
    if (elapsedSeconds() >= state.maxSeconds) {
      stopRecording(true);
      return;
    }
    updateControls();
  }

  function makeNonce() {
    var bytes = new Uint8Array(12);
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(bytes);
    } else {
      for (var i = 0; i < bytes.length; i += 1) {
        bytes[i] = Math.floor(Math.random() * 256);
      }
    }
    var out = "";
    for (var j = 0; j < bytes.length; j += 1) {
      out += ("0" + bytes[j].toString(16)).slice(-2);
    }
    return out + "-" + Date.now().toString(36);
  }

  function parseBridgeReply(raw) {
    if (raw === null || raw === undefined || raw === false || raw === "") {
      return { ok: true };
    }
    if (typeof raw === "object") {
      return raw;
    }
    var text = String(raw);
    try {
      var first = JSON.parse(text);
      if (typeof first === "string") {
        try {
          return JSON.parse(first);
        } catch (innerError) {
          return { ok: true };
        }
      }
      if (first && typeof first === "object") {
        return first;
      }
    } catch (error) {
      /* ignore malformed reply */
    }
    return { ok: true };
  }

  function send(message) {
    return new Promise(function (resolve) {
      if (typeof window.pycmd !== "function") {
        resolve({ ok: false, error: "The Anki bridge is unavailable." });
        return;
      }
      var settles = false;
      var timer = null;

      function finish(raw) {
        if (settles) {
          return;
        }
        settles = true;
        if (timer) {
          window.clearTimeout(timer);
        }
        resolve(parseBridgeReply(raw));
      }

      timer = window.setTimeout(function () {
        finish(null);
      }, 10000);

      try {
        var returned = window.pycmd(JSON.stringify(message), finish);
        if (returned !== false) {
          finish(returned);
        }
      } catch (error) {
        finish(null);
      }
    });
  }

  function stopTracks() {
    if (state.stream) {
      state.stream.getTracks().forEach(function (track) {
        try {
          track.stop();
        } catch (error) {
          /* ignore */
        }
      });
    }
    state.stream = null;
  }

  function clearTimer() {
    if (state.timer) {
      window.clearInterval(state.timer);
      state.timer = null;
    }
  }

  function abortRecording() {
    clearTimer();
    if (state.recorder && state.recorder.state !== "inactive") {
      try {
        state.recorder.onstop = null;
        state.recorder.stop();
      } catch (error) {
        /* ignore */
      }
    }
    state.recorder = null;
    state.recorderChunks = [];
    if (state.scriptNode) {
      try {
        state.scriptNode.disconnect();
      } catch (error) {
        /* ignore */
      }
    }
    if (state.scriptSource) {
      try {
        state.scriptSource.disconnect();
      } catch (error) {
        /* ignore */
      }
    }
    if (state.scriptContext) {
      try {
        state.scriptContext.close();
      } catch (error) {
        /* ignore */
      }
    }
    state.scriptNode = null;
    state.scriptSource = null;
    state.scriptContext = null;
    state.floatChunks = [];
    stopTracks();
    state.startedAt = 0;
    state.nonce = null;
    state.session = null;
  }

  function toggleRecording() {
    if (state.phase === "recording") {
      stopRecording(true);
      return;
    }
    if (state.phase === "requesting" || state.phase === "encoding") {
      return;
    }
    startRecording();
  }

  function permissionMessage(error) {
    var name = error && error.name ? error.name : "";
    if (name === "NotAllowedError" || name === "PermissionDeniedError") {
      return "Microphone permission was denied. Allow microphone access for Anki in your OS settings, then try again.";
    }
    if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      return "No microphone was found. Connect a microphone and try again.";
    }
    if (name === "NotReadableError" || name === "TrackStartError") {
      return "The microphone is busy in another app. Close it and try again.";
    }
    if (name === "SecurityError") {
      return "Microphone access needs a secure reviewer context. Try restarting Anki.";
    }
    return "Could not start the microphone: " + (error && error.message ? error.message : "unknown error");
  }

  function startRecording() {
    ensureRoot();
    hidePanel();
    state.dismissed = false;
    state.session = makeNonce();
    state.nonce = state.session;
    var session = state.session;
    setPhase("requesting");

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      state.session = null;
      state.nonce = null;
      setPhase("idle");
      showErrorPayload({
        state: "error",
        error: "This Anki webview does not expose microphone capture.",
        retryable: false
      });
      return;
    }

    send({ openvoice: "mic-request" })
      .then(function (response) {
        if (state.session !== session || state.phase !== "requesting") {
          return null;
        }
        if (response && response.ok === false) {
          throw new Error(response.error || "The Anki bridge is unavailable.");
        }
        return navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: false,
            noiseSuppression: false,
            autoGainControl: false
          }
        });
      })
      .then(function (stream) {
        if (!stream) {
          return;
        }
        if (state.session !== session || state.phase !== "requesting") {
          stream.getTracks().forEach(function (track) {
            try {
              track.stop();
            } catch (error) {
              /* ignore */
            }
          });
          return;
        }
        state.stream = stream;
        state.startedAt = performance.now();
        state.floatChunks = [];
        state.recorderChunks = [];

        if (typeof window.MediaRecorder === "function") {
          startMediaRecorder(stream);
        } else {
          startScriptProcessor(stream);
        }

        setPhase("recording");
        state.timer = window.setInterval(tick, 200);
        updateControls();
      })
      .catch(function (error) {
        if (state.session !== session) {
          return;
        }
        stopTracks();
        state.session = null;
        state.nonce = null;
        setPhase("idle");
        showErrorPayload({
          state: "error",
          error: permissionMessage(error),
          retryable: true
        });
      });
  }

  function startMediaRecorder(stream) {
    var recorder = new window.MediaRecorder(stream);
    state.recorder = recorder;
    recorder.ondataavailable = function (event) {
      if (event.data && event.data.size > 0) {
        state.recorderChunks.push(event.data);
      }
    };
    recorder.onstop = function () {
      finalizeMediaRecorder();
    };
    recorder.start(250);
  }

  function startScriptProcessor(stream) {
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      setPhase("idle");
      showErrorPayload({
        state: "error",
        error: "This webview cannot encode audio. Update Anki and try again.",
        retryable: false
      });
      stopTracks();
      return;
    }
    var context = new AudioCtx();
    var source = context.createMediaStreamSource(stream);
    var processor = context.createScriptProcessor(4096, 1, 1);
    processor.onaudioprocess = function (event) {
      var data = event.inputBuffer.getChannelData(0);
      state.floatChunks.push(new Float32Array(data));
    };
    source.connect(processor);
    processor.connect(context.destination);
    state.scriptContext = context;
    state.scriptSource = source;
    state.scriptNode = processor;
  }

  function stopRecording(submit) {
    if (state.phase !== "recording" && state.phase !== "requesting") {
      return;
    }
    clearTimer();
    setPhase("encoding");
    stopTracks();

    if (state.recorder && state.recorder.state !== "inactive") {
      state.recorder.onstop = function () {
        finalizeMediaRecorder(submit);
      };
      try {
        state.recorder.stop();
      } catch (error) {
        finalizeMediaRecorder(submit);
      }
      return;
    }

    if (state.scriptNode) {
      finalizeScriptProcessor(submit);
      return;
    }

    state.session = null;
    state.nonce = null;
    setPhase("idle");
  }

  function finalizeMediaRecorder(submit) {
    var chunks = state.recorderChunks.slice();
    var mime = (state.recorder && state.recorder.mimeType) || "audio/webm";
    var duration = elapsedSeconds();
    state.recorder = null;
    state.recorderChunks = [];
    state.startedAt = 0;

    if (!submit) {
      setPhase("idle");
      return;
    }
    if (duration < MIN_RECORDING_SECONDS) {
      setPhase("idle");
      showErrorPayload({ state: "error", error: "Recording was too short — try again.", retryable: true });
      return;
    }
    if (!chunks.length) {
      setPhase("idle");
      showErrorPayload({ state: "error", error: "No audio was captured. Try again.", retryable: true });
      return;
    }

    var session = state.session;
    var blob = new Blob(chunks, { type: mime });
    blob
      .arrayBuffer()
      .then(function (buffer) {
        return decodeToWav(buffer);
      })
      .then(function (wav) {
        if (state.session !== session || state.phase !== "encoding") {
          return null;
        }
        return uploadWav(wav, session);
      })
      .catch(function (error) {
        if (state.session !== session) {
          return;
        }
        setPhase("idle");
        showErrorPayload({
          state: "error",
          error: "Could not encode the recording: " + (error && error.message ? error.message : "unknown error"),
          retryable: true
        });
      });
  }

  function finalizeScriptProcessor(submit) {
    var chunks = state.floatChunks.slice();
    var sampleRate = (state.scriptContext && state.scriptContext.sampleRate) || 48000;
    var duration = elapsedSeconds();
    state.floatChunks = [];
    state.startedAt = 0;
    if (state.scriptNode) {
      try {
        state.scriptNode.disconnect();
      } catch (error) {
        /* ignore */
      }
    }
    if (state.scriptSource) {
      try {
        state.scriptSource.disconnect();
      } catch (error) {
        /* ignore */
      }
    }
    if (state.scriptContext) {
      try {
        state.scriptContext.close();
      } catch (error) {
        /* ignore */
      }
    }
    state.scriptNode = null;
    state.scriptSource = null;
    state.scriptContext = null;

    if (!submit) {
      setPhase("idle");
      return;
    }
    if (duration < MIN_RECORDING_SECONDS) {
      setPhase("idle");
      showErrorPayload({ state: "error", error: "Recording was too short — try again.", retryable: true });
      return;
    }
    if (!chunks.length) {
      setPhase("idle");
      showErrorPayload({ state: "error", error: "No audio was captured. Try again.", retryable: true });
      return;
    }

    var total = 0;
    chunks.forEach(function (chunk) {
      total += chunk.length;
    });
    var merged = new Float32Array(total);
    var offset = 0;
    chunks.forEach(function (chunk) {
      merged.set(chunk, offset);
      offset += chunk.length;
    });

    var session = state.session;
    uploadWav(encodeWav(merged, sampleRate, TARGET_RATE), session).catch(function (error) {
      if (state.session !== session) {
        return;
      }
      setPhase("idle");
      showErrorPayload({
        state: "error",
        error: "Could not encode the recording: " + (error && error.message ? error.message : "unknown error"),
        retryable: true
      });
    });
  }

  function decodeToWav(arrayBuffer) {
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      throw new Error("Audio decoding is unavailable.");
    }
    var context = new AudioCtx();
    return context
      .decodeAudioData(arrayBuffer.slice(0))
      .then(function (audioBuffer) {
        var wav = encodeWav(audioBuffer.getChannelData(0), audioBuffer.sampleRate, TARGET_RATE);
        context.close();
        return wav;
      })
      .catch(function (error) {
        try {
          context.close();
        } catch (closeError) {
          /* ignore */
        }
        throw error;
      });
  }

  function downsample(input, fromRate, toRate) {
    if (fromRate === toRate) {
      return input;
    }
    var ratio = fromRate / toRate;
    var length = Math.max(1, Math.round(input.length / ratio));
    var output = new Float32Array(length);
    for (var i = 0; i < length; i += 1) {
      var position = i * ratio;
      var index = Math.floor(position);
      var fraction = position - index;
      var first = input[index] || 0;
      var second = input[index + 1] !== undefined ? input[index + 1] : first;
      output[i] = first + (second - first) * fraction;
    }
    return output;
  }

  function encodeWav(samples, fromRate, toRate) {
    var pcm = downsample(samples, fromRate, toRate);
    var buffer = new ArrayBuffer(44 + pcm.length * 2);
    var view = new DataView(buffer);
    writeString(view, 0, "RIFF");
    view.setUint32(4, 36 + pcm.length * 2, true);
    writeString(view, 8, "WAVE");
    writeString(view, 12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, toRate, true);
    view.setUint32(28, toRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(view, 36, "data");
    view.setUint32(40, pcm.length * 2, true);
    var offset = 44;
    for (var i = 0; i < pcm.length; i += 1) {
      var sample = Math.max(-1, Math.min(1, pcm[i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
    return new Uint8Array(buffer);
  }

  function writeString(view, offset, value) {
    for (var i = 0; i < value.length; i += 1) {
      view.setUint8(offset + i, value.charCodeAt(i));
    }
  }

  function bytesToBase64(bytes) {
    var binary = "";
    var step = 0x8000;
    for (var i = 0; i < bytes.length; i += step) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
    }
    return window.btoa(binary);
  }

  function uploadWav(wav, session) {
    if (state.session !== session || state.phase !== "encoding") {
      return Promise.resolve();
    }
    var base64 = bytesToBase64(wav);
    var total = Math.ceil(base64.length / MAX_CHUNK_CHARS) || 1;
    var nonce = state.nonce || session;
    state.nonce = nonce;
    var index = 0;

    function next() {
      if (state.session !== session || state.nonce !== nonce) {
        return Promise.resolve();
      }
      if (index >= total) {
        setPhase("grading");
        return Promise.resolve();
      }
      var chunkIndex = index;
      var start = chunkIndex * MAX_CHUNK_CHARS;
      var data = base64.slice(start, start + MAX_CHUNK_CHARS);
      return send({
        openvoice: "audio-chunk",
        nonce: nonce,
        index: chunkIndex,
        total: total,
        data: data
      }).then(function (response) {
        if (state.session !== session || state.nonce !== nonce) {
          return Promise.resolve();
        }
        index = chunkIndex + 1;
        if (response && response.ok === false) {
          setPhase("idle");
          showErrorPayload({
            state: "error",
            error: response.error || "The recording could not be sent.",
            retryable: true
          });
          return Promise.resolve();
        }
        return new Promise(function (resolve) {
          window.setTimeout(resolve, 0);
        }).then(next);
      });
    }

    return next();
  }

  function clearPanel() {
    if (state.panel) {
      state.panel.textContent = "";
      state.panel.classList.remove("is-visible");
    }
  }

  function hidePanel() {
    clearPanel();
  }

  function panelHeader(title, withClose) {
    var header = el("div", "ov-panel-header");
    header.appendChild(el("span", "ov-panel-title", title));
    if (withClose) {
      var close = el("button", "ov-icon-button", "×");
      close.type = "button";
      close.setAttribute("aria-label", "Dismiss Open Voice result");
      close.addEventListener("click", function (event) {
        event.preventDefault();
        dismiss();
      });
      header.appendChild(close);
    }
    return header;
  }

  function listSection(title, items, className) {
    if (!items || !items.length) {
      return null;
    }
    var section = el("section", "ov-section " + className);
    section.appendChild(el("h4", "ov-section-title", title));
    var list = el("ul", "ov-list");
    items.forEach(function (item) {
      list.appendChild(el("li", "ov-list-item", item));
    });
    section.appendChild(list);
    return section;
  }

  function showPanel() {
    ensureRoot();
    state.panel.classList.add("is-visible");
  }

  function chatControls() {
    if (!state.panel) {
      return null;
    }
    return {
      messages: state.panel.querySelector(".ov-chat-messages"),
      input: state.panel.querySelector(".ov-chat-input"),
      button: state.panel.querySelector(".ov-chat-send"),
      status: state.panel.querySelector(".ov-chat-status")
    };
  }

  function renderChatMessages() {
    var controls = chatControls();
    if (!controls || !controls.messages) {
      return;
    }
    controls.messages.textContent = "";
    state.chatMessages.forEach(function (message) {
      var bubble = el(
        "div",
        "ov-chat-message " + (message.role === "user" ? "ov-chat-user" : "ov-chat-assistant")
      );
      if (message.error) {
        bubble.classList.add("ov-chat-error");
      }
      if (message.pending) {
        bubble.classList.add("ov-chat-pending");
      }
      bubble.textContent = String(message.content || "");
      controls.messages.appendChild(bubble);
    });
    controls.messages.scrollTop = controls.messages.scrollHeight;
  }

  function updateChatControls() {
    var controls = chatControls();
    if (!controls) {
      return;
    }
    if (controls.input) {
      controls.input.disabled = state.chatBusy;
    }
    if (controls.button) {
      controls.button.disabled = state.chatBusy;
    }
    if (controls.status) {
      controls.status.textContent = state.chatBusy ? "Thinking…" : "";
    }
  }

  function submitChatQuestion() {
    if (state.chatBusy) {
      return;
    }
    var controls = chatControls();
    if (!controls || !controls.input) {
      return;
    }
    var question = controls.input.value.trim();
    if (!question) {
      return;
    }
    controls.input.value = "";
    state.chatBusy = true;
    updateChatControls();
    send({ openvoice: "chat", question: question }).then(function (response) {
      if (response && response.ok === false) {
        state.chatBusy = false;
        state.chatMessages.push({ role: "user", content: question });
        state.chatMessages.push({
          role: "assistant",
          content: response.error || "The follow-up could not be sent.",
          error: true
        });
        renderChatMessages();
        updateChatControls();
      }
    });
  }

  function buildChatSection(panel) {
    var section = el("section", "ov-chat");
    section.appendChild(el("h4", "ov-chat-title", "Follow-up questions"));
    var messages = el("div", "ov-chat-messages");
    messages.setAttribute("aria-live", "polite");
    section.appendChild(messages);

    var form = el("div", "ov-chat-form");
    var input = el("input", "ov-chat-input");
    input.type = "text";
    input.maxLength = 2000;
    input.placeholder = "Ask a follow-up…";
    input.setAttribute("aria-label", "Follow-up question");
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        submitChatQuestion();
      }
    });
    var button = el("button", "ov-chat-send ov-button", "Ask");
    button.type = "button";
    button.addEventListener("click", function (event) {
      event.preventDefault();
      submitChatQuestion();
    });
    form.appendChild(input);
    form.appendChild(button);
    section.appendChild(form);

    var status = el("div", "ov-chat-status ov-muted");
    section.appendChild(status);

    panel.appendChild(section);
    renderChatMessages();
    updateChatControls();
  }

  function removePendingChatMessage() {
    for (var i = state.chatMessages.length - 1; i >= 0; i -= 1) {
      if (state.chatMessages[i].pending) {
        state.chatMessages.splice(i, 1);
        return;
      }
    }
  }

  function chatUpdate(payload) {
    if (!payload || typeof payload !== "object") {
      return;
    }
    if (payload.card_id !== undefined && payload.card_id !== null && state.cardId !== null) {
      if (Number(payload.card_id) !== Number(state.cardId)) {
        return;
      }
    }
    if (payload.state === "pending") {
      state.chatBusy = true;
      if (payload.question) {
        state.chatMessages.push({ role: "user", content: String(payload.question) });
      }
      state.chatMessages.push({ role: "assistant", content: "Thinking…", pending: true });
    } else if (payload.state === "ready") {
      state.chatBusy = false;
      removePendingChatMessage();
      state.chatMessages.push({
        role: "assistant",
        content: String(payload.answer || "")
      });
    } else if (payload.state === "error") {
      state.chatBusy = false;
      removePendingChatMessage();
      state.chatMessages.push({
        role: "assistant",
        content: String(payload.error || "Follow-up failed."),
        error: true
      });
    } else {
      return;
    }
    renderChatMessages();
    updateChatControls();
  }

  function showPayload(payload) {
    if (!payload || typeof payload !== "object") {
      return;
    }
    if (payload.card_id !== undefined && payload.card_id !== null && state.cardId !== null) {
      if (Number(payload.card_id) !== Number(state.cardId)) {
        return;
      }
    }
    if (payload.state === "pending") {
      state.dismissed = false;
    } else if (state.dismissed) {
      return;
    }
    state.lastPayload = payload;
    ensureRoot();
    clearPanel();
    showPanel();

    if (payload.state === "pending") {
      state.chatMessages = [];
      state.chatBusy = false;
      var pending = el("div", "ov-panel ov-state-pending");
      pending.appendChild(panelHeader("Open Voice", true));
      var row = el("div", "ov-pending-row");
      row.appendChild(el("span", "ov-spinner"));
      row.appendChild(el("span", "ov-muted", "Grading your answer…"));
      pending.appendChild(row);
      state.panel.appendChild(pending);
      setPhase("grading");
      return;
    }

    if (payload.state === "unsupported") {
      var unsupported = el("div", "ov-panel ov-state-unsupported");
      unsupported.appendChild(panelHeader("Open Voice", true));
      unsupported.appendChild(
        el("p", "ov-message", payload.unsupported_reason || "This card cannot be graded.")
      );
      state.panel.appendChild(unsupported);
      setPhase("idle");
      return;
    }

    if (payload.state === "error") {
      var errorPanel = el("div", "ov-panel ov-state-error");
      errorPanel.appendChild(panelHeader("Open Voice", true));
      errorPanel.appendChild(el("p", "ov-message", payload.error || "Grading failed."));
      var actions = el("div", "ov-actions");
      if (payload.retryable) {
        var retry = el("button", "ov-button", "Retry");
        retry.type = "button";
        retry.addEventListener("click", function (event) {
          event.preventDefault();
          send({ openvoice: "retry" });
        });
        actions.appendChild(retry);
      }
      var dismissButton = el("button", "ov-button ov-secondary", "Dismiss");
      dismissButton.type = "button";
      dismissButton.addEventListener("click", function (event) {
        event.preventDefault();
        dismiss();
      });
      actions.appendChild(dismissButton);
      errorPanel.appendChild(actions);
      state.panel.appendChild(errorPanel);
      setPhase("idle");
      return;
    }

    var panel = el("div", "ov-panel ov-state-ready");
    panel.appendChild(panelHeader("Open Voice", true));

    var ratingRow = el("div", "ov-rating-row");
    ratingRow.appendChild(
      el("span", "ov-rating-label", "Suggested: " + (payload.suggested_rating_label || "Good"))
    );
    var ratingButtons = el("div", "ov-rating-buttons");
    [
      [1, "Again"],
      [2, "Hard"],
      [3, "Good"],
      [4, "Easy"]
    ].forEach(function (entry) {
      var ease = entry[0];
      var button = el("button", "ov-rating-button", entry[1]);
      button.type = "button";
      if (Number(payload.suggested_rating) === ease) {
        button.classList.add("is-suggested");
      }
      button.addEventListener("click", function (event) {
        event.preventDefault();
        send({ openvoice: "rate", ease: ease });
      });
      ratingButtons.appendChild(button);
    });
    ratingRow.appendChild(ratingButtons);
    panel.appendChild(ratingRow);

    var matched = listSection("Matched", payload.matched, "ov-matched");
    var missed = listSection("Missed", payload.missed, "ov-missed");
    var incorrect = listSection("Incorrect", payload.incorrect, "ov-incorrect");
    if (matched) {
      panel.appendChild(matched);
    }
    if (missed) {
      panel.appendChild(missed);
    }
    if (incorrect) {
      panel.appendChild(incorrect);
    }

    if (payload.coaching_note) {
      var coaching = el("p", "ov-coaching");
      coaching.appendChild(el("strong", "ov-coaching-label", "Coaching: "));
      coaching.appendChild(document.createTextNode(payload.coaching_note));
      panel.appendChild(coaching);
    }

    if (payload.transcript) {
      var details = el("details", "ov-transcript");
      details.appendChild(el("summary", "ov-transcript-summary", "Transcript"));
      details.appendChild(el("p", "ov-transcript-text", payload.transcript));
      panel.appendChild(details);
    }

    buildChatSection(panel);

    var footer = el("div", "ov-actions");
    var footerDismiss = el("button", "ov-button ov-secondary", "Dismiss");
    footerDismiss.type = "button";
    footerDismiss.addEventListener("click", function (event) {
      event.preventDefault();
      dismiss();
    });
    footer.appendChild(footerDismiss);
    panel.appendChild(footer);

    state.panel.appendChild(panel);
    setPhase("idle");
  }

  function showErrorPayload(payload) {
    showPayload({
      state: "error",
      error: payload.error || "Something went wrong.",
      retryable: payload.retryable !== false,
      card_id: state.cardId
    });
  }

  function reset() {
    abortRecording();
    state.lastPayload = null;
    state.dismissed = false;
    state.chatMessages = [];
    state.chatBusy = false;
    clearPanel();
    setPhase("idle");
    updateControls();
  }

  function stopAndSubmit() {
    if (state.phase === "recording") {
      stopRecording(true);
    } else if (state.phase === "requesting") {
      abortRecording();
      setPhase("idle");
    }
  }

  function answerShown() {
    if (state.phase === "grading" || state.phase === "encoding") {
      showPanel();
    }
  }

  function dismiss() {
    state.dismissed = true;
    hidePanel();
    if (state.phase === "grading" || state.phase === "encoding") {
      send({ openvoice: "cancel" });
    }
    if (state.phase === "grading") {
      setPhase("idle");
    }
  }

  function parseHotkey(value) {
    if (!value || typeof value !== "string") {
      return null;
    }
    var parts = value.split("+").map(function (part) {
      return part.trim();
    }).filter(Boolean);
    if (!parts.length) {
      return null;
    }
    var key = parts.pop();
    var modifiers = { ctrl: false, alt: false, shift: false, meta: false };
    parts.forEach(function (part) {
      var lower = part.toLowerCase();
      if (lower === "ctrl" || lower === "control") {
        modifiers.ctrl = true;
      } else if (lower === "alt" || lower === "option") {
        modifiers.alt = true;
      } else if (lower === "shift") {
        modifiers.shift = true;
      } else if (lower === "meta" || lower === "cmd" || lower === "command") {
        modifiers.meta = true;
      }
    });
    return { key: key.toLowerCase(), modifiers: modifiers };
  }

  function isTypingTarget(target) {
    if (!target || !target.tagName) {
      return false;
    }
    var tag = target.tagName.toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") {
      return true;
    }
    return Boolean(target.isContentEditable);
  }

  function bindHotkey(value) {
    if (state.hotkeyHandler) {
      document.removeEventListener("keydown", state.hotkeyHandler, true);
      state.hotkeyHandler = null;
    }
    state.hotkey = value || "";
    var parsed = parseHotkey(state.hotkey);
    if (!parsed) {
      return;
    }
    state.hotkeyHandler = function (event) {
      if (event.repeat || event.isComposing || isTypingTarget(event.target)) {
        return;
      }
      var key = String(event.key || "").toLowerCase();
      if (key !== parsed.key) {
        return;
      }
      if (
        Boolean(event.ctrlKey) !== parsed.modifiers.ctrl ||
        Boolean(event.altKey) !== parsed.modifiers.alt ||
        Boolean(event.shiftKey) !== parsed.modifiers.shift ||
        Boolean(event.metaKey) !== parsed.modifiers.meta
      ) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      toggleRecording();
    };
    document.addEventListener("keydown", state.hotkeyHandler, true);
  }

  function configure(settings) {
    if (!settings || typeof settings !== "object") {
      return;
    }
    if (settings.maxAudioSeconds) {
      state.maxSeconds = Math.max(5, Math.min(600, Number(settings.maxAudioSeconds) || 600));
    }
    if (settings.cardId !== undefined) {
      state.cardId = settings.cardId;
    }
    if (settings.autoFlipOnSubmit !== undefined) {
      state.autoFlip = Boolean(settings.autoFlipOnSubmit);
    }
    bindHotkey(settings.hotkey || "");
    ensureRoot();
    updateControls();
  }

  window.OpenVoice = {
    __loaded: true,
    configure: configure,
    reset: reset,
    stopAndSubmit: stopAndSubmit,
    showPayload: showPayload,
    showResult: showPayload,
    showPending: showPayload,
    showError: showErrorPayload,
    chatUpdate: chatUpdate,
    answerShown: answerShown,
    dismiss: dismiss,
    toggleRecording: toggleRecording,
    getState: function () {
      return state.phase;
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", ensureRoot);
  } else {
    ensureRoot();
  }
})();
