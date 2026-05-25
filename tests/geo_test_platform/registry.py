import importlib
import pkgutil
import os

from tests.geo_test_platform.api import TestPlugin

class PluginRegistry:
    def __init__(self):
        self.plugins = {}

    def load_plugins(self, package_name="tests.geo_test_platform.plugins"):
        try:
            package = importlib.import_module(package_name)
        except ImportError:
            return
            
        prefix = package.__name__ + "."
        for _, modname, _ in pkgutil.iter_modules(package.__path__, prefix):
            module = importlib.import_module(modname)
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if isinstance(attr, type) and issubclass(attr, TestPlugin) and attr is not TestPlugin:
                    plugin_instance = attr()
                    self.plugins[plugin_instance.name] = plugin_instance
                    
    def get_plugin(self, name):
        return self.plugins.get(name)

    def get_all(self):
        return self.plugins.values()
