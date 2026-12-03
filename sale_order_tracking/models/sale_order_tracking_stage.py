from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

# Icônes de la page publique (dessinées par le gabarit tracking_icon, aucune image externe).
TRACKING_ICONS = [
    ('check', "Document validé"),
    ('tool', "Outil (fabrication, atelier)"),
    ('box', "Colis"),
    ('truck', "Camion (expédition)"),
    ('bag', "Sac (retrait en boutique)"),
    ('check_circle', "Terminé"),
    ('star', "Étoile"),
    ('glasses', "Lunettes"),
]
# Icône proposée selon le déclencheur (modifiable ensuite sur l'étape).
TRACKING_DEFAULT_ICONS = {
    'confirm': 'check',
    'picking_type': 'tool',
    'manual': 'tool',
    'pickup_location': 'bag',
    'delivered': 'check_circle',
}


class SaleOrderTrackingStage(models.Model):
    _name = 'sale.order.tracking.stage'
    _description = "Étape de suivi client"
    _order = 'sequence, id'

    name = fields.Char("Libellé client", required=True, translate=True)
    description = fields.Text("Sous-texte affiché au client", translate=True)
    sequence = fields.Integer("Séquence", default=10)
    active = fields.Boolean("Active", default=True)
    company_id = fields.Many2one(
        'res.company', "Société", required=True, default=lambda self: self.env.company)
    trigger_type = fields.Selection(
        [
            ('confirm', "Confirmation de la commande"),
            ('picking_type', "Type(s) d'opération validé(s)"),
            ('pickup_location', "Arrivée à un emplacement de retrait client"),
            ('delivered', "Livraison au client validée"),
            ('manual', "Manuel (bouton dans la commande)"),
        ],
        string="Déclencheur", required=True, default='manual',
        help="Événement Odoo existant qui fait atteindre cette étape.\n"
             "Opérations : l'étape est atteinte quand toutes les opérations concernées "
             "(non annulées, reliquats compris) de la commande sont validées.",
    )
    icon = fields.Selection(
        TRACKING_ICONS, string="Icône", compute='_compute_icon', store=True, readonly=False,
        required=True, precompute=True,
        help="Icône affichée au client sur la page de suivi (étapes et anneau d'avancement).",
    )
    picking_type_ids = fields.Many2many(
        'stock.picking.type', string="Types d'opération",
        help="Préférer des types créés dès la confirmation (règles pull). "
             "Un type créé par une règle push n'apparaît qu'à son tour.",
    )
    notify = fields.Boolean(
        "Notifier le client",
        help="Une seule notification est envoyée pour la dernière étape atteinte, "
             "après le délai de stabilisation.",
    )
    sms_template_id = fields.Many2one(
        'sms.template', "Modèle SMS", domain=[('model', '=', 'sale.order')],
        help="À défaut, modèle SMS par défaut du module. Tout texte SMS doit rester "
             "en GSM-7 (pas de ê, â, î, ô, û, ç) pour tenir en un seul SMS de 160 caractères.",
    )
    mail_template_id = fields.Many2one(
        'mail.template', "Modèle d'email", domain=[('model', '=', 'sale.order')],
        help="À défaut, modèle d'email par défaut du module.",
    )
    max_days = fields.Integer(
        "Durée maximale (jours)",
        help="Au-delà, une activité d'alerte est créée sur la commande. 0 = pas d'alerte.",
    )
    alert_user_id = fields.Many2one(
        'res.users', "Responsable de l'alerte",
        help="À défaut, le vendeur de la commande.",
    )

    @api.depends('trigger_type')
    def _compute_icon(self):
        for stage in self:
            stage.icon = TRACKING_DEFAULT_ICONS.get(stage.trigger_type, 'box')

    @api.constrains('trigger_type', 'picking_type_ids')
    def _check_picking_types(self):
        for stage in self:
            if stage.trigger_type == 'picking_type' and not stage.picking_type_ids:
                raise ValidationError(self.env._(
                    "L'étape « %s » doit indiquer au moins un type d'opération.", stage.name))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        used = self.env['sale.order'].sudo().search_count([
            '|', '|',
            ('tracking_stage_id', 'in', self.ids),
            ('tracking_notified_stage_id', 'in', self.ids),
            ('tracking_alerted_stage_id', 'in', self.ids),
        ], limit=1)
        if used:
            raise UserError(self.env._(
                "Ces étapes sont utilisées par des commandes : archivez-les au lieu de les supprimer."))

    def write(self, vals):
        res = super().write(vals)
        if 'sequence' in vals and not self.env.context.get('tracking_skip_recompute'):
            # L'ordre des étapes porte la règle « on ne recule jamais » et le marqueur de
            # notification : on recalcule silencieusement les commandes concernées (F3).
            orders = self.env['sale.order'].sudo().search([
                ('state', '=', 'sale'), ('company_id', 'in', self.company_id.ids),
            ])
            if orders:  # recordset vide = toutes les commandes pour _tracking_backfill
                orders._tracking_backfill(reset=True)
        return res

    @api.model
    def _get_tracking_stages(self, company):
        return self.sudo().search([('company_id', '=', company.id)])
