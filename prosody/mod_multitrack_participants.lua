-- Reports who took part in a meeting to the recording controller when the room closes,
-- so a Jicofo-driven recording gets its track names and metadata.json without a bot in
-- the call. The occupant's MUC resource is the JVB endpoint id the recorder tags tracks with.
-- Enable on the main MUC component: XMPP_MUC_MODULES=multitrack_autorecord,multitrack_participants
local http = require 'net.http';
local json = require 'cjson.safe';
local jid = require 'util.jid';
local util = module:require 'util';
local is_healthcheck_room, is_admin = util.is_healthcheck_room, util.is_admin;

local events_url = module:get_option_string('multitrack_events_url',
    'http://controller:8080/api/events/meeting-ended');
local auth_token = module:get_option_string('multitrack_events_token', os.getenv('RECORDER_API_SECRET') or '');

local meetings = {}; -- room jid -> { started_at, participants = { [endpoint_id] = {...} } }

local function now() return os.date('!%Y-%m-%dT%H:%M:%SZ'); end

-- stanza: the presence being broadcast, when there is one (carries display-name changes)
local function note_occupant(room, occupant, stanza)
    if is_healthcheck_room(room.jid) or is_admin(occupant.bare_jid) then return; end

    local meeting = meetings[room.jid];
    if not meeting then
        meeting = { started_at = now(), participants = {} };
        meetings[room.jid] = meeting;
    end

    local endpoint_id = jid.resource(occupant.nick);
    local participant = meeting.participants[endpoint_id];
    if not participant then
        participant = { endpoint_id = endpoint_id, jid = occupant.nick, joined_at = now() };
        meeting.participants[endpoint_id] = participant;
    end

    local presence = stanza or occupant:get_presence();
    if not presence then return; end
    local display_name = presence:get_child_text('nick', 'http://jabber.org/protocol/nick');
    if display_name and display_name ~= '' then participant.display_name = display_name; end
    participant.stats_id = presence:get_child_text('stats-id') or participant.stats_id;
end

module:hook('muc-occupant-joined', function(event) note_occupant(event.room, event.occupant); end);

module:hook('muc-broadcast-presence', function(event)
    if event.occupant and event.stanza.attr.type ~= 'unavailable' then
        note_occupant(event.room, event.occupant, event.stanza);
    end
end);

-- Retries with doubling delays, so a controller restart at room close does not lose the names.
local max_attempts = module:get_option_number('multitrack_events_max_attempts', 6);

local function report_meeting(room_jid, body, n_participants, attempt)
    http.request(events_url, {
        method = 'POST', body = body,
        headers = { ['Content-Type'] = 'application/json', ['X-Auth-Token'] = auth_token },
    }, function(response, code)
        if code == 200 then
            module:log('info', 'Reported %d participants of %s to the controller', n_participants, room_jid);
        elseif attempt < max_attempts then
            local delay = math.floor(5 * 2 ^ (attempt - 1));
            module:log('warn', 'Reporting %s failed (%s), retry %d in %ds', room_jid, tostring(code), attempt, delay);
            module:add_timer(delay, function() report_meeting(room_jid, body, n_participants, attempt + 1); end);
        else
            module:log('error', 'Reporting %s to %s failed after %d attempts: %s %s',
                room_jid, events_url, attempt, tostring(code), tostring(response));
        end
    end);
end

module:hook('muc-room-destroyed', function(event)
    local room = event.room;
    local meeting = meetings[room.jid];
    meetings[room.jid] = nil;
    if not meeting then return; end

    local participants = {};
    for _, participant in pairs(meeting.participants) do table.insert(participants, participant); end

    local body = json.encode({
        room = jid.node(room.jid), meeting_id = room._data.meetingId,
        started_at = meeting.started_at, ended_at = now(), participants = participants,
    });
    report_meeting(room.jid, body, #participants, 1);
end);
