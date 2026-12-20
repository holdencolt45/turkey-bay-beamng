-- Turkey Bay review hops. Does nothing unless
-- settings/turkey_bay_review_spots.json is present (tb-review copies a list there).
-- Heading is degrees clockwise from +Y: 0 faces +Y, 90 faces +X.
-- BeamNG vehicle forward is local -Y; spawn.safeTeleport applies the 180 deg Z
-- convention, so pass quatFromDir(desired_world_forward) like stock teleports.
-- Spot z in the file is ground + 0.6. Live terrain height wins when it agrees.
local M = {}
local logTag = 'turkeyBay_review'
local SPOTS_FILE = '/settings/turkey_bay_review_spots.json'
local LIFT = 0.6
local SPEED_LIMIT = 0.5

local armed = false
local here = false
local probe = false
local spots = nil
local index = 1
local state = 'idle'
local acc = 0
local clock = 0
local idle_logged = false
local probe_ok = true
local applied = 0

local function logf(msg)
  log('I', logTag, msg)
end

local function on_map()
  if here then return true end
  local id = getCurrentLevelIdentifier and getCurrentLevelIdentifier() or ''
  return id == 'turkey_bay'
end

local function vehicle()
  if getPlayerVehicle then return getPlayerVehicle(0) end
  return nil
end

local function spot_count(list)
  if type(list) ~= 'table' then return 0 end
  local n = 0
  while list[n + 1] ~= nil do n = n + 1 end
  return n
end

local function read_spots()
  spots = nil
  probe = false
  if not FS:fileExists(SPOTS_FILE) then return false end
  local data = jsonReadFile(SPOTS_FILE)
  if type(data) ~= 'table' then
    logf('spots file unreadable')
    return false
  end
  local list = data.spots or data
  local n = spot_count(list)
  if n < 1 then
    logf('spots file empty')
    return false
  end
  spots = list
  probe = data.probe == true
  logf(string.format('armed list=%s spots=%d probe=%s first=%s',
    tostring(data.list or 'spots'), n, tostring(probe), tostring(list[1].name)))
  return true
end

local function terrain_height(x, y)
  if not (core_terrain and core_terrain.getTerrainHeight) then return nil end
  local ok, res = pcall(function() return core_terrain.getTerrainHeight(vec3(x, y, 0)) end)
  if ok and type(res) == 'number' then return res end
  return nil
end

local function spot_z(s)
  local baked = tonumber(s.z)
  local ground = terrain_height(tonumber(s.x) or 0, tonumber(s.y) or 0)
  if ground and baked and math.abs((ground + LIFT) - baked) < 40 then
    return ground + LIFT, 'terrain'
  end
  if ground and not baked then return ground + LIFT, 'terrain' end
  if baked then return baked, 'baked' end
  if ground then return ground + LIFT, 'terrain' end
  return LIFT, 'fallback'
end

local function clear_controls(veh)
  -- No leftover driver inputs; park-equivalent via parking brake + neutral.
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 0, 2)")
  veh:queueLuaCommand("input.event('steering', 0, 2)")
  veh:queueLuaCommand("input.event('clutch', 0, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
  veh:queueLuaCommand("if controller and controller.mainController and controller.mainController.shiftToGearIndex then controller.mainController.shiftToGearIndex(0) end")
end

local function heading_quat(heading_deg)
  local rad = math.rad(heading_deg or 0)
  local dir = vec3(math.sin(rad), math.cos(rad), 0)
  if dir:length() < 0.01 then dir = vec3(0, 1, 0) end
  dir:normalize()
  -- Desired world forward. safeTeleport multiplies by quat(0,0,1,0) so the
  -- vehicle nose (local -Y) ends up along this vector.
  return quatFromDir(dir, vec3(0, 0, 1)), dir
end

local function place(i)
  local s = spots and spots[i]
  local veh = vehicle()
  if not s or not veh then return false end
  local x, y = tonumber(s.x), tonumber(s.y)
  if not x or not y then return false end
  local heading = tonumber(s.heading) or 0
  local z, how = spot_z(s)
  local q = heading_quat(heading)
  local pos = vec3(x, y, z)
  -- Stock path: reset physics (velocity/mesh), upright on ground, correct nose.
  if spawn and spawn.safeTeleport then
    spawn.safeTeleport(veh, pos, q, nil, nil, false, false, true)
  else
    -- Fallback: apply the same 180 deg Z convention as safeTeleport.
    local rot = quat(0, 0, 1, 0) * q
    veh:setPosRot(x, y, z, rot.x, rot.y, rot.z, rot.w)
    pcall(function() veh:requestReset(RESET_PHYSICS) end)
    pcall(function() veh:applyClusterVelocityScaleAdd(-1, 0, 0, 0, 0) end)
  end
  pcall(function() veh:resetBrokenFlexMesh() end)
  clear_controls(veh)
  if commands and commands.setGameCamera then commands.setGameCamera() end
  logf(string.format('PLACE %d/%d name=%s x=%.2f y=%.2f z=%.2f heading=%.1f via=%s',
    i, spot_count(spots), tostring(s.name), x, y, z, heading, how))
  return true
end

local function announce()
  local s = spots and spots[index]
  if not s then return end
  local n = spot_count(spots)
  local msg = string.format('%s  (%d/%d)   Ctrl+Left previous, Ctrl+Right next', tostring(s.name), index, n)
  if ui_message then ui_message(msg, 8, 'turkeyBay_review', 'info') end
  logf('SHOW ' .. msg)
end

local function vehicle_speed(veh)
  if not veh then return 1e9 end
  local ok, vel = pcall(function() return veh:getVelocity() end)
  if ok and vel and vel.length then return vel:length() end
  ok, vel = pcall(function()
    local x, y, z = veh:getVelocityXYZ()
    return math.sqrt(x * x + y * y + z * z)
  end)
  if ok and type(vel) == 'number' then return vel end
  return 1e9
end

local function log_vehicle(tag)
  local veh = vehicle()
  local s = spots and spots[index]
  if not veh or not s then
    logf('VEHICLE ' .. tag .. ' missing')
    probe_ok = false
    return 1e9
  end
  local pos = veh:getPosition()
  local dx = pos.x - (tonumber(s.x) or 0)
  local dy = pos.y - (tonumber(s.y) or 0)
  local dist = math.sqrt(dx * dx + dy * dy)
  local speed = vehicle_speed(veh)
  local dir = nil
  pcall(function() dir = veh:getDirectionVector() end)
  local nose = ''
  if dir then
    nose = string.format(' nose=%.3f,%.3f', dir.x, dir.y)
  end
  logf(string.format('VEHICLE %s name=%s x=%.2f y=%.2f z=%.2f target=%.2f,%.2f dist=%.2f speed=%.3f%s',
    tag, tostring(s.name), pos.x, pos.y, pos.z, tonumber(s.x) or 0, tonumber(s.y) or 0, dist, speed, nose))
  if dist > 12 then probe_ok = false end
  if speed > SPEED_LIMIT then
    logf(string.format('SPEED fail %s speed=%.3f limit=%.3f', tag, speed, SPEED_LIMIT))
    probe_ok = false
  end
  return dist
end

local function shoot(name)
  if not (screenshot and screenshot.doScreenshot) then
    logf('SHOT skip ' .. name)
    return
  end
  local ok, err = pcall(function()
    screenshot.doScreenshot(nil, nil, 'screenshots/' .. name, 'jpg')
  end)
  logf('SHOT ' .. name .. ' ' .. tostring(ok) .. ' ' .. tostring(err or ''))
end

local function log_binding()
  local acts = core_input_actions and core_input_actions.getActiveActions and core_input_actions.getActiveActions() or nil
  local next_ok = acts and acts.turkeyBay_review_next ~= nil
  local prev_ok = acts and acts.turkeyBay_review_prev ~= nil
  local control = nil
  if core_input_bindings and core_input_bindings.getControlForAction then
    control = core_input_bindings.getControlForAction('turkeyBay_review_next')
  end
  logf(string.format('INPUT next=%s prev=%s control=%s', tostring(next_ok), tostring(prev_ok), tostring(control)))
end

local function try_arm(reason)
  if not on_map() then
    armed = false
    state = 'idle'
    return
  end
  if not read_spots() then
    armed = false
    state = 'idle'
    if not idle_logged then
      logf('idle ' .. tostring(reason))
      idle_logged = true
    end
    return
  end
  idle_logged = false
  armed = true
  index = 1
  state = 'wait_vehicle'
  acc = 0
  clock = 0
  applied = 0
  probe_ok = true
  log_binding()
end

local function begin_hold(next_state)
  place(index)
  announce()
  applied = 1
  state = next_state
  acc = 0
end

local function onUpdate(dtReal, dtSim, dtRaw)
  if not armed or state == 'idle' or state == 'ready' or state == 'done' then return end
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  if dt > 0.5 then dt = 0.5 end
  acc = acc + dt
  clock = clock + dt
  if probe and clock > 300 then
    logf('RESULT review fail timeout ' .. state)
    state = 'done'
    shutdown(1)
    return
  end

  if state == 'wait_vehicle' then
    if vehicle() then
      state = 'spawn_settle'
      acc = 0
    elseif probe and acc > 120 then
      logf('RESULT review fail no vehicle')
      state = 'done'
      shutdown(1)
    end
    return
  end

  if state == 'spawn_settle' then
    if acc > 1.5 then
      begin_hold('hold')
    end
    return
  end

  -- hold / hold_next / hold_prev: re-apply once for settle, then sample at ~2s
  if state == 'hold' or state == 'hold_next' or state == 'hold_prev' then
    if acc > 0.4 and applied < 2 then
      place(index)
      applied = 2
    end
    if acc > 2.0 then
      local tag = 'spot1'
      if state == 'hold_next' then tag = 'spot2' end
      if state == 'hold_prev' then tag = 'spot1b' end
      log_vehicle(tag)
      if probe then
        if state == 'hold' then shoot('review_spot1') end
        if state == 'hold_next' then shoot('review_spot2') end
      end
      if not probe then
        state = 'ready'
        return
      end
      local ext = extensions and extensions.turkeyBay_review
      if state == 'hold' then
        logf('PROBE nextSpot ext=' .. tostring(ext ~= nil))
        if ext and ext.nextSpot then ext.nextSpot() else M.nextSpot() end
        applied = 1
        state = 'hold_next'
        acc = 0
      elseif state == 'hold_next' then
        logf('PROBE prevSpot ext=' .. tostring(ext ~= nil))
        if ext and ext.prevSpot then ext.prevSpot() else M.prevSpot() end
        applied = 1
        state = 'hold_prev'
        acc = 0
      else
        state = 'exit'
        acc = 0
      end
    end
    return
  end

  if state == 'exit' then
    if acc > 1.0 then
      logf(probe_ok and 'RESULT review ok' or 'RESULT review fail')
      state = 'done'
      shutdown(probe_ok and 0 or 1)
    end
  end
end

local function shift(delta)
  if not armed or not spots or not on_map() then return end
  local n = spot_count(spots)
  if n < 1 then return end
  index = index + delta
  if index < 1 then index = n end
  if index > n then index = 1 end
  place(index)
  announce()
  applied = 1
end

local function nextSpot()
  shift(1)
end

local function prevSpot()
  shift(-1)
end

M.onClientStartMission = function(levelPath)
  local path = tostring(levelPath or '')
  logf('mission ' .. path)
  here = path:find('/levels/turkey_bay/', 1, true) ~= nil
  try_arm('mission')
end

M.onClientEndMission = function()
  here = false
  armed = false
  state = 'idle'
  spots = nil
end

M.onExtensionLoaded = function()
  setExtensionUnloadMode(M, 'manual')
  try_arm('loaded')
end

M.onUpdate = onUpdate
M.nextSpot = nextSpot
M.prevSpot = prevSpot
return M
