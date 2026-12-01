from odoo import fields, models


class SaleOrderTrackingStage(models.Model):
    _inherit = 'sale.order.tracking.stage'

    trigger_type = fields.Selection(
        selection_add=[
            ('purchase_confirmed', "Achat lié confirmé"),
            ('purchase_received', "Réception liée validée"),
        ],
        ondelete={'purchase_confirmed': 'set default', 'purchase_received': 'set default'},
    )
