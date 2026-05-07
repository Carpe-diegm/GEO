from typing import Dict, Any, List

class PortfolioEngine:
    def __init__(self, initial_capital: float = 10000.0):
        self.starting_capital = initial_capital
        self.cash = initial_capital
        self.equity = initial_capital
        self.peak_equity = initial_capital
        self.drawdown = 0.0
        self.open_positions = {}
        self.trade_history = []

    def execute_trade(self, symbol: str, action: str, fill_price: float, qty: int, regime: str, trade_id: str):
        if action == "BUY":
            cost = fill_price * qty
            if cost > self.cash:
                return False # Insufficient funds (handled upstream, but double checked here)
            
            self.cash -= cost
            if symbol not in self.open_positions:
                self.open_positions[symbol] = {"qty": 0, "avg_price": 0.0, "mae": 0.0, "mfe": 0.0, "entry_regime": regime}
                
            pos = self.open_positions[symbol]
            new_qty = pos["qty"] + qty
            pos["avg_price"] = ((pos["avg_price"] * pos["qty"]) + cost) / new_qty
            pos["qty"] = new_qty
            
        elif action == "SELL":
            if symbol not in self.open_positions or self.open_positions[symbol]["qty"] < qty:
                return False
                
            pos = self.open_positions[symbol]
            revenue = fill_price * qty
            self.cash += revenue
            
            realized_pnl = (fill_price - pos["avg_price"]) * qty
            pos["qty"] -= qty
            
            # Log closed trade internally
            self.trade_history.append({
                "trade_id": trade_id,
                "symbol": symbol,
                "realized_pnl": realized_pnl,
                "mae": pos["mae"],
                "mfe": pos["mfe"],
                "entry_regime": pos["entry_regime"]
            })
            
            if pos["qty"] == 0:
                del self.open_positions[symbol]
                
        return True

    def mark_to_market(self, current_prices: Dict[str, float]):
        """
        Continuous valuation of the portfolio equity and drawdowns.
        Must be called every timestep.
        """
        unrealized_pnl = 0.0
        
        for symbol, pos in self.open_positions.items():
            if symbol in current_prices:
                current_price = current_prices[symbol]
                pnl = (current_price - pos["avg_price"]) * pos["qty"]
                unrealized_pnl += pnl
                
                # Update Excursions (MAE/MFE)
                if pnl < pos["mae"]:
                    pos["mae"] = pnl
                if pnl > pos["mfe"]:
                    pos["mfe"] = pnl

        self.equity = self.cash + unrealized_pnl + sum(p["avg_price"] * p["qty"] for p in self.open_positions.values()) # wait, cash + unrealized + cost_basis
        self.equity = self.cash + sum(current_prices.get(sym, pos["avg_price"]) * pos["qty"] for sym, pos in self.open_positions.items())
        
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
            
        self.drawdown = (self.peak_equity - self.equity) / self.peak_equity if self.peak_equity > 0 else 0.0
