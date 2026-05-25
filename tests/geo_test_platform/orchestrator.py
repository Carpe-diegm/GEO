import yaml
import os
import sys

from tests.geo_test_platform.registry import PluginRegistry
from tests.geo_test_platform.event_bus import EventBus, OutputMode

class Orchestrator:
    def __init__(self, profile_path, output_mode=OutputMode.STDOUT):
        self.registry = PluginRegistry()
        self.registry.load_plugins()
        self.event_bus = EventBus(mode=output_mode)
        
        with open(profile_path, 'r') as f:
            self.profile = yaml.safe_load(f)
            
    def run(self):
        plugins_to_run = self.profile.get("plugins", [])
        settings = self.profile.get("settings", {})
        
        self.event_bus.emit("orchestrator", "init", "profile_loaded", "info", {"profile_name": self.profile.get("name")})
        
        for plugin_name in plugins_to_run:
            plugin = self.registry.get_plugin(plugin_name)
            if not plugin:
                self.event_bus.emit("orchestrator", "execution", "plugin_not_found", "error", {"plugin": plugin_name})
                continue
                
            self.event_bus.emit(plugin_name, plugin.phase, "plugin_start", "info", {})
            
            context = {"settings": settings}
            try:
                plugin.setup()
                plugin.execute(self.event_bus, context)
                plugin.validate(context)
            except Exception as e:
                self.event_bus.emit(plugin_name, plugin.phase, "plugin_error", "error", {"error": str(e)})
                sys.exit(1)
            finally:
                plugin.teardown()
                
            self.event_bus.emit(plugin_name, plugin.phase, "plugin_complete", "info", {})
            
        self.event_bus.emit("orchestrator", "complete", "run_success", "info", {})
