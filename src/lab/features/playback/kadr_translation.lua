-- MPV owns rendering and input. Only state and a toggle counter cross IPC.
local panel = mp.create_osd_overlay('ass-events')
local status, pinned, toggles = {}, false, 0
local until_time, last_key = 0, nil
local labels = {
    opening='Открываем источник', load='Загружаем модели', source='Ждём данные TorrServer',
    context='Ждём продолжение реплики', separation='Отделяем речь от фона',
    recognition='Распознаём речь', speakers='Различаем голоса',
    translation='Переводим', synthesis='Озвучиваем', mix='Сводим звук',
    preparing='Готовим озвучку', streaming='Переводим дальше',
    complete='Озвучено до конца', error='Перевод остановлен · подробности в лаборатории',
}
local function clock(t)
    local n = math.max(0, math.floor(t))
    local mmss = string.format('%02d:%02d', math.floor(n / 60) % 60, n % 60)
    return n >= 3600 and string.format('%d:%s', math.floor(n / 3600), mmss) or mmss
end

local function hide()
    if last_key then
        panel:remove()
        last_key = nil
        mp.set_property_native('user-data/kadr-lab-panel', 'hidden')
    end
end

local function render()
    local caching = mp.get_property_native('paused-for-cache', false)
    local waiting = status.waiting or caching
    if not status.active or not (waiting or pinned or mp.get_time() < until_time) then
        hide()
        return
    end
    local w, h = mp.get_osd_size()
    if not w or w <= 0 or h <= 0 then return end
    local pos = mp.get_property_number('time-pos', 0)
    local rate = math.max(.01, mp.get_property_number('speed', 1))
    local ready = status.ready_until_s or 0
    local lead = math.max(0, ready - pos) / rate
    local mode = status.mode == 'original' and 'Оригинал' or 'Русская озвучка'
    local version = tonumber(status.react)
    local title = version and string.format('КАДР  /  V%d', version) or 'КАДР'
    local phase = labels[status.phase] or labels.preparing
    if caching and status.phase ~= 'error' then phase = 'Ждём данные видео' end
    local line = waiting and phase or mode
    if pinned and not waiting then line = mode .. '  ·  ' .. phase end
    local detail
    if ready > 0 and (status.duration_s or 0) > 0 then
        detail = string.format('Готово до %s   ·   Запас %d с при %g×', clock(ready), math.floor(lead), rate)
    else
        detail = 'Подготовка звука   ·   ' .. clock(pos)
    end
    local display = pinned and 'pinned' or (waiting and 'waiting' or 'brief')
    local key = table.concat({display, w, h, title, line, detail}, '|')
    if key == last_key then return end
    -- Keep clear of the uosc title bar and leave subtitles and the seek bar free.
    local width = math.max(800, math.floor(720 * w / h))
    panel.res_x, panel.res_y = width, math.floor(width * h / w)
    local text = require('mp.assdraw').ass_new()
    text:new_event()
    text:pos(24, 72)
    text:an(7)
    text:append('{' .. '\\bord0\\shad0\\1c&H24211C&\\1a&H28&}')
    text:draw_start()
    text:round_rect_cw(0, 0, 600, 100, 10)
    text:draw_stop()
    local function row(y, size, color, content)
        text:new_event()
        text:pos(42, y)
        text:an(7)
        text:append(string.format('{\\q2\\fnSegoe UI\\fs%d\\bord0\\shad0\\1c&H%s&}', size, color))
        text:append(content)
    end
    local accent = status.phase == 'error' and '9186FF' or (waiting and '83CDF4' or 'B2E5A1')
    row(80, 17, accent, title .. '      Alt+D  звук     Alt+I  панель')
    row(104, 24, 'FFFFFF', line)
    row(138, 19, 'D4D4D4', detail)
    panel.data = text.text
    panel:update()
    last_key = key
    mp.set_property_native('user-data/kadr-lab-panel', display)
end

mp.observe_property('user-data/kadr-dubbing-status', 'native', function(_, value)
    local next_state = type(value) == 'table' and value or {}
    if next_state.mode ~= status.mode or next_state.waiting ~= status.waiting
        or next_state.generation ~= status.generation then
        until_time = mp.get_time() + 3
    end
    status = next_state
    render()
end)
mp.add_key_binding('Alt+i', 'kadr-info', function()
    if not status.active then return end
    pinned = not pinned
    until_time = 0
    render()
end)
mp.add_key_binding('Alt+d', 'kadr-sound', function()
    if not status.active or status.phase == 'opening' then return end
    toggles = toggles + 1
    mp.set_property_number('user-data/kadr-lab-toggle', toggles)
end)
mp.add_periodic_timer(.25, render)
mp.set_property_native('user-data/kadr-lab-panel', 'hidden')
