-- Turkey Bay: traffic and police pools are off-road vehicles only (stock and mods).
-- Active only on levels/turkey_bay; the stock functions are restored when the level ends.
local M = {}
local logTag = 'turkeyBay_traffic'
local LEVEL = 'turkey_bay'
local MAX_TRAFFIC = 6          -- full-physics trucks are heavy; 0 = no cap
local orig = nil               -- {traffic = fn, police = fn} while patched

local OFF_BODY   = {atv = true, buggy = true, utv = true, ['off-road'] = true, offroad = true,
                    ['side-by-side'] = true, sxs = true, crawler = true, ['rock crawler'] = true}
local TOUGH_BODY = {suv = true, pickup = true}
local DRIVE_4X   = {['4WD'] = true, AWD = true, ['4X4'] = true, ['6X6'] = true, ['8X8'] = true, ['6WD'] = true}

local function lc(s) return type(s) == 'string' and s:lower() or '' end

local function isPolice(key, c)
  local k = lc(key)
  return lc(c['Config Type']) == 'police' or k:find('police', 1, true) ~= nil
      or k:find('sheriff', 1, true) ~= nil or k:find('ranger', 1, true) ~= nil   -- always a boolean
end

-- Same jbeam info fields for stock and mods: config info_<cfg>.json first, model info.json as fallback.
local function isOffroad(model, c)
  local t = lc(c.Type or model.Type)
  if t ~= 'car' and t ~= 'truck' then return false end          -- drops props, trailers, loaders, simple_traffic
  local body  = lc(c['Body Style'] or model['Body Style'])
  local drive = string.upper(tostring(c.Drivetrain or model.Drivetrain or ''))
  local score = tonumber(c['Off-Road Score'])
  if OFF_BODY[body] then return true end                         -- ATV / UTV / buggy
  if score and score >= 50 then return true end                  -- built off-roaders of any body
  if DRIVE_4X[drive] and TOUGH_BODY[body] then return true end   -- 4WD SUVs and pickups (catches mods with no score)
  return false
end

local function buildGroup(amount, wantPolice)
  local pool, total = {}, 0
  for _, m in pairs(core_vehicles.getModelList().models or {}) do
    local data = core_vehicles.getModel(m.key) or {}
    local model = data.model or m
    for key, c in pairs(data.configs or {}) do
      if isOffroad(model, c) and isPolice(key, c) == wantPolice then
        local pop = tonumber(c.Population) or 0
        if pop <= 0 then pop = 500 end                           -- unrated mod configs get a fair share
        local w = math.sqrt(pop)                                 -- flatten so ATVs/buggies still appear
        pool[#pool + 1] = {model = m.key, config = key, w = w}
        total = total + w
      end
    end
  end
  local out = {}
  for _ = 1, amount do
    if total <= 0 then break end
    local r = math.random() * total
    for _, p in ipairs(pool) do
      r = r - p.w
      if r <= 0 then
        out[#out + 1] = {model = p.model, config = p.config}
        total = total - p.w * 0.8; p.w = p.w * 0.2             -- damp repeats
        break
      end
    end
  end
  log('I', logTag, string.format('built %s group: %d vehicles from %d off-road configs',
    wantPolice and 'police' or 'traffic', #out, #pool))
  return out
end

local function restore()
  local tu = gameplay_traffic_trafficUtils
  if orig and tu then
    tu.createTrafficGroup, tu.createPoliceGroup = orig.traffic, orig.police
    log('I', logTag, 'stock traffic pool restored')
  end
  orig = nil
end

local function apply()
  -- Patch only on turkey_bay. If a level change left the wrappers in place, put the originals back.
  if getCurrentLevelIdentifier() ~= LEVEL then
    if orig then restore() end
    return
  end
  if orig then return end
  if not gameplay_traffic_trafficUtils then extensions.load('gameplay_traffic_trafficUtils') end
  local tu = gameplay_traffic_trafficUtils
  if not tu then return end
  orig = {traffic = tu.createTrafficGroup, police = tu.createPoliceGroup}
  tu.createTrafficGroup = function(amount, ...)
    if MAX_TRAFFIC > 0 then amount = math.min(amount or MAX_TRAFFIC, MAX_TRAFFIC) end
    local g = buildGroup(amount, false)
    if g[1] then return g end
    return orig.traffic(amount, ...)                             -- nothing matched: fall back to stock
  end
  tu.createPoliceGroup = function(amount, ...)
    local g = buildGroup(amount, true)
    if g[1] then return g end
    return orig.police(amount, ...)
  end
  log('I', logTag, 'off-road traffic pool active')
end

M.onClientStartMission = apply
M.onWorldReadyState    = function(state) if state == 2 then apply() end end
M.onClientEndMission   = restore
M.onExtensionLoaded    = apply                                   -- covers loading mid-level
M.onExtensionUnloaded  = restore
return M
