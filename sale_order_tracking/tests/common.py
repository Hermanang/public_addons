"""Fixture « topologie Luxe » (TD21-1) avec le vrai moteur de procurement.

* Entrepôt A ``pick_pack_ship`` : PICK (Stock → Zone d'emballage, créé à la
  confirmation), PACK (→ Sortie A, créé par push), OUT (→ Clients, créé par push).
  La sortie de A est un emplacement de retrait client.
* Entrepôt B ``pick_ship`` réapprovisionné par A : chaîne A PICK → A PACK →
  A OUT (transit) → B IN → B PICK (→ Sortie B, retrait) → B OUT.

Aucun picking n'est créé à la main : tout passe par la confirmation et
``button_validate``.
"""
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import Form, TransactionCase

GSM7_CHARS = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
    "^{}\\[~]|€"  # table d'extension (2 septets chacun)
)


def _is_gsm7(text):
    return all(char in GSM7_CHARS for char in text)


class TrackingTopologyMixin:
    """Construit la topologie et les étapes de référence (utilisable avec tout TestCase)."""

    @classmethod
    def _setup_tracking_topology(cls):
        env = cls.env
        cls.company = env.company
        cls.company.write({
            'tracking_sms_enabled': True,
            'tracking_mail_enabled': True,
            'tracking_notify_delay': 15,
            'email': 'boutique@example.com',
        })
        Warehouse = env['stock.warehouse']
        cls.wh_a = Warehouse.create({
            'name': 'Atelier A', 'code': 'TKA', 'delivery_steps': 'pick_pack_ship',
        })
        cls.wh_b = Warehouse.create({
            'name': 'Boutique B', 'code': 'TKB', 'delivery_steps': 'pick_ship',
            'resupply_wh_ids': [Command.set(cls.wh_a.ids)],
        })
        cls.pickup_a = cls.wh_a.wh_output_stock_loc_id
        cls.pickup_b = cls.wh_b.wh_output_stock_loc_id
        cls.pickup_a.write({'is_customer_pickup': True, 'customer_pickup_info': 'Atelier A · 9h-19h'})
        cls.pickup_b.write({'is_customer_pickup': True, 'customer_pickup_info': 'Boutique B · 9h-19h'})

        mto = env.ref('stock.route_warehouse0_mto')
        mto.active = True
        resupply = cls.wh_b.resupply_route_ids[:1]
        Product = env['product.product']
        cls.p_stock_a = Product.create({'name': 'Monture A', 'type': 'consu', 'is_storable': True})
        cls.p_stock_a2 = Product.create({'name': 'Étui A', 'type': 'consu', 'is_storable': True})
        cls.p_stock_b = Product.create({'name': 'Solaire B', 'type': 'consu', 'is_storable': True})
        cls.p_mto_a = Product.create({
            'name': 'Verre MTO', 'type': 'consu', 'is_storable': True,
            'route_ids': [Command.set((mto | resupply).ids)],
        })
        Quant = env['stock.quant']
        Quant._update_available_quantity(cls.p_stock_a, cls.wh_a.lot_stock_id, 100)
        Quant._update_available_quantity(cls.p_stock_a2, cls.wh_a.lot_stock_id, 100)
        Quant._update_available_quantity(cls.p_mto_a, cls.wh_a.lot_stock_id, 100)
        Quant._update_available_quantity(cls.p_stock_b, cls.wh_b.lot_stock_id, 100)

        cls.type_pick_a = cls.wh_a.pick_type_id
        Stage = env['sale.order.tracking.stage']
        Stage.search([('company_id', '=', cls.company.id)]).active = False
        cls.s10 = Stage.create({
            'name': 'Commande confirmée', 'description': 'Nous préparons votre commande.',
            'sequence': 10, 'trigger_type': 'confirm', 'notify': True,
        })
        cls.s20 = Stage.create({
            'name': 'Montage en cours', 'description': "Vos verres sont montés par l'atelier.",
            'sequence': 20, 'trigger_type': 'picking_type',
            'picking_type_ids': [Command.set(cls.type_pick_a.ids)], 'max_days': 3,
        })
        cls.s30 = Stage.create({
            'name': 'Prête', 'description': 'Elle vous attend en boutique.',
            'sequence': 30, 'trigger_type': 'pickup_location', 'notify': True, 'max_days': 7,
        })
        cls.s40 = Stage.create({
            'name': 'Remise', 'description': 'Merci de votre confiance.',
            'sequence': 40, 'trigger_type': 'delivered',
        })
        cls.salesman = env['res.users'].create({
            'name': 'Vendeur suivi', 'login': 'vendeur_suivi', 'email': 'vendeur@example.com',
            'groups_id': [Command.set([env.ref('sales_team.group_sale_salesman').id,
                                       env.ref('stock.group_stock_user').id])],
        })
        cls.customer = env['res.partner'].create({
            'name': 'Client Suivi', 'phone': '+221 77 123 45 67', 'email': 'client@ex.sn',
        })

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _make_order(self, warehouse, products, qty=1, partner=None):
        return self.env['sale.order'].create({
            'partner_id': (partner or self.customer).id,
            'warehouse_id': warehouse.id,
            'user_id': self.salesman.id,
            'order_line': [Command.create({'product_id': p.id, 'product_uom_qty': qty}) for p in products],
        })

    def _confirm(self, order):
        order.action_confirm()
        return order

    def _validate(self, picking, qty=None, backorder=True):
        """Valide comme un utilisateur ; ``qty`` partielle → reliquat (ou non)."""
        picking.ensure_one()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty if qty is None else qty
            move.picked = True
        res = picking.button_validate()
        if isinstance(res, dict) and res.get('res_model') == 'stock.backorder.confirmation':
            wizard = Form.from_action(self.env, res).save()
            if backorder:
                wizard.process()
            else:
                wizard.process_cancel_backorder()
        self.assertEqual(picking.state, 'done', "Le picking %s doit être validé" % picking.name)
        return picking

    def _pickings(self, order, warehouse, code, states=None):
        """Pickings de la commande par (entrepôt, sequence_code du type)."""
        pickings = order.picking_ids.filtered(
            lambda p: p.picking_type_id.warehouse_id == warehouse and p.picking_type_id.sequence_code == code
        )
        if states:
            pickings = pickings.filtered(lambda p: p.state in states)
        return pickings.sorted('id')

    def _open(self, order, warehouse, code):
        picking = self._pickings(order, warehouse, code, states=('assigned', 'confirmed', 'waiting'))[:1]
        self.assertTrue(picking, "Aucun picking %s/%s ouvert pour %s" % (warehouse.code, code, order.name))
        return picking

    def _run_chain_b(self, order, until=None):
        """Valide la chaîne B (MTO depuis A) dans l'ordre réel, jusqu'à ``until`` inclus."""
        steps = [
            (self.wh_a, 'PICK'), (self.wh_a, 'PACK'), (self.wh_a, 'OUT'),
            (self.wh_b, 'IN'), (self.wh_b, 'PICK'), (self.wh_b, 'OUT'),
        ]
        for warehouse, code in steps:
            self._validate(self._open(order, warehouse, code))
            if until == (warehouse, code):
                break

    def _run_chain_a(self, order, until=None):
        for code in ('PICK', 'PACK', 'OUT'):
            self._validate(self._open(order, self.wh_a, code))
            if until == code:
                break

    def _age_stage(self, order, minutes=0, days=0):
        """Recule la date d'atteinte de l'étape courante (délai de stabilisation / retard)."""
        order.sudo().tracking_stage_date = fields.Datetime.now() - timedelta(minutes=minutes, days=days)


class TrackingCommon(TrackingTopologyMixin, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_tracking_topology()
