-- Loads the Turkey Bay review hopper. The extension stays idle unless
-- settings/turkey_bay_review_spots.json exists.
-- modmanager.lua warns unless the unload mode is already manual.
setExtensionUnloadMode('turkeyBay_review', 'manual')
extensions.load('turkeyBay_review')
