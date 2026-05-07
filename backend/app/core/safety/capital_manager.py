class CapitalManager:

    def __init__(self):
        self.soft_reserved = 0
        self.hard_locked = 0

    def soft_reserve(self, amount):
        self.soft_reserved += amount

    def hard_lock(self, amount):
        self.hard_locked += amount

    def release(self, amount):
        self.soft_reserved -= amount
        self.hard_locked -= amount
