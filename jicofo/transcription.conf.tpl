
// Jicofo-driven multitrack recording (opt-in via JICOFO_TRANSCRIPTION_URL_TEMPLATE):
// the JVB streams each participant's Opus audio to this WebSocket for every room
// flagged for backend transcription (see prosody/mod_multitrack_autorecord.lua).
{{ if .Env.JICOFO_TRANSCRIPTION_URL_TEMPLATE -}}
jicofo.transcription.url-template = "{{ .Env.JICOFO_TRANSCRIPTION_URL_TEMPLATE }}"
{{ end -}}
