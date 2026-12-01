from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.sale_order_tracking.models.sale_order import TRACKING_ALPHABET, SaleOrder

from .common import TrackingCommon


@tagged('post_install', '-at_install', 'sale_order_tracking')
class TestTrackingEngine(TrackingCommon):

    def _timeline_stages(self, order):
        return [step['stage'] for step in order._tracking_get_timeline()]

    # AC 1
    def test_01_confirm_generates_code_and_first_stage(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self.assertEqual(order.tracking_stage_id, self.s10)
        line = order.tracking_line_ids.filtered(lambda l: l.stage_id == self.s10)
        self.assertTrue(line.date_reached)
        self.assertEqual(len(order.tracking_code), 8)
        self.assertTrue(set(order.tracking_code) <= set(TRACKING_ALPHABET))
        self.assertEqual(order.tracking_code_display, f"{order.tracking_code[:4]}-{order.tracking_code[4:]}")
        other = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self.assertNotEqual(order.tracking_code, other.tracking_code)
        self.assertTrue(order.tracking_url.endswith(f"/track/{order.tracking_code}"))

    # AC 2
    def test_02_chain_a_progression(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s20)
        self._validate(self._open(order, self.wh_a, 'PACK'))
        self.assertEqual(order.tracking_stage_id, self.s30)
        self.assertEqual(order.tracking_pickup_shop, self.wh_a.name)
        self._validate(self._open(order, self.wh_a, 'OUT'))
        self.assertEqual(order.tracking_stage_id, self.s40)

    # AC 3
    def test_03_chain_b_ready_only_at_shop(self):
        order = self._confirm(self._make_order(self.wh_b, self.p_mto_a))
        self._run_chain_b(order, until=(self.wh_a, 'PACK'))
        self.assertEqual(order.tracking_stage_id, self.s20,
                         "Arrivée en sortie A (atelier) : la marchandise n'est pas encore à la boutique B")
        self._validate(self._open(order, self.wh_a, 'OUT'))
        self._validate(self._open(order, self.wh_b, 'IN'))
        self.assertEqual(order.tracking_stage_id, self.s20)
        self._validate(self._open(order, self.wh_b, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s30)
        self.assertEqual(order.tracking_pickup_shop, self.wh_b.name)
        self.assertEqual(order.tracking_pickup_name, 'Boutique B · 9h-19h')

    # AC 4
    def test_04_skipped_stages_without_date(self):
        s25 = self.env['sale.order.tracking.stage'].create({
            'name': 'Contrôle final', 'sequence': 25, 'trigger_type': 'manual',
        })
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        with patch.object(SaleOrder, '_tracking_refresh', autospec=True, return_value=None):
            self._run_chain_a(order)
        self.assertEqual(order.tracking_stage_id, self.s10)
        order._tracking_refresh()
        self.assertEqual(order.tracking_stage_id, self.s40)
        lines = {l.stage_id: l for l in order.tracking_line_ids}
        dates = {lines[s].date_reached for s in (self.s20, self.s30, self.s40)}
        self.assertEqual(len(dates), 1)
        self.assertTrue(dates.pop())
        self.assertIn(s25, lines)
        self.assertFalse(lines[s25].date_reached)
        step = next(s for s in order._tracking_get_timeline() if s['stage'] == s25)
        self.assertEqual(step['state'], 'done')
        self.assertFalse(step['date'])

    # AC 5
    def test_05_backorder_blocks_stage(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a, qty=2))
        pick = self._open(order, self.wh_a, 'PICK')
        self._validate(pick, qty=1, backorder=True)
        self.assertEqual(order.tracking_stage_id, self.s10)
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s20)

    # AC 6
    def test_06_two_picks_both_required(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        first = self._open(order, self.wh_a, 'PICK')
        first.printed = True  # bon imprimé : les nouveaux besoins partent dans un autre PICK
        order.write({'order_line': [Command.create({'product_id': self.p_stock_a2.id, 'product_uom_qty': 1})]})
        picks = self._pickings(order, self.wh_a, 'PICK')
        self.assertEqual(len(picks), 2)
        self._validate(first)
        self.assertEqual(order.tracking_stage_id, self.s10)
        self._validate((picks - first))
        self.assertEqual(order.tracking_stage_id, self.s20)

    # AC 7
    def test_07_stage_without_operation_hidden(self):
        order = self._confirm(self._make_order(self.wh_b, self.p_stock_b))
        self.assertNotIn(self.s20, self._timeline_stages(order))
        self._validate(self._open(order, self.wh_b, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s30)
        self._validate(self._open(order, self.wh_b, 'OUT'))
        self.assertEqual(order.tracking_stage_id, self.s40)
        self.assertNotIn(self.s20, self._timeline_stages(order))
        self.assertNotIn(self.s20, order.tracking_line_ids.stage_id)

    # AC 8
    def test_08_no_pickup_location_hides_ready(self):
        self.pickup_b.is_customer_pickup = False
        order = self._confirm(self._make_order(self.wh_b, self.p_stock_b))
        self.assertNotIn(self.s30, self._timeline_stages(order))

    # AC 9
    def test_09_monotonic(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._run_chain_a(order, until='PACK')
        self.assertEqual(order.tracking_stage_id, self.s30)
        pack = self._pickings(order, self.wh_a, 'PACK')
        wizard = self.env['stock.return.picking'].with_context(
            active_id=pack.id, active_ids=pack.ids, active_model='stock.picking').create({})
        wizard.product_return_moves.quantity = 1
        wizard.action_create_returns()
        self.assertTrue(order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')
                                                   and p.location_dest_id.usage != 'customer'))
        order._tracking_refresh()
        self.assertEqual(order.tracking_stage_id, self.s30)

    # AC 10
    def test_10_no_write_without_change(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s20)
        model_cls = type(order)
        with patch.object(model_cls, 'write', autospec=True, side_effect=model_cls.write) as write_mock:
            order._tracking_refresh()
        self.assertEqual(write_mock.call_count, 0)

    # AC 11
    def test_11_refresh_error_never_blocks_validation(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        pick = self._open(order, self.wh_a, 'PICK')
        with patch.object(SaleOrder, '_tracking_refresh', autospec=True, side_effect=Exception("boom")), \
                self.assertLogs('odoo.addons.sale_order_tracking.models.sale_order', level='ERROR') as logs:
            self._validate(pick)
        self.assertEqual(pick.state, 'done')
        self.assertIn('erreur de rafraîchissement', logs.output[0])

    # AC 12
    def test_12_cancel_and_reconfirm(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._run_chain_a(order, until='PACK')
        self.assertEqual(order.tracking_stage_id, self.s30)
        order.tracking_notified_stage_id = self.s30
        code = order.tracking_code
        order.with_context(disable_cancel_warning=True).action_cancel()
        self.assertEqual(order.state, 'cancel')
        self.assertFalse(order.tracking_stage_id)
        self.assertFalse(order.tracking_line_ids)
        self.assertEqual(order.tracking_code, code)
        self.assertEqual(order.tracking_notified_stage_id, self.s30)
        order.action_draft()
        order.action_confirm()
        self.assertEqual(order.tracking_code, code)
        # Les opérations déjà validées (PICK, PACK) ne sont pas annulées : l'étape est recalculée
        # sur les faits physiques, et le pointeur de notification aligné dessus (#6).
        self.assertTrue(order.tracking_stage_id)
        self.assertEqual(order.tracking_notified_stage_id, order.tracking_stage_id)
        self._age_stage(order, minutes=30)
        with patch.object(SaleOrder, '_tracking_send_notification', autospec=True) as send:
            self.env['sale.order']._cron_tracking_notify()
        send.assert_not_called()

    # AC 13
    def test_13_manual_stage(self):
        s25 = self.env['sale.order.tracking.stage'].create({
            'name': 'Contrôle final', 'sequence': 25, 'trigger_type': 'manual',
        })
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s20)
        self.assertTrue(order.tracking_manual_available, "Bouton visible : une étape manuelle reste à valider")
        order.with_user(self.salesman).action_tracking_mark_manual()
        self.assertEqual(order.tracking_stage_id, s25)
        order.invalidate_recordset(['tracking_manual_available'])
        self.assertFalse(order.tracking_manual_available, "Bouton masqué : plus rien à valider")
        self.assertTrue(order.tracking_line_ids.filtered(lambda l: l.stage_id == s25).date_reached)
        with self.assertRaises(UserError):
            order.action_tracking_mark_manual()

    def test_13b_no_manual_stage_hides_button(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self.assertFalse(order.tracking_manual_available)

    # AC 14
    def test_14_backfill_reconstructs_dates_silently(self):
        old = fields.Datetime.now() - timedelta(days=60)
        o1 = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        o2 = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(o2, self.wh_a, 'PICK'))
        o3 = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._run_chain_a(o3)
        orders = o1 | o2 | o3
        orders.picking_ids.filtered(lambda p: p.state == 'done').write({'date_done': old})
        orders.write({'date_order': old})
        orders.tracking_line_ids.unlink()
        orders.write({'tracking_code': False, 'tracking_stage_id': False, 'tracking_stage_date': False,
                      'tracking_notified_stage_id': False, 'tracking_alerted_stage_id': False})
        self.env['sale.order']._tracking_backfill()
        expected = {o1: self.s10, o2: self.s20, o3: self.s40}
        for order, stage in expected.items():
            self.assertEqual(len(order.tracking_code), 8)
            self.assertEqual(order.tracking_stage_id, stage)
            self.assertEqual(order.tracking_notified_stage_id, stage)
            self.assertEqual(order.tracking_alerted_stage_id, stage)
            for line in order.tracking_line_ids:
                self.assertEqual(line.date_reached, old, "%s / %s" % (order.name, line.stage_id.name))
        with patch.object(SaleOrder, '_tracking_send_notification', autospec=True) as send, \
                patch.object(SaleOrder, '_tracking_schedule_late_activity', autospec=True) as late:
            self.env['sale.order']._cron_tracking_notify()
            self.env['sale.order']._cron_tracking_late()
        send.assert_not_called()
        late.assert_not_called()

    # AC 15
    def test_15_picking_type_stage_requires_types(self):
        with self.assertRaises(ValidationError):
            self.env['sale.order.tracking.stage'].create({
                'name': 'Sans type', 'trigger_type': 'picking_type',
            })

    # AC 16
    def test_16_transit_is_not_delivery(self):
        order = self._confirm(self._make_order(self.wh_b, self.p_mto_a))
        self._run_chain_b(order, until=(self.wh_a, 'OUT'))
        out_a = self._pickings(order, self.wh_a, 'OUT')
        self.assertEqual(out_a.picking_type_id.code, 'outgoing')
        self.assertEqual(out_a.location_dest_id.usage, 'transit')
        self.assertNotEqual(order.tracking_stage_id, self.s40)

    # AC 18
    def test_18_stage_configuration_change(self):
        orders = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        o2 = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._run_chain_a(o2, until='PACK')
        orders |= o2
        old_stages = self.s10 | self.s20 | self.s30 | self.s40
        old_stages.active = False
        Stage = self.env['sale.order.tracking.stage']
        n10 = Stage.create({'name': 'Enregistrée', 'sequence': 10, 'trigger_type': 'confirm', 'notify': True})
        n30 = Stage.create({'name': 'Disponible', 'sequence': 30, 'trigger_type': 'pickup_location', 'notify': True})
        new_stages = n10 | n30
        self.env['sale.order']._tracking_backfill(reset=True)
        self.assertEqual(orders[0].tracking_stage_id, n10)
        self.assertEqual(o2.tracking_stage_id, n30)
        for order in orders:
            self.assertTrue(order.tracking_line_ids.stage_id <= new_stages)
            self.assertEqual(order.tracking_notified_stage_id, order.tracking_stage_id)
        with patch.object(SaleOrder, '_tracking_send_notification', autospec=True) as send:
            self.env['sale.order']._cron_tracking_notify()
        send.assert_not_called()

        # Étape courante archivée sans rattrapage : remise à zéro au prochain rafraîchissement.
        o3 = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self.assertEqual(o3.tracking_stage_id, n10)
        n10.active = False
        n5 = Stage.create({'name': 'Reçue', 'sequence': 5, 'trigger_type': 'confirm'})
        self._validate(self._open(o3, self.wh_a, 'PICK'))
        self.assertEqual(o3.tracking_stage_id, n5)
        # Changement de configuration : silencieux, l'étape recalculée n'est pas renotifiée.
        self.assertEqual(o3.tracking_notified_stage_id, n5)
        self.assertTrue(o3.tracking_line_ids.stage_id <= (n5 | n30))

    # F2 : le recalcul ne détruit rien
    def test_19_backfill_is_not_destructive(self):
        s25 = self.env['sale.order.tracking.stage'].create({
            'name': 'Contrôle final', 'sequence': 25, 'trigger_type': 'manual',
        })
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        order.action_tracking_mark_manual()
        self.assertEqual(order.tracking_stage_id, s25)
        order.tracking_notified_stage_id = self.s30  # client déjà prévenu d'une étape plus avancée
        self._age_stage(order, days=4)
        order.tracking_stage_id.max_days = 3
        self.env['sale.order']._cron_tracking_late()
        activity = order.tracking_late_activity_id
        self.assertTrue(activity)
        order._tracking_backfill(reset=True)
        self.assertEqual(order.tracking_stage_id, s25, "Étape manuelle validée conservée")
        self.assertTrue(order.tracking_line_ids.filtered(lambda l: l.stage_id == s25).date_reached)
        self.assertEqual(order.tracking_notified_stage_id, self.s30, "Marqueur jamais abaissé")
        self.assertTrue(activity.exists(), "Activité de retard ouverte conservée")
        self.assertTrue(order.tracking_late)

    def test_19b_backfill_keeps_late_order_alertable(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        order.tracking_alerted_stage_id = self.s10
        self._age_stage(order, days=4)
        order._tracking_backfill(reset=True)
        self.assertEqual(order.tracking_stage_id, self.s20)
        self.env['sale.order']._cron_tracking_late()
        self.assertTrue(order.tracking_late, "Un retard réel reste alertable après recalcul")

    # F3 : étapes utilisées
    def test_20_used_stage_cannot_be_deleted(self):
        self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        with self.assertRaises(UserError):
            self.s10.unlink()

    def test_21_reordering_stages_recomputes_silently(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._run_chain_a(order, until='PACK')
        self.assertEqual(order.tracking_stage_id, self.s30)
        order.tracking_notified_stage_id = self.s30
        self.s30.sequence = 15  # « Prête » placée avant « Montage »
        self.assertEqual(order.tracking_stage_id, self.s20)
        self.assertEqual(order.tracking_notified_stage_id, self.s20,
                         "Marqueur aligné sur le nouvel ordre : aucune renotification")
        with patch.object(SaleOrder, '_tracking_send_notification', autospec=True) as send:
            self._age_stage(order, minutes=30)
            self.env['sale.order']._cron_tracking_notify()
        send.assert_not_called()

    # F4 : droits
    def test_22_manual_stage_requires_write_access(self):
        self.env['sale.order.tracking.stage'].create({
            'name': 'Contrôle final', 'sequence': 25, 'trigger_type': 'manual',
        })
        other = self.salesman.copy({'login': 'vendeur_suivi_2', 'name': 'Autre vendeur'})
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        with self.assertRaises(AccessError):
            order.with_user(other).action_tracking_mark_manual()

    # F11 : commande sans opération
    def test_23_order_without_operations(self):
        service = self.env['product.product'].create({'name': 'Contrôle de vue', 'type': 'service'})
        order = self._confirm(self._make_order(self.wh_a, service))
        stages = self._timeline_stages(order)
        self.assertEqual(stages, [self.s10])
        self.s10.max_days = 15
        self._age_stage(order, days=20)
        self.env['sale.order']._cron_tracking_late()
        self.assertFalse(order.tracking_late)

    # F13 : contact
    def test_24_contact_matching(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self.customer.email = 'Client <client@ex.sn>; autre@ex.sn'
        Order = self.env['sale.order']
        self.assertEqual(Order._tracking_find_by_name_contact(order.name, 'AUTRE@ex.sn'), order)
        self.assertEqual(Order._tracking_find_by_name_contact(order.name, 'client@ex.sn'), order)
        self.assertFalse(Order._tracking_find_by_name_contact(order.name, 'x@ex.sn'))
