// Jitsi web overrides for the Jicofo-driven stack (docker-compose.jicofo-driven.yml).
// P2P sends two-person calls around the bridge, so nothing would reach the recorder.
config.p2p = { enabled: false };
// Tests join headless; the prejoin screen would stop them.
config.prejoinConfig = { enabled: false };
// Jitsi mutes everyone after the Nth joiner by default; a muted track records silence.
config.startAudioMuted = 99999;
config.startWithAudioMuted = false;
// Host controls: "Stop recording" / "Start recording" in the moderator's menu flip
// recording.isTranscribingEnabled, which Jicofo turns into removing/adding the recorder
// connect. Only our audio recorder exists here (no Jibri): video and local recording stay off.
config.localRecording = { disable: true };
config.recordings = { recordAudioAndVideo: false };
// Tell people they are recorded, and how to opt out (prosody/mod_multitrack_participants.lua).
config.noticeMessage = 'This call is recorded. Type /norecord in the chat to keep your voice out of it.';
