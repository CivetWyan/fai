-- The only player controlled here is the local, non-playing camera.
-- No RCON, no charting, no interventions in ThinkLive's actions or inventory.
do
  local function follow(viewer, bot)
    if viewer.controller_type ~= defines.controllers.spectator then
      if viewer.controller_type == defines.controllers.cutscene then viewer.exit_cutscene() end
      local pawn = viewer.character
      viewer.set_controller{type=defines.controllers.spectator}
      if pawn and pawn.valid then pawn.destroy() end
      viewer.game_view_settings.show_controller_gui = false
      viewer.game_view_settings.show_minimap = false
      viewer.game_view_settings.show_side_menu = false
      viewer.game_view_settings.show_research_info = false
      viewer.game_view_settings.show_alert_gui = false
      viewer.game_view_settings.show_hotkey_suggestions = false
      viewer.game_view_settings.show_surface_list = false
      viewer.game_view_settings.show_pins_gui = false
      viewer.game_view_settings.show_shortcut_bar = false
      viewer.clear_console()
      viewer.game_view_settings.show_entity_tooltip = false
      viewer.game_view_settings.update_entity_selection = false
      viewer.game_view_settings.show_entity_info = true
      viewer.zoom = 1.05
    end
    if not bot or not bot.connected then return end
    if viewer.surface ~= bot.surface or viewer.position.x ~= bot.position.x
        or viewer.position.y ~= bot.position.y then
      viewer.teleport(bot.position, bot.surface)
    end
  end
  local function update()
    local bot = game.get_player("ThinkLive")
    for _, viewer in pairs(game.connected_players) do
      if viewer.name ~= "ThinkLive" then follow(viewer, bot) end
    end
  end
  require("event_handler").add_lib{on_nth_tick={[1]=update}}
end
