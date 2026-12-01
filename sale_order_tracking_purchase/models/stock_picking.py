from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _tracking_get_orders_to_refresh(self):
        return super()._tracking_get_orders_to_refresh() | self.sudo().purchase_id._get_sale_orders()
