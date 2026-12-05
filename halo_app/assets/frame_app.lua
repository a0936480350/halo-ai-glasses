local data = require('data.min')
local battery = require('battery.min')
local camera = require('camera.min')
local code = require('code.min')
local plain_text = require('plain_text.min')
local text_page = require('text_page.min')

-- Colors for styled pages. The display palette is global: index 0 is
-- transparent, so lines are 1-bit sprites drawn with palette_offset = color - 1.
-- Keep in sync with PALETTE in lens.py and lensPalette in lens_text.dart.
local PALETTE = {
	{238, 241, 246}, -- 1 body text (white)
	{138, 146, 162}, -- 2 secondary text (grey)
	{64, 70, 84},    -- 3 dim (inactive page dots)
	{74, 222, 128},  -- 4 correct (green)
	{251, 146, 60},  -- 5 mistake (orange)
	{250, 204, 21},  -- 6 highlight (yellow)
	{96, 165, 250},  -- 7 theme: Describe (blue)
	{45, 212, 191},  -- 8 theme: Translate (teal)
	{167, 139, 250}, -- 9 theme: Chinese (violet)
	{251, 191, 36},  -- 10 theme: Learn (amber)
	{244, 114, 182}, -- 11 theme: Speak (pink)
}
local PALETTE_NAMES = {'WHITE', 'GREY', 'RED', 'PINK', 'DARKBROWN', 'BROWN', 'ORANGE',
	'YELLOW', 'DARKGREEN', 'GREEN', 'LIGHTGREEN'}

function set_palette()
	for i, rgb in ipairs(PALETTE) do
		pcall(frame.display.assign_color, PALETTE_NAMES[i], rgb[1], rgb[2], rgb[3])
	end
end

-- Styled page header: 0xFE, width(u16), height(u16), num_lines(u8),
-- then num_lines * [x(u16), y(u16), color(u8)]; then one sprite per line
-- (sprites are parsed exactly like text_page sprites)
function parse_styled_page(data, prev)
	if string.byte(data, 1) == 0xFE then
		local page = {num_lines = string.byte(data, 6), offsets = {}, sprites = {}}
		for i = 0, page.num_lines - 1 do
			local base = 7 + i * 5
			page.offsets[i + 1] = {
				x = string.byte(data, base) << 8 | string.byte(data, base + 1),
				y = string.byte(data, base + 2) << 8 | string.byte(data, base + 3),
				color = string.byte(data, base + 4),
			}
		end
		return page
	end
	return text_page.parse_text_page(data, prev)
end

function draw_styled_page(page)
	frame.display.clear(0x000000)
	for i, spr in ipairs(page.sprites) do
		local off = page.offsets[i]
		if off then
			local offset = math.max(0, math.min(15, off.color - 1))
			frame.display.bitmap(off.x + 1, off.y + 1, spr.width, 2 ^ spr.bpp, offset, spr.pixel_data)
		end
	end
	if frame.HARDWARE_VERSION == 'Frame' then
		frame.display.show()
	end
end

-- Phone to Frame flags
CAPTURE_SETTINGS_MSG = 0x0d
AUTO_EXP_SETTINGS_MSG = 0x0e
MANUAL_EXP_SETTINGS_MSG = 0x0f
TEXT_MSG = 0x0a
TAP_SUBS_MSG = 0x10
CLICK_SUBS_MSG = 0x11 -- Halo: phone asks to receive button clicks
HEAD_SUBS_MSG = 0x14  -- phone asks to receive head up/down gestures
TEXT_PAGE_MSG = 0x20  -- a page of text rendered as images (any language, fits the round lens)
PAGE_INFO_MSG = 0x21  -- page number to show at the bottom: (page << 4) | total
STYLED_PAGE_MSG = 0x22 -- like TEXT_PAGE_MSG, but every line has its own color (see lens.py)
REC_START_MSG = 0x30  -- start recording the microphone and stream it to the phone
REC_STOP_MSG = 0x31   -- stop recording (the last audio message is then sent)
SPK_START_MSG = 0x40  -- get the speaker ready; the phone then streams PCM audio to it
SPK_STOP_MSG = 0x41   -- stop the speaker

-- Frame to Phone flags
TAP_MSG = 0x09
CLICK_MSG = 0x0B -- Halo: button click (1=single, 2=double, 3=long)
HEAD_MSG = 0x13  -- head gesture (1=looked down, 2=looked up)
AUDIO_DATA_NON_FINAL_MSG = 0x05 -- a chunk of microphone audio
AUDIO_DATA_FINAL_MSG = 0x06     -- end of the recording

-- Head gesture thresholds in degrees of pitch.
-- TODO: check the sign and values on the real glasses (emulator: arrow keys)
HEAD_DOWN_PITCH = -25  -- below this = looking down
HEAD_UP_PITCH = -10    -- above this = looking up again (gap avoids flicker)

-- message parsers, keyed by message flag
local parsers = {}
parsers[CAPTURE_SETTINGS_MSG] = camera.parse_capture_settings
parsers[AUTO_EXP_SETTINGS_MSG] = camera.parse_auto_exp_settings
parsers[MANUAL_EXP_SETTINGS_MSG] = camera.parse_manual_exp_settings
parsers[TEXT_MSG] = plain_text.parse_plain_text
parsers[TAP_SUBS_MSG] = code.parse_code
parsers[CLICK_SUBS_MSG] = code.parse_code
parsers[HEAD_SUBS_MSG] = code.parse_code
parsers[TEXT_PAGE_MSG] = text_page.parse_text_page -- accumulates: header, then one sprite per line
parsers[PAGE_INFO_MSG] = code.parse_code
parsers[STYLED_PAGE_MSG] = parse_styled_page
parsers[REC_START_MSG] = code.parse_code
parsers[REC_STOP_MSG] = code.parse_code
parsers[SPK_START_MSG] = code.parse_code
parsers[SPK_STOP_MSG] = code.parse_code

-- parsers that build up one item from several messages get their previous state
local accumulating = {}
accumulating[TEXT_PAGE_MSG] = true
accumulating[STYLED_PAGE_MSG] = true

-- head gesture state
local head_enabled = false
local head_is_down = false

-- microphone state: 8 kHz, 16-bit mono PCM (same as the official audio_clip_pcm example)
local recording = false
local function audio_chunk_size()
	-- leave 1 byte for the message code; reads must be an even number of bytes
	local size = math.min(frame.bluetooth.max_length() - 1, 240)
	return size - size % 2
end

-- Halo (0.8.8+) passes the gesture kind ('single'/'double'/'triple') and
-- fires once per gesture; Frame passes nothing, once per tap.
local TAP_KIND_CODES = { single = 1, double = 2, triple = 3 }

function handle_tap(kind)
	local payload = string.char(TAP_MSG)
	local kind_code = kind and TAP_KIND_CODES[kind]

	if kind_code then
		payload = payload .. string.char(kind_code)
	end

	rc, err = pcall(frame.bluetooth.send, payload)

	if rc == false then
		-- send the error back on the stdout stream
		print(err)
	end
end

-- send a button click to the phone
function handle_click(kind)
	rc, err = pcall(frame.bluetooth.send, string.char(CLICK_MSG) .. string.char(kind))

	if rc == false then
		print(err)
	end
end

-- draw the current text on the display
function print_text(parsed_data)
	local i = 0
	if frame.HARDWARE_VERSION ~= "Frame" then
		-- Halo: clear old text first so messages don't overlap
		frame.display.clear(0x000000)
	end

	-- collect non-empty lines first so we can center them
	local lines = {}
	for line in parsed_data.string:gmatch("([^\n]*)\n?") do
		if line ~= "" then
			lines[#lines + 1] = line
		end
	end

	-- Halo lens is round: center each line, and center the block vertically
	local CHAR_W = 8     -- default font: about 8px per character
	local LINE_H = 20    -- line spacing
	local top = 128 - (#lines * LINE_H) // 2

	for _, line in ipairs(lines) do
		if frame.HARDWARE_VERSION == "Frame" then
			frame.display.text(line, 1, i * 60 + 1)
		else
			local x = math.max(1, (256 - #line * CHAR_W) // 2 + 1)
			frame.display.text(line, x, top + i * LINE_H, parsed_data.color)
		end
		i = i + 1
	end
	if frame.HARDWARE_VERSION == "Frame" then
		frame.display.show()
	end
end

function clear_display()
	if frame.HARDWARE_VERSION == "Frame" then
		frame.display.text(" ", 1, 1)
		frame.display.show()
	else
		-- Halo
		frame.display.clear(0x000000)
	end
	frame.sleep(0.04)
end

function show_flash()
	if frame.HARDWARE_VERSION == "Frame" then
		frame.display.bitmap(241, 191, 160, 2, 0, string.rep("\xFF", 400))
		frame.display.bitmap(311, 121, 20, 2, 0, string.rep("\xFF", 400))
		frame.display.show()
	else
		-- Halo: flash the full frame white
		frame.display.clear(0xFFFFFF)
	end
	frame.sleep(0.04)
end

-- message handlers, dispatched in arrival order by the main loop
local handlers = {}

handlers[CAPTURE_SETTINGS_MSG] = function(parsed_data)
	-- visual indicator of capture and send
	show_flash()
	local rc, err
	if frame.HARDWARE_VERSION == "Frame" then
		rc, err = pcall(camera.capture_and_send, parsed_data)
	else
		rc, err = pcall(camera.capture_and_send, {resolution = 640, quality = parsed_data.quality})
	end
	clear_display()

	if rc == false then
		print(err)
	end
end

handlers[AUTO_EXP_SETTINGS_MSG] = function(parsed_data)
	if frame.HARDWARE_VERSION == "Frame" then
		rc, err = pcall(camera.set_auto_exp_settings, parsed_data)

		if rc == false then
			print(err)
		end
	end
end

handlers[MANUAL_EXP_SETTINGS_MSG] = function(parsed_data)
	if frame.HARDWARE_VERSION == "Frame" then
		rc, err = pcall(camera.set_manual_exp_settings, parsed_data)

		if rc == false then
			print(err)
		end
	end
end

handlers[TEXT_MSG] = function(parsed_data)
	if parsed_data.string ~= nil then
		print_text(parsed_data)
	end
end

handlers[TAP_SUBS_MSG] = function(parsed_data)
	if parsed_data.value == 1 then
		-- start subscription to tap events
		print('subscribing for taps')
		frame.imu.tap_callback(handle_tap)
	else
		-- cancel subscription to tap events
		print('cancel subscription for taps')
		frame.imu.tap_callback(nil)
	end
end

handlers[CLICK_SUBS_MSG] = function(parsed_data)
	if parsed_data.value == 1 then
		print('subscribing for clicks')
		frame.button.single(function() handle_click(1) end)
		frame.button.double(function() handle_click(2) end)
		frame.button.long(function() handle_click(3) end)
	else
		print('cancel subscription for clicks')
		frame.button.single(nil)
		frame.button.double(nil)
		frame.button.long(nil)
	end
end

handlers[TEXT_PAGE_MSG] = function(page)
	-- draw only when every line of the page has arrived
	if text_page.is_complete(page) then
		frame.display.clear(0x000000)
		text_page.draw(page)
	end
end

handlers[STYLED_PAGE_MSG] = function(page)
	-- draw only when every line of the page has arrived
	if text_page.is_complete(page) then
		draw_styled_page(page)
	end
end

handlers[PAGE_INFO_MSG] = function(parsed_data)
	local page = parsed_data.value >> 4
	local total = parsed_data.value & 0x0F
	if total > 1 then
		local label = page .. '/' .. total
		frame.display.text(label, 129 - #label * 4, 226, 0x808080)
	end
end

handlers[HEAD_SUBS_MSG] = function(parsed_data)
	head_enabled = (parsed_data.value == 1)
	head_is_down = false
	print('head gestures: ' .. tostring(head_enabled))
end

handlers[REC_START_MSG] = function(parsed_data)
	local rc, err = pcall(frame.microphone.start, {sample_rate = 8000, bit_depth = 16})
	if rc then
		recording = true
	else
		print(err)
	end
end

handlers[REC_STOP_MSG] = function(parsed_data)
	-- the next read() returns nil, and send_audio() then tells the phone it is done
	pcall(frame.microphone.stop)
end

handlers[SPK_START_MSG] = function(parsed_data)
	if frame.HARDWARE_VERSION ~= "Frame" then
		local rc, err = pcall(frame.speaker.start,
			{encoder = "pcm", sample_rate = 8000, bit_depth = 16, channels = 1, volume = 80})
		if rc == false then
			print(err)
		end
	end
end

handlers[SPK_STOP_MSG] = function(parsed_data)
	if frame.HARDWARE_VERSION ~= "Frame" then
		pcall(frame.speaker.stop)
	end
end

-- send waiting microphone audio to the phone (a few chunks per loop so we keep up)
function send_audio()
	for i = 1, 20 do
		local chunk = frame.microphone.read(audio_chunk_size())
		if chunk == nil then
			-- microphone stopped: tell the phone the recording is complete
			pcall(frame.bluetooth.send, string.char(AUDIO_DATA_FINAL_MSG))
			recording = false
			return
		elseif chunk == '' then
			return
		end
		pcall(frame.bluetooth.send, string.char(AUDIO_DATA_NON_FINAL_MSG) .. chunk)
	end
end

-- check head angle and tell the phone when it changes between up and down
function check_head()
	local d = frame.imu.direction()
	if not head_is_down and d.pitch < HEAD_DOWN_PITCH then
		head_is_down = true
		pcall(frame.bluetooth.send, string.char(HEAD_MSG) .. string.char(1))
	elseif head_is_down and d.pitch > HEAD_UP_PITCH then
		head_is_down = false
		pcall(frame.bluetooth.send, string.char(HEAD_MSG) .. string.char(2))
	end
end

-- Main app loop
function app_loop()
	set_palette()
	clear_display()
	local last_batt_update = 0
	if frame.HARDWARE_VERSION ~= "Frame" then
		frame.camera.power_save(false)
	end
	print("Frame app started")

	-- app-owned state for message types that accumulate over several messages
	local state = {}

	while true do
		rc, err = pcall(
			function()
				-- process any raw data items, returns array of {flag, raw} pairs
				local items = data.process_raw_items()

				for i = 1, #items do
					local flag = items[i][1]
					local raw = items[i][2]

					if parsers[flag] then
						local parsed
						if accumulating[flag] then
							parsed = parsers[flag](raw, state[flag])
							state[flag] = parsed
						else
							parsed = parsers[flag](raw)
						end
						if handlers[flag] and parsed ~= nil then
							handlers[flag](parsed)
						end
					end
				end

				-- battery level to the phone every 60s (shown on the idle screen)
				last_batt_update = battery.send_batt_if_elapsed(last_batt_update, 60)

				if head_enabled then
					check_head()
				end

				if recording then
					send_audio()
				end

				if frame.HARDWARE_VERSION == "Frame" then
					if camera.is_auto_exp then
						camera.run_auto_exposure()
					end
				end

				-- poll faster while recording so the audio keeps flowing
				if recording then
					frame.sleep(0.02)
				else
					frame.sleep(0.1)
				end
			end
		)
		-- Catch the break signal here and clean up the display
		if rc == false then
			-- send the error back on the stdout stream
			print(err)
			clear_display()
			frame.sleep(0.04)
			break
		end
	end
end

-- run the main app loop
app_loop()
