import time
import json
from enum import Enum

class OutputMode(Enum):
    STDOUT = "stdout"
    JSONL = "jsonl"
    WEBSOCKET = "websocket"

class EventBus:
    def __init__(self, mode=OutputMode.STDOUT):
        self.mode = mode
        self.events = []

    def emit(self, plugin_name, phase, event_type, severity, payload):
        event = {
            "timestamp": time.time(),
            "plugin": plugin_name,
            "phase": phase,
            "event_type": event_type,
            "severity": severity,
            "payload": payload
        }
        self.events.append(event)
        
        if self.mode == OutputMode.STDOUT:
            print(f"[{event['severity'].upper()}] [{event['phase']}] {event['plugin']} :: {event['event_type']} -> {event['payload']}")
        elif self.mode == OutputMode.JSONL:
            print(json.dumps(event))
            
    def get_all(self):
        return self.events
