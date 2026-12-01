from odoo import fields, models


class SaleOrderTrackingLine(models.Model):
    _name = 'sale.order.tracking.line'
    _description = "Historique d'étape de suivi client"
    _order = 'order_id, stage_id'

    order_id = fields.Many2one('sale.order', "Commande", required=True, ondelete='cascade', index=True)
    stage_id = fields.Many2one('sale.order.tracking.stage', "Étape", required=True, ondelete='cascade')
    stage_sequence = fields.Integer(related='stage_id.sequence', string="Séquence")
    date_reached = fields.Datetime(
        "Atteinte le", help="Vide : étape passée sans date (sautée).")

    _sql_constraints = [
        ('order_stage_uniq', 'unique(order_id, stage_id)',
         "Une étape ne peut apparaître qu'une fois dans l'historique d'une commande."),
    ]
