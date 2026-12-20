-- Temporary pass 7 load test. Removed after the run.
local M = {}
local logTag = 'pass7'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {}
local shot_wait = 0
local armed = false
local drive_shot = false
local min_speed = 999
local stuck = false
local drives_ok = false
local drive_i = 1
local sample_i = 1
local best_along = -999
local stall_t = 0
local x0, y0 = nil, nil
local guide = {{3440.13,3482.65},{3439.91,3480.66},{3439.69,3478.68},{3439.47,3476.69},{3439.24,3474.70},{3439.02,3472.71},{3438.80,3470.73},{3438.57,3468.74},{3438.35,3466.75},{3438.13,3464.76},{3437.91,3462.78},{3437.68,3460.79},{3437.46,3458.80},{3437.24,3456.81},{3437.01,3454.82},{3436.79,3452.84},{3436.57,3450.85},{3436.35,3448.86},{3436.12,3446.87},{3435.90,3444.89},{3435.68,3442.90},{3435.45,3440.91},{3435.23,3438.92},{3435.01,3436.94},{3434.79,3434.95}}
local fords = {{id='X549',cx=3437.46,cy=3458.80,dx=-0.11143,dy=-0.99377,px=0.99377,py=-0.11143,w=5.50,half_s=9.00},{id='X214',cx=1985.50,cy=3085.94,dx=0.99591,dy=-0.09035,px=0.09035,py=0.99591,w=5.50,half_s=5.00},{id='X192',cx=1883.83,cy=2210.19,dx=-0.30890,dy=-0.95109,px=0.95109,py=-0.30890,w=4.00,half_s=3.00},{id='X321',cx=2388.92,cy=1712.94,dx=0.87855,dy=-0.47765,px=0.47765,py=0.87855,w=4.00,half_s=3.00}}
local tops = {{id='X549',cx=3437.46,cy=3458.80,dx=-0.11143,dy=-0.99377,px=0.99377,py=-0.11143,w=5.50,half_s=9.00},{id='X214',cx=1985.50,cy=3085.94,dx=0.99591,dy=-0.09035,px=0.09035,py=0.99591,w=5.50,half_s=5.00}}
local ponds = {{key='P1',water=86.79,sx=2702.16,sy=3342.12,lx=2702.16,ly=3361.12,rx=2702.00,ry=3361.00},{key='P2',water=86.58,sx=2754.96,sy=3391.07,lx=2754.96,ly=3416.07,rx=2755.00,ry=3416.00},{key='P3',water=86.00,sx=2682.06,sy=3387.51,lx=2682.06,ly=3414.51,rx=2682.00,ry=3415.00}}
local ford_i = 1
local top_i = 1
local pond_i = 1
local shot_name = ''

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

local function log_vehicle(tag)
  local veh = vehicle()
  if not veh then
    logf('VEHICLE ' .. tag .. ' missing')
    return
  end
  local pos = veh:getPosition()
  local tz = terrain_z(pos.x, pos.y)
  logf(string.format('VEHICLE %s x=%.2f y=%.2f z=%.2f terrain=%.2f delta=%.2f jbeam=%s',
    tag, pos.x, pos.y, pos.z, tz, pos.z - tz, tostring(veh:getJBeamFilename())))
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

local function ground_dump(tag)
  local veh = vehicle()
  if not veh then return end
  local code = [=[
local materials = particles.getMaterialsParticlesTable()
local parts = {}
for i, wd in ipairs(wheels.wheels) do
  local m1 = materials[wd.contactMaterialID1]
  local m2 = materials[wd.contactMaterialID2]
  parts[#parts+1] = i .. '=' .. (m1 and m1.name or 'none') .. '/' .. (m2 and m2.name or 'none')
end
obj:queueGameEngineLua('log("I","pass7","GROUND __TAG__ ' .. table.concat(parts, ' ') .. '")')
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
  local planes = scenetree.findClassObjects('WaterPlane') or {}
  logf('WATERPLANES ' .. tostring(#planes))
end

local function set_guide(f)
  guide = {}
  for dist = -30, 30, 2 do
    guide[#guide + 1] = {f.cx + f.dx * dist, f.cy + f.dy * dist}
  end
end

local function guide_target(pos)
  local best_i, best_d = 1, 1e12
  for i = 1, #guide do
    local dx = guide[i][1] - pos.x
    local dy = guide[i][2] - pos.y
    local d = dx * dx + dy * dy
    if d < best_d then best_d = d best_i = i end
  end
  local j = math.min(#guide, best_i + 2)
  return guide[j][1], guide[j][2], math.sqrt(best_d), best_i
end

local function speed_of(veh)
  local vel = veh:getVelocity()
  if not vel then return 0 end
  return vel:length()
end

local function steer_along(spd, along)
  local veh = vehicle()
  if not veh then return 0, 1 end
  local pos = veh:getPosition()
  local tx, ty, lateral, idx = guide_target(pos)
  local fwd = veh:getDirectionVector()
  local dx, dy = tx - pos.x, ty - pos.y
  local len = math.sqrt(dx * dx + dy * dy)
  local steer = 0
  if len >= 0.2 then
    dx, dy = dx / len, dy / len
    local dot = fwd.x * dx + fwd.y * dy
    local cross = fwd.x * dy - fwd.y * dx
    steer = math.max(-1, math.min(1, -math.atan2(cross, dot) / 0.55))
  end
  local thr = 0.7
  if along > -4 and spd < 4.0 then thr = 1.0 end
  veh:queueLuaCommand(string.format("input.event('steering', %.3f, 2)", steer))
  veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 0, 2)")
  veh:queueLuaCommand(string.format("input.event('throttle', %.2f, 2)", thr))
  return lateral, idx
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/' .. name, 'jpg')
end

local function finish(ok)
  local map_ok, map_res = pcall(function() return map.getMap() end)
  if map_ok and type(map_res) == 'table' and map_res.nodes then
    local n = 0
    for _ in pairs(map_res.nodes) do n = n + 1 end
    logf('MAP nodes=' .. tostring(n))
  else
    logf('MAP fail ' .. tostring(map_res))
  end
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
  if clock > 520 then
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
    if acc > 4 then
      log_vehicle('spawn')
      state = 'sample_spawn'
      acc = 0
      samples = {}
    end
    return
  end

  if state == 'sample_spawn' or state == 'sample_ford' or state == 'sample_ponds' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        drive_i = 1
        sample_i = 1
        local f = fords[1]
        set_guide(f)
        put_yaw(f.cx - f.dx * 26, f.cy - f.dy * 26, f.dx, f.dy)
        state = 'settle_ford'
        acc = 0
      elseif state == 'sample_ford' then
        dump_frame('ford')
        state = 'pond_place'
        acc = 0
      else
        dump_frame('ponds')
        state = 'shot_ponds_top'
        shot_wait = 0
        shoot('pass7_ponds_top', 2725, 3385, terrain_z(2725, 3400) + 160, 2725, 3410, 86)
      end
    end
    return
  end

  if state == 'settle_ford' then
    veh = vehicle()
    if veh and (acc < 0.05 or (acc > 0.4 and math.floor(acc) ~= math.floor(acc - dt))) then
      veh:queueLuaCommand("electrics.setIgnitionLevel(3)")
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0.50, 2)")
    end
    if acc > 3.5 then
      veh = vehicle()
      local pos = veh and veh:getPosition()
      x0 = pos and pos.x or 0
      y0 = pos and pos.y or 0
      logf(string.format('FORD start id=%s x=%.2f y=%.2f', fords[drive_i].id, x0, y0))
      min_speed = 999
      stuck = false
      best_along = -999
      stall_t = 0
      state = 'drive_ford'
      acc = 0
    end
    return
  end

  if state == 'drive_ford' then
    veh = vehicle()
    local spd = veh and speed_of(veh) or 0
    local f = fords[drive_i]
    local pos = veh and veh:getPosition()
    local along = 0
    if pos then along = (pos.x - f.cx) * f.dx + (pos.y - f.cy) * f.dy end
    local lateral = steer_along(spd, along)
    if acc > 1.0 and spd < min_speed then min_speed = spd end
    if along > best_along + 0.25 then
      best_along = along
      stall_t = 0
    else
      stall_t = stall_t + dt
      if acc > 2.5 and stall_t > 8 then stuck = true end
    end
    if math.floor(acc * 2) ~= math.floor((acc - dt) * 2) then
      logf(string.format('FORD tick id=%s t=%.1f along=%.1f spd=%.2f lat=%.2f',
        f.id, acc, along, spd, lateral or -1))
    end
    if pos and not drive_shot and along > -1 and along < 6 then
      drive_shot = true
      local ex = pos.x - f.dx * 12 + f.px * 5
      local ey = pos.y - f.dy * 12 + f.py * 5
      shoot('pass7_ford_drive', ex, ey, terrain_z(ex, ey) + 2.2, pos.x, pos.y, pos.z + 0.7)
    end
    if (along > f.half_s + 6 and acc > 2) or acc > 36 or stuck then
      pos = veh and veh:getPosition()
      logf(string.format('FORD end id=%s x=%.2f y=%.2f min_speed=%.2f stuck=%s lateral=%.2f along=%.1f',
        f.id, pos and pos.x or 0, pos and pos.y or 0, min_speed, tostring(stuck), lateral or -1, along))
      if along > f.half_s + 4 and not stuck then
        logf('FORD drive ok ' .. f.id)
        drives_ok = true
        sample_i = drive_i
        hold_park()
        state = 'ground_gravel'
        acc = 0
      elseif drive_i == 1 then
        logf('FORD retry X214')
        drive_i = 2
        local f2 = fords[2]
        set_guide(f2)
        put_yaw(f2.cx - f2.dx * 22, f2.cy - f2.dy * 22, f2.dx, f2.dy)
        state = 'settle_ford'
        acc = 0
      else
        logf('FORD drive short ' .. f.id)
        sample_i = 1
        hold_park()
        state = 'ground_gravel'
        acc = 0
      end
    end
    return
  end

  if state == 'ground_gravel' then
    if acc < 0.15 then
      local f = fords[sample_i]
      put_yaw(f.cx, f.cy, f.dx, f.dy)
      hold_park()
    elseif acc > 2.4 then
      ground_dump('gravel')
      log_vehicle('gravel')
      state = 'ground_mud'
      acc = 0
    end
    return
  end

  if state == 'ground_mud' then
    if acc < 0.15 then
      local f = fords[sample_i]
      local x = f.cx + f.px * (f.w * 0.5 + 0.45)
      local y = f.cy + f.py * (f.w * 0.5 + 0.45)
      put_yaw(x, y, f.dx, f.dy)
      hold_park()
    elseif acc > 2.4 then
      ground_dump('mud')
      log_vehicle('mud')
      state = 'shot_ford'
      shot_wait = 0
      ford_i = 1
    end
    return
  end

  if state == 'shot_ford' then
    if shot_wait == 0 then
      local f = fords[ford_i]
      local ex = f.cx - f.dx * 14
      local ey = f.cy - f.dy * 14
      put_yaw(ex - f.dx * 8, ey - f.dy * 8, f.dx, f.dy)
      shoot('pass7_ford_' .. f.id, ex, ey, terrain_z(ex, ey) + 1.7, f.cx + f.dx * 8, f.cy + f.dy * 8, terrain_z(f.cx, f.cy) + 0.4)
    end
    shot_wait = shot_wait + dt
    if shot_wait > 2.2 then
      ford_i = ford_i + 1
      shot_wait = 0
      if ford_i > #fords then
        state = 'shot_top'
        top_i = 1
      end
    end
    return
  end

  if state == 'shot_top' then
    if shot_wait == 0 then
      local f = tops[top_i]
      shoot('pass7_ford_' .. f.id .. '_top', f.cx, f.cy - 6, terrain_z(f.cx, f.cy) + 90, f.cx, f.cy + 4, terrain_z(f.cx, f.cy))
    end
    shot_wait = shot_wait + dt
    if shot_wait > 2.2 then
      top_i = top_i + 1
      shot_wait = 0
      if top_i > #tops then
        local f = fords[1]
        put_yaw(f.cx, f.cy, f.dx, f.dy)
        hold_park()
        state = 'sample_ford'
        acc = 0
        samples = {}
      end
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
      shoot('pass7_pond_' .. p.key, p.sx, p.sy, terrain_z(p.sx, p.sy) + 1.7, p.lx, p.ly, p.water)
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

  if state == 'shot_ponds_top' then
    shot_wait = shot_wait + dt
    if shot_wait > 2.4 then
      local f = fords[1]
      put_yaw(f.cx, f.cy, f.dx, f.dy)
      hold_park()
      state = 'traffic'
      acc = 0
    end
    return
  end

  if state == 'traffic' then
    if acc < 0.3 then
      local ok, err = pcall(function() gameplay_traffic.setupTraffic(3) end)
      logf('TRAFFIC setup ' .. tostring(ok) .. ' ' .. tostring(err))
    elseif acc > 18 then
      local vehs = getAllVehicles and getAllVehicles() or {}
      logf('TRAFFIC count=' .. tostring(#vehs))
      for _, v in ipairs(vehs) do
        local p = v:getPosition()
        logf(string.format('TRAFFIC veh id=%s jbeam=%s x=%.1f y=%.1f',
          tostring(v:getId()), tostring(v:getJBeamFilename()), p.x, p.y))
      end
      finish(drives_ok)
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
