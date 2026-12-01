from odoo import models

PURCHASE_TRIGGERS = ('purchase_confirmed', 'purchase_received')


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _tracking_purchase_orders(self):
        self.ensure_one()
        return self.sudo()._get_purchase_orders().filtered(lambda po: po.state != 'cancel')

    def _tracking_purchase_receipts(self):
        return self._tracking_purchase_orders().picking_ids.filtered(
            lambda p: p.state != 'cancel' and p.picking_type_code == 'incoming'
        )

    def _tracking_trigger_reached_extra(self, stage):
        if stage.trigger_type == 'purchase_confirmed':
            return any(po.state in ('purchase', 'done') for po in self._tracking_purchase_orders())
        if stage.trigger_type == 'purchase_received':
            receipts = self._tracking_purchase_receipts()
            return bool(receipts) and all(p.state == 'done' for p in receipts)
        return super()._tracking_trigger_reached_extra(stage)

    def _tracking_stage_applicable_extra(self, stage):
        if stage.trigger_type in PURCHASE_TRIGGERS:
            return bool(self._tracking_purchase_orders())
        return super()._tracking_stage_applicable_extra(stage)

    def _tracking_reached_date_extra(self, stage):
        if stage.trigger_type == 'purchase_confirmed':
            dates = self._tracking_purchase_orders().filtered('date_approve').mapped('date_approve')
            return max(dates) if dates else False
        if stage.trigger_type == 'purchase_received':
            dates = self._tracking_purchase_receipts().filtered('date_done').mapped('date_done')
            return max(dates) if dates else False
        return super()._tracking_reached_date_extra(stage)
