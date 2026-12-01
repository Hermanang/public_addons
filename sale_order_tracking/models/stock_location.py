from odoo import api, fields, models, tools

PICKUP_FIELDS = {'is_customer_pickup', 'warehouse_id', 'location_id', 'active'}


class StockLocation(models.Model):
    _inherit = 'stock.location'

    is_customer_pickup = fields.Boolean(
        "Emplacement de retrait client",
        help="Les commandes dont la marchandise arrive ici sont considérées prêtes à retirer.",
    )
    customer_pickup_info = fields.Text(
        "Informations de retrait (client)", translate=True,
        help="Affiché au client : boutique, adresse, horaires. À défaut, le nom de l'entrepôt.",
    )
    customer_pickup_phone = fields.Char(
        "Téléphone de la boutique (client)",
        help="Bouton « Appeler » de la page de suivi. À défaut, le téléphone de la société.",
    )
    customer_pickup_map_url = fields.Char(
        "Lien d'itinéraire (client)",
        help="Lien Google Maps (ou autre) de la boutique : bouton « Itinéraire » de la page de suivi.",
    )

    @api.model
    @tools.ormcache('warehouse_id')
    def _tracking_pickup_location_id(self, warehouse_id):
        """Emplacement de retrait client d'un entrepôt (mis en cache, F9)."""
        location = self.sudo().search([
            ('is_customer_pickup', '=', True), ('warehouse_id', '=', warehouse_id),
        ], order='id', limit=1)
        return location.id

    @api.model_create_multi
    def create(self, vals_list):
        locations = super().create(vals_list)
        if any(vals.get('is_customer_pickup') for vals in vals_list):
            self.env.registry.clear_cache()
        return locations

    def write(self, vals):
        res = super().write(vals)
        if PICKUP_FIELDS & set(vals):
            self.env.registry.clear_cache()
        return res
