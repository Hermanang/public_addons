from odoo import models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    def button_approve(self, force=False):
        res = super().button_approve(force=force)
        # Confirmation effective (appelée par button_confirm hors double validation).
        self.sudo()._get_sale_orders()._tracking_refresh_safe()
        return res
