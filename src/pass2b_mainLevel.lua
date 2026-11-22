-- Temporary pass 2b load test. Removed after the run.
local M = {}
local logTag = 'pass2b'

local state = 'wait_vehicle'
local acc = 0
local samples = {}
local shot_wait = 0

local function logf(msg)
  log('I', logTag, msg)
end

local function median(list)
  if #list == 0 then return 0 end
  local copy = {}
  for i = 1, #list do copy[i] = list[i] end
  table.sort(copy)
  local mid = math.floor(#copy / 2) + 1
  if #copy % 2 == 0 then
    return (copy[mid - 1] + copy[mid]) * 0.5
  end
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

local function put(x, y, z)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, 0, 0, 0, 1)
  commands.setGameCamera()
end

local function shoot(name, cam)
  face(cam.ex, cam.ey, cam.ez, cam.lx, cam.ly, cam.lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass2b_' .. name, 'jpg')
end

local cams = {
  spawn = {ex=2246.68, ey=565.24, ez=5.54, lx=2246.68, ly=595.24, lz=4.76},
  -- Oak just outside the 15 m spawn clear, framed to show bark and leaves.
  trees = {ex=2242.0, ey=574.0, ez=8.2, lx=2231.0, ly=578.0, lz=13.5},
  woods = {ex=3007.74, ey=1710.43, ez=42.94, lx=3026.98, ly=1687.41, lz=39.62},
  -- East bank, clear of the trunks that filled the first shore shot. Look north along the water.
  shore = {ex=931, ey=1872, ez=3.6, lx=900, ly=2040, lz=0.9},
  overview = {ex=2500.0, ey=700.0, ez=525.54, lx=1600.0, ly=2100.0, lz=20.0},
}

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  acc = acc + dt
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared')
      state = 'settle_spawn'
      acc = 0
    elseif acc > 90 then
      logf('RESULT fail no vehicle')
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

  if state == 'sample_spawn' or state == 'sample_woods_a' or state == 'sample_woods_b' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        state = 'shot_spawn'
        shot_wait = 0
        shoot('spawn', cams.spawn)
      elseif state == 'sample_woods_a' then
        dump_frame('woods_a')
        log_vehicle('woods_a')
        state = 'shot_woods'
        shot_wait = 0
        shoot('woods', cams.woods)
      else
        dump_frame('woods_b')
        log_vehicle('woods_b')
        state = 'shot_shore'
        shot_wait = 0
        shoot('shore', cams.shore)
      end
    end
    return
  end

  if state == 'shot_spawn' or state == 'shot_trees' or state == 'shot_woods' or state == 'shot_shore' or state == 'shot_overview' then
    shot_wait = shot_wait + dt
    if shot_wait < 3.2 then return end
    if state == 'shot_spawn' then
      state = 'shot_trees'
      shot_wait = 0
      shoot('trees', cams.trees)
    elseif state == 'shot_trees' then
      put(3012.87, 1704.29, 40.38)
      state = 'settle_woods_a'
      acc = 0
    elseif state == 'shot_woods' then
      put(2699.48, 3300.48, 85.63)
      state = 'settle_woods_b'
      acc = 0
    elseif state == 'shot_shore' then
      state = 'shot_overview'
      shot_wait = 0
      shoot('overview', cams.overview)
    else
      put(857, 76, 0.08)
      state = 'settle_lake'
      acc = 0
    end
    return
  end

  if state == 'settle_woods_a' then
    if acc > 5 then
      state = 'sample_woods_a'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'settle_woods_b' then
    if acc > 5 then
      state = 'sample_woods_b'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'settle_lake' then
    if acc > 5 then
      log_vehicle('lake')
      local forests = scenetree.findClassObjects('Forest') or {}
      local nforest = 0
      local ok, items = pcall(function()
        local obj = core_forest and core_forest.getForestObject and core_forest.getForestObject()
        if not obj then return -1 end
        return #obj:getData():getItems()
      end)
      if ok then nforest = items else nforest = -1 end
      logf(string.format('OBJECTS lake=%s forest_objects=%d forest_items=%s trail=%s',
        tostring(scenetree.findObject('lake') ~= nil),
        #forests,
        tostring(nforest),
        tostring(scenetree.findObject('tb_ohv_00001') ~= nil)))
      logf('RESULT ok')
      state = 'done'
      shutdown(0)
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
