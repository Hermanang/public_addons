from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _action_done(self):
        res = super()._action_done()
        # Après super() : états « done » posés et pickings poussés (push rules) déjà créés.
        self._tracking_get_orders_to_refresh()._tracking_refresh_safe()
        return res

    def action_cancel(self):
        res = super().action_cancel()
        if not self.env.context.get('tracking_skip_refresh'):
            # Un picking annulé peut débloquer une étape (« toutes les opérations validées »).
            self._tracking_get_orders_to_refresh()._tracking_refresh_safe()
        return res

    def _tracking_get_orders_to_refresh(self):
        """Commandes dont le suivi dépend de ces pickings (point d'extension du pont achats)."""
        return self.sudo().sale_id
