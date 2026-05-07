class ReconciliationEngine:

    def reconcile(self, broker_orders, internal_intents):
        mismatches = []

        for order in broker_orders:
            # Assuming order is a dictionary-like object with an 'id' attribute or key
            order_id = getattr(order, 'id', order.get('id', None))
            if order_id not in internal_intents:
                mismatches.append(order)

        return mismatches
