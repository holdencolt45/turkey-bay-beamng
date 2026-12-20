-- Short retest: push the D-Series south into the invisible south wall.
-- The first drive started on the inland face of the berm and rolled north.
local M = {}
local logTag = 'pass3'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local armed = false
local min_y = 9999
local start_y = nil
local shot = false

local function logf(msg)
  log('I', logTag, msg)
end

local function vehicle()
  return getPlayerVehicle and getPlayerVehicle(0) or nil
end

local function arm_walls()
  if armed then return end
  armed = true
  local names = scenetree.findClassObjects('TSStatic') or {}
  local n = 0
  for _, name in ipairs(names) do
    if type(name) == 'string' and name:sub(1, 8) == 'tb_wall_' then
      local o = scenetree.findObject(name)
      if o then
        o:setField('collisionType', 0, 'Collision Mesh')
        o:setField('decalType', 0, 'Collision Mesh')
        o:setField('isRenderEnabled', 0, '0')
        n = n + 1
        local pos = o:getPosition()
        logf(string.format('WALL %s pos=%.2f,%.2f,%.2f', name, pos.x, pos.y, pos.z))
      end
    end
  end
  logf('WALLS armed=' .. tostring(n))
end

local function put(x, y, z)
  local veh = vehicle()
  if not veh then return end
  -- 180 deg yaw: nose points -Y (south), toward the wall.
  veh:setPosRot(x, y, z + 1.4, 0, 0, 1, 0)
  commands.setGameCamera()
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  acc = acc + dt
  clock = clock + dt
  if state == 'done' then return end
  if clock > 90 then
    logf('RESULT fail timeout ' .. state)
    state = 'done'
    shutdown(0)
    return
  end
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared')
      arm_walls()
      veh:queueLuaCommand("input.event('throttle', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 1, 2)")
      veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
      state = 'place'
      acc = 0
    elseif acc > 60 then
      logf('RESULT fail no vehicle')
      state = 'done'
      shutdown(0)
    end
    return
  end

  if state == 'place' then
    if acc > 1.5 then
      local tz = core_terrain.getTerrainHeight(vec3(2504, 10, 0)) or 32
      put(2504, 10, tz)
      logf(string.format('PLACED x=2504 y=10 terrain=%.2f', tz))
      state = 'settle'
      acc = 0
    end
    return
  end

  if state == 'settle' then
    if acc > 2 then
      local pos = veh and veh:getPosition()
      start_y = pos and pos.y or 10
      min_y = start_y
      logf(string.format('EDGE start x=%.2f y=%.2f z=%.2f', pos and pos.x or 0, start_y, pos and pos.z or 0))
      if veh then
        veh:queueLuaCommand([[
local d = obj:getDirectionVector()
obj:queueGameEngineLua(string.format('log("I","pass3","DIR x=%.2f y=%.2f z=%.2f")', d.x, d.y, d.z))
]])
      end
      local ray = castRay(vec3(2504, 12, 34), vec3(2504, -2, 34), false, false)
      if ray and ray.pt then
        logf(string.format('RAY hit x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('RAY miss')
      end
      state = 'push'
      acc = 0
    end
    return
  end

  if state == 'push' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0, 2)")
      veh:queueLuaCommand("thrusters.applyVelocity(vec3(0, -7, 0), 0.25)")
      local pos = veh:getPosition()
      if pos.y < min_y then min_y = pos.y end
      if not shot and pos.y < 5.5 then
        shot = true
        commands.setFreeCamera()
        local dir = vec3(2504 - 2490, 3 - 12, 33 - 38)
        dir:normalize()
        local q = quatFromDir(dir, vec3(0, 0, 1))
        core_camera.setPosRot(0, 2490, 12, 38, q.x, q.y, q.z, q.w)
        screenshot.doScreenshot(nil, nil, 'screenshots/pass3_edge_stop', 'jpg')
        logf('SHOT edge_stop')
      end
    end
    if acc > 4 then
      local pos = veh and veh:getPosition()
      logf(string.format('EDGE push_end x=%.2f y=%.2f z=%.2f min_y=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, pos and pos.z or 0, min_y))
      state = 'hold'
      acc = 0
    end
    return
  end

  if state == 'hold' then
    if veh then
      veh:queueLuaCommand("input.event('throttle', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 1, 2)")
      veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
      local pos = veh:getPosition()
      if pos.y < min_y then min_y = pos.y end
      if acc > 3 then
        logf(string.format('EDGE end x=%.2f y=%.2f z=%.2f min_y=%.2f start_y=%.2f',
          pos.x, pos.y, pos.z, min_y, start_y or -1))
        local reached = (start_y or 99) - min_y > 3
        local held = min_y > 0.9 and pos.y > 0.9
        logf((reached and held) and 'EDGE stop ok' or 'EDGE stop fail')
        logf('RESULT ok')
        state = 'done'
        shutdown(0)
      end
    end
  end
end

M.onUpdate = onUpdate
return M
