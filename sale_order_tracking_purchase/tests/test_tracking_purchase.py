from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'sale_order_tracking_purchase')
class TestTrackingPurchase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Stage = env['sale.order.tracking.stage']
        Stage.search([('company_id', '=', env.company.id)]).active = False
        cls.s10 = Stage.create({'name': 'Confirmée', 'sequence': 10, 'trigger_type': 'confirm'})
        cls.s15 = Stage.create({'name': 'Commandée chez le fournisseur', 'sequence': 15,
                                'trigger_type': 'purchase_confirmed'})
        cls.s18 = Stage.create({'name': 'Reçue du fournisseur', 'sequence': 18,
                                'trigger_type': 'purchase_received'})
        cls.s40 = Stage.create({'name': 'Livrée', 'sequence': 40, 'trigger_type': 'delivered'})
        mto = env.ref('stock.route_warehouse0_mto')
        mto.active = True
        buy = env.ref('purchase_stock.route_warehouse0_buy')
        vendor = env['res.partner'].create({'name': 'Fournisseur verres'})
        cls.product = env['product.product'].create({
            'name': 'Verre sur commande', 'type': 'consu', 'is_storable': True,
            'route_ids': [Command.set((mto | buy).ids)],
            'seller_ids': [Command.create({'partner_id': vendor.id, 'price': 10.0})],
        })
        cls.customer = env['res.partner'].create({'name': 'Client achats'})

    def _validate(self, picking):
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')

    # AC 17
    def test_17_purchase_triggers(self):
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 1})],
        })
        order.action_confirm()
        purchase = order._get_purchase_orders()
        self.assertEqual(len(purchase), 1)
        self.assertEqual(purchase.state, 'draft')
        self.assertEqual(order.tracking_stage_id, self.s10)
        timeline = {step['stage']: step for step in order._tracking_get_timeline()}
        self.assertIn(self.s15, timeline, "L'étape achat apparaît dès que l'achat existe")
        self.assertEqual(timeline[self.s15]['state'], 'todo')

        purchase.button_confirm()
        self.assertEqual(order.tracking_stage_id, self.s15)

        receipt = purchase.picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')
        self._validate(receipt)
        self.assertEqual(order.tracking_stage_id, self.s18)

    def test_17b_no_purchase_hides_stage(self):
        product = self.env['product.product'].create({'name': 'Stock', 'type': 'consu'})
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 1})],
        })
        order.action_confirm()
        stages = [step['stage'] for step in order._tracking_get_timeline()]
        self.assertNotIn(self.s15, stages)
        self.assertNotIn(self.s18, stages)
