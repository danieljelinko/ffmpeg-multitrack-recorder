
// Jicofo-driven multitrack recording (opt-in via JICOFO_TRANSCRIPTION_URL_TEMPLATE):
// the JVB streams each participant's Opus audio to this WebSocket for every room
// flagged for backend transcription (see prosody/mod_multitrack_autorecord.lua).
// Pings stay off: the recorder sometimes answers with the wrong id, the bridge then
// declares a timeout and reconnects, and the recording splits in two (04_learnings.md).
{{ if .Env.JICOFO_TRANSCRIPTION_URL_TEMPLATE -}}
jicofo.transcription.url-template = "{{ .Env.JICOFO_TRANSCRIPTION_URL_TEMPLATE }}"
jicofo.transcription.ping.enabled = false
{{ end -}}
