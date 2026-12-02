from odoo.tests import tagged

from .common import TrackingCommon


@tagged('post_install', '-at_install', 'sale_order_tracking')
class TestTrackingReport(TrackingCommon):

    # AC 32
    def test_32_tracking_code_on_order_pdf(self):
        Report = self.env['ir.actions.report']
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        html = Report._render_qweb_html('sale.report_saleorder', order.ids)[0].decode()
        self.assertIn('Code de suivi', html)
        self.assertIn(order.tracking_code_display, html)
        self.assertIn('/track', html)
        # Le lien n'est plus dans la rangée d'informations : une ligne à part, sous les conditions.
        informations = html.split('name="informations_tracking"', 1)[1].split('</div>\n', 2)
        self.assertNotIn('/track', ''.join(informations[:2]))
        self.assertIn('name="tracking_link"', html)

        order.company_id.tracking_public_url = 'https://suivi.example.com'
        html = Report._render_qweb_html('sale.report_saleorder', order.ids)[0].decode()
        self.assertIn('https://suivi.example.com/track', html)

        quotation = self._make_order(self.wh_a, self.p_stock_a)
        html = Report._render_qweb_html('sale.report_saleorder', quotation.ids)[0].decode()
        self.assertNotIn('Code de suivi', html)
        self.assertNotIn('name="tracking_link"', html)
