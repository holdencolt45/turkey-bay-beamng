-- Temporary pass 5 load test. Removed after the run.
local M = {}
local logTag = 'pass5'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {}
local shot_wait = 0
local armed = false
local drive_x0, drive_y0 = nil, nil
local drive_min_y = 9999
local drive_start_y = nil
local drive_mark = false
local shot_name = nil
local guide = {{2231.73,650.19},{2231.10,652.15},{2230.47,654.10},{2229.85,656.06},{2229.22,658.01},{2228.60,659.97},{2227.93,661.92},{2227.25,663.87},{2226.58,665.83},{2225.90,667.78},{2225.29,669.73},{2224.72,671.69},{2224.21,673.65},{2223.76,675.62},{2223.42,677.60},{2223.13,679.58},{2222.90,681.56},{2222.72,683.56},{2222.60,685.55},{2222.48,687.55},{2222.36,689.55},{2222.24,691.55},{2222.12,693.54},{2222.00,695.54},{2222.01,697.55},{2222.78,699.62},{2223.55,701.70},{2224.32,703.78},{2225.09,705.85},{2225.86,707.93},{2226.63,710.00},{2227.40,712.08},{2228.17,714.16},{2228.94,716.23},{2229.71,718.31},{2230.48,720.38},{2231.25,722.46},{2232.02,724.54},{2232.42,726.57},{2232.47,728.59},{2232.37,730.59},{2232.21,732.58},{2232.04,734.58},{2231.60,736.53},{2231.13,738.47},{2230.86,740.44},{2230.90,742.44},{2230.93,744.44},{2230.97,746.44},{2231.00,748.44},{2231.04,750.44},{2231.07,752.44},{2231.11,754.43},{2231.14,756.43},{2231.18,758.43},{2231.21,760.43},{2231.25,762.43},{2231.28,764.43},{2231.32,766.43},{2231.35,768.43},{2231.39,770.43},{2231.42,772.43},{2231.46,774.43},{2231.49,776.43},{2231.53,778.43},{2231.52,780.43},{2231.43,782.43},{2231.35,784.43},{2231.26,786.43},{2231.18,788.42},{2231.10,790.42},{2230.94,792.41},{2230.64,794.39},{2230.33,796.36},{2230.10,798.35},{2230.03,800.35},{2229.95,802.35},{2229.88,804.34},{2229.80,806.34},{2229.73,808.34},{2229.65,810.34},{2229.58,812.34},{2229.50,814.34},{2229.43,816.34},{2229.35,818.34},{2229.28,820.33},{2229.20,822.33},{2229.13,824.33},{2228.10,826.29},{2227.59,828.28},{2227.57,830.28},{2227.66,832.30},{2227.75,834.31},{2227.84,836.33},{2227.93,838.33},{2228.03,840.34},{2228.33,842.33},{2228.60,844.32},{2228.77,846.31},{2228.82,848.32}}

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
  screenshot.doScreenshot(nil, nil, 'screenshots/pass5_' .. name, 'jpg')
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
  veh:queueLuaCommand("input.event('steering', 0, 2)")
end

local function ground_dump(tag)
  local veh = vehicle()
  if not veh then return end
  -- The vehicle VM cannot see `tag`, so splice the place name in here.
  local code = [=[
local materials = particles.getMaterialsParticlesTable()
local parts = {}
for i, wd in ipairs(wheels.wheels) do
  local m1 = materials[wd.contactMaterialID1]
  local m2 = materials[wd.contactMaterialID2]
  parts[#parts+1] = i .. '=' .. (m1 and m1.name or 'none') .. '/' .. (m2 and m2.name or 'none')
end
obj:queueGameEngineLua('log("I","pass5","GROUND __TAG__ ' .. table.concat(parts, ' ') .. '")')
]=]
  veh:queueLuaCommand((code:gsub('__TAG__', tag)))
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
  local waters = scenetree.findClassObjects('WaterBlock') or {}
  logf('WATERBLOCKS ' .. tostring(#waters))
end

local function guide_target(pos)
  local best_i, best_d = 1, 1e12
  for i = 1, #guide do
    local dx = guide[i][1] - pos.x
    local dy = guide[i][2] - pos.y
    local d = dx * dx + dy * dy
    if d < best_d then best_d = d best_i = i end
  end
  local j = math.min(#guide, best_i + 3)
  return guide[j][1], guide[j][2], math.sqrt(best_d)
end

local function steer_along()
  local veh = vehicle()
  if not veh then return 0 end
  local pos = veh:getPosition()
  local tx, ty, lateral = guide_target(pos)
  local fwd = veh:getDirectionVector()
  local dx, dy = tx - pos.x, ty - pos.y
  local len = math.sqrt(dx * dx + dy * dy)
  if len < 0.2 then return lateral end
  dx, dy = dx / len, dy / len
  local dot = fwd.x * dx + fwd.y * dy
  local cross = fwd.x * dy - fwd.y * dx
  local steer = math.max(-1, math.min(1, -math.atan2(cross, dot) / 0.8))
  veh:queueLuaCommand(string.format("input.event('steering', %.3f, 2)", steer))
  veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 0, 2)")
  veh:queueLuaCommand("input.event('throttle', 0.30, 2)")
  return lateral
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
  if clock > 420 then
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

  if state == 'sample_spawn' or state == 'sample_woods' or state == 'sample_ponds' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        put_yaw(3012.869, 1704.290, 40.38, 0, 1)
        hold_park()
        state = 'settle_woods'
        acc = 0
      elseif state == 'sample_woods' then
        dump_frame('woods')
        log_vehicle('woods')
        put_yaw(2231.73, 650.19, 5.04, 0.2848, -0.9586)
        hold_park()
        state = 'settle_road'
        acc = 0
      else
        dump_frame('ponds')
        log_vehicle('ponds')
        state = 'shot_ponds'
        shot_wait = 0
        shoot('ponds', 2700.00, 3290.00, 154.71, 2720.00, 3410.00, 90.00)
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

  if state == 'settle_road' then
    if acc > 5 then
      hold_park()
      ground_dump('road')
      log_vehicle('road')
      local pos = veh and veh:getPosition()
      drive_x0 = pos and pos.x or 2231.73
      drive_y0 = pos and pos.y or 650.19
      logf(string.format('ROAD drive_start x=%.2f y=%.2f', drive_x0, drive_y0))
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(3)")
        veh:queueLuaCommand("drivetrain.shiftToGear(2)")
      end
      state = 'drive_road'
      acc = 0
    end
    return
  end

  if state == 'drive_road' then
    local lateral = steer_along()
    if acc > 3 and not drive_mark then
      drive_mark = true
      log_vehicle('road_3s')
      logf(string.format('ROAD mid lateral=%.2f', lateral or -1))
    end
    if acc > 10 then
      local pos = veh and veh:getPosition()
      local moved = 0
      if pos and drive_x0 then
        moved = math.sqrt((pos.x - drive_x0) ^ 2 + (pos.y - drive_y0) ^ 2)
      end
      logf(string.format('ROAD drive_end x=%.2f y=%.2f moved=%.1f lateral=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, moved, lateral or -1))
      ground_dump('road_end')
      if moved >= 30 and (lateral or 99) < 3.5 then
        logf('ROAD drive ok')
      elseif moved < 30 then
        logf('ROAD drive short')
      else
        logf('ROAD drive off')
      end
      hold_park()
      state = 'shot_road'
      shot_wait = 0
      shoot('main_road_spawn', 2234.29, 641.57, 6.50, 2225.46, 671.28, 5.64)
    end
    return
  end

  if state == 'shot_road' or state == 'shot_road2' or state == 'shot_top' or state == 'shot_ponds' or state == 'shot_ponds_top' or state == 'shot_overview' then
    shot_wait = shot_wait + dt
    if shot_wait < 2.4 then return end
    if state == 'shot_road' then
      state = 'shot_road2'
      shot_wait = 0
      put_yaw(3507.34, 3401.20, 42.03, -0.5089, 0.8608)
      shoot('main_road_2', 3502.76, 3408.95, 43.93, 3518.54, 3382.26, 42.63)
    elseif state == 'shot_road2' then
      state = 'shot_top'
      shot_wait = 0
      shoot('main_road_top', 2231.73, 644.19, 115.04, 2231.73, 658.19, 5.04)
    elseif state == 'shot_top' then
      put_yaw(2700, 3320, 85.94, 0, -1)
      hold_park()
      state = 'settle_ponds'
      acc = 0
    elseif state == 'shot_ponds' then
      state = 'shot_ponds_top'
      shot_wait = 0
      shoot('ponds_top', 2725.00, 3385.00, 244.64, 2725.00, 3410.00, 86.00)
    elseif state == 'shot_ponds_top' then
      state = 'ray_pond'
      acc = 0
    else
      put_south(2504, 10, 32.51)
      state = 'settle_edge'
      acc = 0
    end
    return
  end

  if state == 'settle_ponds' then
    if acc > 4 then
      state = 'sample_ponds'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'ray_pond' then
    local origin = vec3(2740.00, 3408.00, 98.58)
    -- Stop above the bed so a hit near the water height is the surface, not the mud.
    local dest = vec3(2740.00, 3408.00, 86.18)
    local ray = castRay(origin, dest, true, true)
    if ray and ray.pt then
      logf(string.format('POND ray x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
    else
      logf('POND ray miss')
    end
    local bed = core_terrain.getTerrainHeight(vec3(2740.00, 3408.00, 0)) or 0
    logf(string.format('POND bed z=%.2f water=%.2f depth=%.2f', bed, 86.58, 86.58 - bed))
    state = 'shot_overview'
    shot_wait = 0
    shoot('overview', 2500, 700, 525.54, 1600, 2100, 20)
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
