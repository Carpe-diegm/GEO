import heapq
from typing import List, Dict, Any
from datetime import datetime
from backend.app.core.backtest.portfolio_engine import PortfolioEngine
from backend.app.core.backtest.execution_engine import ExecutionEngine
from backend.app.core.decision.engine import DecisionEngine

class BacktestRunner:
    def __init__(self):
        self.event_queue = [] # Priority Queue: (timestamp, priority_level, event_type, data)
        self.portfolio = PortfolioEngine()
        self.execution = ExecutionEngine()
        self.current_time = None
        
        # Priorities: 1. Market Data, 2. News, 3. Signals, 4. Decision, 5. Execution, 6. Portfolio Update
        self.priority_map = {
            "MARKET_DATA": 1,
            "NEWS": 2,
            "SIGNAL": 3,
            "DECISION": 4,
            "EXECUTION": 5,
            "PORTFOLIO_UPDATE": 6
        }

    def add_event(self, timestamp: datetime, event_type: str, data: Dict[str, Any]):
        priority = self.priority_map.get(event_type, 99)
        heapq.heappush(self.event_queue, (timestamp, priority, event_type, data))

    def run(self):
        current_prices = {}
        
        while self.event_queue:
            timestamp, priority, event_type, data = heapq.heappop(self.event_queue)
            self.current_time = timestamp
            
            if event_type == "MARKET_DATA":
                symbol = data["symbol"]
                current_prices[symbol] = data["close"]
                
                # Push a Portfolio Update event to trigger mark-to-market AFTER execution phase of this tick
                self.add_event(timestamp, "PORTFOLIO_UPDATE", {})
                
            elif event_type == "DECISION":
                # Decision output
                decision = data["decision"]
                if decision["action"] in ["BUY", "SELL"]:
                    self.add_event(timestamp, "EXECUTION", decision)
                    
            elif event_type == "EXECUTION":
                symbol = data["symbol"]
                action = data["action"]
                price = current_prices.get(symbol, 0.0)
                
                fill_result = self.execution.simulate_fill(
                    action=action,
                    price=price,
                    order_size=10, # Stub
                    avg_volume_5min=10000
                )
                
                if fill_result["status"] in ["FILLED", "PARTIAL"]:
                    self.portfolio.execute_trade(
                        symbol=symbol,
                        action=action,
                        fill_price=fill_result["fill_price"],
                        qty=fill_result["filled_qty"],
                        regime="TRENDING", # Stub
                        trade_id="stub_trade"
                    )
            
            elif event_type == "PORTFOLIO_UPDATE":
                self.portfolio.mark_to_market(current_prices)
