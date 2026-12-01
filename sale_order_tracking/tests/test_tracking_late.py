from odoo.tests import tagged

from .common import TrackingCommon


@tagged('post_install', '-at_install', 'sale_order_tracking')
class TestTrackingLate(TrackingCommon):

    # AC 24
    def test_24_late_activity_lifecycle(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s20)
        self._age_stage(order, days=4)
        self.env['sale.order']._cron_tracking_late()
        activity = order.tracking_late_activity_id
        self.assertTrue(activity)
        self.assertEqual(activity.activity_type_id, self.env.ref('mail.mail_activity_data_todo'))
        self.assertIn('Suivi en retard', activity.summary)
        self.assertEqual(activity.user_id, self.salesman, "À défaut de responsable : le vendeur")
        self.assertTrue(order.tracking_late)
        self.assertIn(order, self.env['sale.order'].search([('tracking_late', '=', True)]))

        self.env['sale.order']._cron_tracking_late()
        self.assertEqual(len(order.activity_ids.filtered(lambda a: 'Suivi en retard' in (a.summary or ''))), 1)

        self._validate(self._open(order, self.wh_a, 'PACK'))
        self.assertEqual(order.tracking_stage_id, self.s30)
        self.assertFalse(order.tracking_late)
        self.assertFalse(activity.exists(), "L'activité de retard est marquée faite")
        self.assertFalse(order.tracking_late_activity_id)

    def test_24b_alert_user_and_not_late(self):
        manager = self.env.ref('base.user_admin')
        self.s20.alert_user_id = manager
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self._age_stage(order, days=2)
        self.env['sale.order']._cron_tracking_late()
        self.assertFalse(order.tracking_late, "2 jours < 3 jours : pas d'alerte")
        self._age_stage(order, days=4)
        self.env['sale.order']._cron_tracking_late()
        self.assertEqual(order.tracking_late_activity_id.user_id, manager)

    def test_24c_late_flag_follows_manual_closing(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self._age_stage(order, days=4)
        self.env['sale.order']._cron_tracking_late()
        self.assertTrue(order.tracking_late)
        order.tracking_late_activity_id.action_feedback(feedback="Vu avec l'atelier")
        self.env['sale.order']._cron_tracking_late()
        self.assertFalse(order.tracking_late, "Activité close à la main : plus « en retard »")
        self.assertFalse(order.tracking_late_activity_id, "Pas de nouvelle alerte pour la même étape")

    def test_24d_inactive_salesman_falls_back(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        self.salesman.active = False
        self._age_stage(order, days=4)
        self.env['sale.order']._cron_tracking_late()
        self.assertTrue(order.tracking_late_activity_id.user_id.active)
