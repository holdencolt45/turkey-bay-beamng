-- Loads the Turkey Bay traffic filter. It only acts while levels/turkey_bay is loaded.
-- The live mod had no scripts/turkey_bay/modScript.lua (checked 2026-11-22), so this file is new.
-- modmanager.lua wraps extensions.load and warns unless the unload mode is already manual.
setExtensionUnloadMode('turkeyBay_traffic', 'manual')
extensions.load('turkeyBay_traffic')
