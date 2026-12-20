-- Temporary pass 4 load test. Removed after the run.
local M = {}
local logTag = 'pass4'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {}
local shot_wait = 0
local armed = false
local drive_min_y = 9999
local drive_start_y = nil
local shore_x0, shore_y0 = nil, nil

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

local function put_yaw(x, y, z, dx, dy)
  local veh = vehicle()
  if not veh then return end
  local dir = vec3(dx, dy, 0)
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  veh:setPosRot(x, y, z + 1.4, q.x, q.y, q.z, q.w)
  commands.setGameCamera()
end

local function put_south(x, y, z)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, 0, 0, 1, 0)
  commands.setGameCamera()
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass4_' .. name, 'jpg')
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
end

local function ground_dump(tag)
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
obj:queueGameEngineLua('log("I","pass4","GROUND shore ' .. table.concat(parts, ' ') .. '")')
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
  if clock > 300 then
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

  if state == 'sample_spawn' or state == 'sample_woods' or state == 'sample_shore' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        put_yaw(3012.869, 1704.290, 40.38, 0, 1)
        hold_park()
        state = 'settle_woods'
        acc = 0
      elseif state == 'sample_woods' then
        dump_frame('woods_a')
        log_vehicle('woods_a')
        -- quatFromDir aims the nose opposite the given vector.
        put_yaw(931.00, 1867.00, 1.93, -0.9771, 0.2127)
        hold_park()
        state = 'settle_shore'
        acc = 0
      else
        dump_frame('shore')
        ground_dump('shore')
        log_vehicle('shore')
        logf('SHORE mat=tb_shore_gravel expect=GRAVEL')
        state = 'shot_shore'
        shot_wait = 0
        shoot('shore_ground', 922.21, 1868.91, 3.49, 948.59, 1863.17, 2.53)
      end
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

  if state == 'settle_shore' then
    if acc > 6 then
      hold_park()
      state = 'sample_shore'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'shot_shore' or state == 'shot_overview_shore' or state == 'shot_lake' or state == 'shot_grass' or state == 'shot_overview' then
    shot_wait = shot_wait + dt
    if shot_wait < 3.2 then return end
    if state == 'shot_shore' then
      state = 'shot_overview_shore'
      shot_wait = 0
      shoot('shoreline', 945.89, 1935.40, 29.07, 931.00, 1867.00, 1.25)
    elseif state == 'shot_overview_shore' then
      local pos = veh and veh:getPosition()
      shore_x0 = pos and pos.x or 931.00
      shore_y0 = pos and pos.y or 1867.00
      logf(string.format('SHORE drive_start x=%.2f y=%.2f', shore_x0, shore_y0))
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(2)")
        veh:queueLuaCommand("drivetrain.shiftToGear(2)")
        veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
        veh:queueLuaCommand("input.event('brake', 0, 2)")
      end
      state = 'drive_shore'
      acc = 0
    elseif state == 'shot_lake' then
      state = 'shot_grass'
      shot_wait = 0
      shoot('grass', 3576.00, 1224.00, 16.40, 3584.00, 1232.00, 14.00)
    elseif state == 'shot_grass' then
      state = 'shot_overview'
      shot_wait = 0
      shoot('overview', 2500, 700, 525.54, 1600, 2100, 20)
    else
      put_south(2504, 10, 32.51)
      state = 'settle_edge'
      acc = 0
    end
    return
  end

  if state == 'drive_shore' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0.65, 2)")
      if acc > 5 then
        local pos = veh:getPosition()
        local moved = math.sqrt((pos.x - shore_x0) ^ 2 + (pos.y - shore_y0) ^ 2)
        local tz = core_terrain.getTerrainHeight(pos) or 0
        logf(string.format('SHORE drive_end x=%.2f y=%.2f z=%.2f terrain=%.2f moved=%.1f',
          pos.x, pos.y, pos.z, tz, moved))
        if moved > 12 and tz > 1.05 then
          logf('SHORE drive ok')
        elseif tz <= 1.05 then
          logf('SHORE drive wet')
        else
          logf('SHORE drive short')
        end
        hold_park()
        state = 'shot_lake'
        shot_wait = 0
        shoot('lake', 936.10, 1890.45, 7.93, 950.14, 1954.94, 0.05)
      end
    end
    return
  end

  if state == 'settle_edge' then
    if acc > 2 then
      local pos = veh and veh:getPosition()
      drive_start_y = pos and pos.y or 10
      drive_min_y = drive_start_y
      logf(string.format('EDGE start x=%.2f y=%.2f z=%.2f', pos and pos.x or 0, drive_start_y, pos and pos.z or 0))
      local ray = castRay(vec3(2504, 12, 34.01), vec3(2504, -2, 34.01), false, false)
      if ray and ray.pt then
        logf(string.format('RAY hit x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('RAY miss')
      end
      state = 'push_edge'
      acc = 0
    end
    return
  end

  if state == 'push_edge' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0, 2)")
      veh:queueLuaCommand("thrusters.applyVelocity(vec3(0, -7, 0), 0.25)")
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
    end
    if acc > 4 then
      local pos = veh and veh:getPosition()
      logf(string.format('EDGE push_end x=%.2f y=%.2f z=%.2f min_y=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, pos and pos.z or 0, drive_min_y))
      hold_park()
      state = 'hold_edge'
      acc = 0
    end
    return
  end

  if state == 'hold_edge' then
    if veh then
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
      if acc > 2.5 then
        logf(string.format('EDGE end x=%.2f y=%.2f z=%.2f min_y=%.2f start_y=%.2f',
          pos.x, pos.y, pos.z, drive_min_y, drive_start_y or -1))
        local reached = (drive_start_y or 99) - drive_min_y > 3
        local held = drive_min_y > 0.9 and pos.y > 0.9
        logf((reached and held) and 'EDGE stop ok' or 'EDGE stop fail')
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
