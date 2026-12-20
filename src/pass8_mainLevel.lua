-- Temporary pass 8 pond test. Removed after the run.
local M = {}
local logTag = 'pass8'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {}
local shot_wait = 0
local pond_i = 1
local shot_name = ''
local ponds = {{key='P1',water=86.79,sx=2702.16,sy=3342.12,lx=2702.16,ly=3361.12,rx=2702.00,ry=3361.00},{key='P2',water=86.58,sx=2754.96,sy=3391.07,lx=2754.96,ly=3416.07,rx=2755.00,ry=3416.00},{key='P3',water=86.00,sx=2682.06,sy=3387.51,lx=2682.06,ly=3414.51,rx=2682.00,ry=3415.00}}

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

local function terrain_z(x, y)
  local z = core_terrain and core_terrain.getTerrainHeight(vec3(x, y, 0)) or 0
  return z or 0
end

local function face(ex, ey, ez, lx, ly, lz)
  commands.setFreeCamera()
  local dir = vec3(lx - ex, ly - ey, lz - ez)
  if dir:length() < 0.01 then dir = vec3(1, 0, 0) end
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  core_camera.setPosRot(0, ex, ey, ez, q.x, q.y, q.z, q.w)
end

local function put_yaw(x, y, dx, dy)
  local veh = vehicle()
  if not veh then return end
  local dir = vec3(dx, dy, 0)
  if dir:length() < 0.01 then dir = vec3(1, 0, 0) end
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  veh:setPosRot(x, y, terrain_z(x, y) + 1.4, q.x, q.y, q.z, q.w)
  commands.setGameCamera()
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
  veh:queueLuaCommand("input.event('steering', 0, 2)")
end

local function arm_walls()
  local waters = scenetree.findClassObjects('WaterBlock') or {}
  logf('WATERBLOCKS ' .. tostring(#waters))
  local planes = scenetree.findClassObjects('WaterPlane') or {}
  logf('WATERPLANES ' .. tostring(#planes))
  local names = {}
  for _, name in ipairs(waters) do
    if type(name) == 'string' then names[#names+1] = name end
  end
  table.sort(names)
  for _, name in ipairs(names) do
    logf('WATER name=' .. name)
  end
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/' .. name, 'jpg')
end

local function finish(ok)
  logf(ok and 'RESULT ok' or 'RESULT fail')
  state = 'done'
  shutdown(ok and 0 or 1)
end

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  if dt > 0.5 then dt = 0.5 end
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
      logf('vehicle appeared ' .. tostring(veh:getJBeamFilename()))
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
    if acc > 3 then
      state = 'pond_place'
      acc = 0
    end
    return
  end

  if state == 'pond_place' then
    local p = ponds[pond_i]
    put_yaw(p.sx, p.sy, p.lx - p.sx, p.ly - p.sy)
    hold_park()
    state = 'pond_ray'
    acc = 0
    return
  end

  if state == 'pond_ray' then
    if acc > 2 then
      local p = ponds[pond_i]
      local origin = vec3(p.rx, p.ry, p.water + 12)
      local dest = vec3(p.rx, p.ry, p.water - 1.5)
      local ray = castRay(origin, dest, true, true)
      if ray and ray.pt then
        logf(string.format('POND %s ray x=%.2f y=%.2f z=%.2f', p.key, ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('POND ' .. p.key .. ' ray miss')
      end
      local bed = terrain_z(p.rx, p.ry)
      logf(string.format('POND %s bed z=%.2f water=%.2f depth=%.2f', p.key, bed, p.water, p.water - bed))
      state = 'shot_pond'
      shot_wait = 0
      shoot('pass8_pond_' .. p.key, p.sx, p.sy, terrain_z(p.sx, p.sy) + 1.7, p.lx, p.ly, p.water)
    end
    return
  end

  if state == 'shot_pond' then
    shot_wait = shot_wait + dt
    if shot_wait > 2.2 then
      pond_i = pond_i + 1
      if pond_i > #ponds then
        state = 'sample_ponds'
        acc = 0
        samples = {}
      else
        state = 'pond_place'
        acc = 0
      end
    end
    return
  end

  if state == 'sample_ponds' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      dump_frame('ponds')
      state = 'shot_ponds_top'
      shot_wait = 0
      -- Same framing as pass 7 / pass 5 top shot.
      shoot('pass8_ponds_top', 2725, 3385, terrain_z(2725, 3400) + 160, 2725, 3410, 86)
    end
    return
  end

  if state == 'shot_ponds_top' then
    shot_wait = shot_wait + dt
    if shot_wait > 2.4 then
      finish(true)
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
