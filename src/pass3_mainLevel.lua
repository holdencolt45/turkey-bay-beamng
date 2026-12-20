-- Temporary pass 3 load test. Removed after the run.
local M = {}
local logTag = 'pass3'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {}
local shot_wait = 0
local armed = false
local drive_min_y = 9999
local drive_start_y = nil

local function logf(msg)
  log('I', logTag, msg)
end

local function median(list)
  if #list == 0 then return 0 end
  local copy = {}
  for i = 1, #list do copy[i] = list[i] end
  table.sort(copy)
  local mid = math.floor(#copy / 2) + 1
  if #copy % 2 == 0 then return (copy[mid - 1] + copy[mid]) * 0.5 end
  return copy[mid]
end

local function mean(list)
  local s = 0
  for i = 1, #list do s = s + list[i] end
  return s / math.max(1, #list)
end

local function maxv(list)
  local m = 0
  for i = 1, #list do if list[i] > m then m = list[i] end end
  return m
end

local function dump_frame(place)
  logf(string.format('FRAME place=%s samples=%d mean_ms=%.2f median_ms=%.2f max_ms=%.2f',
    place, #samples, mean(samples), median(samples), maxv(samples)))
  samples = {}
  acc = 0
end

local function vehicle()
  return getPlayerVehicle and getPlayerVehicle(0) or nil
end

local function log_vehicle(tag)
  local veh = vehicle()
  if not veh then
    logf('VEHICLE ' .. tag .. ' missing')
    return
  end
  local pos = veh:getPosition()
  local tz = core_terrain.getTerrainHeight(pos) or 0
  logf(string.format('VEHICLE %s x=%.2f y=%.2f z=%.2f terrain=%.2f delta=%.2f jbeam=%s',
    tag, pos.x, pos.y, pos.z, tz, pos.z - tz, tostring(veh:getJBeamFilename())))
end

local function face(ex, ey, ez, lx, ly, lz)
  commands.setFreeCamera()
  local dir = vec3(lx - ex, ly - ey, lz - ez)
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  core_camera.setPosRot(0, ex, ey, ez, q.x, q.y, q.z, q.w)
end

local function put(x, y, z, qx, qy, qz, qw)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, qx or 0, qy or 0, qz or 0, qw or 1)
  commands.setGameCamera()
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass3_' .. name, 'jpg')
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
end

local function ground_dump()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand([=[
local materials = particles.getMaterialsParticlesTable()
local parts = {}
for i, wd in ipairs(wheels.wheels) do
  local m1 = materials[wd.contactMaterialID1]
  local m2 = materials[wd.contactMaterialID2]
  parts[#parts+1] = i .. '=' .. (m1 and m1.name or 'none') .. '/' .. (m2 and m2.name or 'none')
end
obj:queueGameEngineLua('log("I","pass3","GROUND ' .. table.concat(parts, ' ') .. '")')
]=])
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

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  acc = acc + dt
  clock = clock + dt
  if state == 'done' then return end
  if clock > 240 then
    logf('RESULT fail timeout ' .. state)
    state = 'done'
    shutdown(1)
    return
  end
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared')
      arm_walls()
      hold_park()
      state = 'settle_spawn'
      acc = 0
    elseif acc > 90 then
      logf('RESULT fail no vehicle')
      state = 'done'
      shutdown(1)
    end
    return
  end

  if state == 'settle_spawn' then
    if acc > 6 then
      log_vehicle('spawn')
      state = 'sample_spawn'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'sample_spawn' or state == 'sample_woods' or state == 'sample_gravel' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        state = 'shot_spawn'
        shot_wait = 0
        shoot('spawn', 2246.68, 565.24, 5.54, 2246.68, 595.24, 4.76)
      elseif state == 'sample_woods' then
        dump_frame('woods_a')
        log_vehicle('woods_a')
        put(566.03, 3907.55, 6.01, 0, 0, 0, 1)
        hold_park()
        state = 'settle_gravel'
        acc = 0
      else
        dump_frame('gravel')
        ground_dump()
        log_vehicle('gravel')
        state = 'shot_gravel'
        shot_wait = 0
        shoot('gravel', 573.27, 3910.95, 7.9, 546.11, 3898.21, 6.48)
      end
    end
    return
  end

  if state == 'shot_spawn' or state == 'shot_gravel' or state == 'shot_shore' or state == 'shot_overview' or state == 'shot_edge' then
    shot_wait = shot_wait + dt
    if shot_wait < 3.2 then return end
    if state == 'shot_spawn' then
      put(3012.869, 1704.290, 40.38, 0, 0, 0, 1)
      state = 'settle_woods'
      acc = 0
    elseif state == 'shot_gravel' then
      state = 'shot_shore'
      shot_wait = 0
      shoot('shore', 863.0, 1848.0, 4.35, 811.0, 1848.0, 0.75)
    elseif state == 'shot_shore' then
      state = 'shot_overview'
      shot_wait = 0
      shoot('overview', 2500, 700, 525.54, 1600, 2100, 20)
    elseif state == 'shot_overview' then
      state = 'shot_edge'
      shot_wait = 0
      shoot('edge', 2504.00, 30, 36.5, 2504.00, 4, 33.49)
    else
      put(2504.00, 16, 32.37, 0, 0, 1, 0)
      state = 'settle_edge'
      acc = 0
    end
    return
  end

  if state == 'settle_woods' then
    if acc > 5 then
      state = 'sample_woods'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'settle_gravel' then
    if acc > 6 then
      hold_park()
      ground_dump()
      state = 'sample_gravel'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'settle_edge' then
    if acc > 2 then
      local pos = veh and veh:getPosition()
      drive_start_y = pos and pos.y or 16
      drive_min_y = drive_start_y
      logf(string.format('EDGE start x=%.2f y=%.2f z=%.2f', pos and pos.x or 0, drive_start_y, pos and pos.z or 0))
      local ray = castRay(vec3(2504.00, 12, 33.87), vec3(2504.00, -2, 33.87), false, false)
      if ray and ray.pt then
        logf(string.format('RAY hit x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('RAY miss')
      end
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(2)")
        veh:queueLuaCommand("drivetrain.shiftToGear(2)")
      end
      state = 'drive_edge'
      acc = 0
    end
    return
  end

  if state == 'drive_edge' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 1, 2)")
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
      if acc > 10 then
        logf(string.format('EDGE end x=%.2f y=%.2f z=%.2f min_y=%.2f start_y=%.2f',
          pos.x, pos.y, pos.z, drive_min_y, drive_start_y or -1))
        local stopped = drive_min_y > 0.15 and (drive_start_y - drive_min_y) > 3
        logf(stopped and 'EDGE stop ok' or 'EDGE stop check')
        logf('RESULT ok')
        state = 'done'
        shutdown(0)
      end
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
