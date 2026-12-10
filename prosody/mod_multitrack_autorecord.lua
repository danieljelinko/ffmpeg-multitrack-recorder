-- Flags every conference room for backend ("async") transcription, which makes
-- Jicofo tell the JVB to open its media WebSocket to jicofo.transcription.url-template
-- (here: the multitrack recorder). Clients cannot set these keys themselves.
-- Enable on the main MUC component: XMPP_MUC_MODULES=multitrack_autorecord
local is_healthcheck_room = module:require 'util'.is_healthcheck_room;

-- priority -2: after mod_room_metadata_component (-1) has created room.jitsiMetadata
module:hook('muc-room-created', function(event)
    local room = event.room;
    if is_healthcheck_room(room.jid) then return; end

    room.jitsiMetadata = room.jitsiMetadata or {};
    room.jitsiMetadata.asyncTranscription = true;
    room.jitsiMetadata.recording = room.jitsiMetadata.recording or {};
    room.jitsiMetadata.recording.isTranscribingEnabled = true;
    module:log('info', 'Flagged room %s for multitrack recording', room.jid);
end, -2);
