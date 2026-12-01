{
    'name': 'Suivi de commande client - Achats',
    'version': '18.0.1.0.0',
    'category': 'Sales',
    'summary': "Déclencheurs d'étapes de suivi client basés sur les achats liés",
    'description': """
Suivi de commande client - Achats
=================================

Pont entre ``sale_order_tracking`` et les achats (installé automatiquement) :

* Déclencheur « Achat lié confirmé » ;
* Déclencheur « Réception liée validée ».

Le lien commande ↔ achat est le lien natif d'Odoo
(``sale.order._get_purchase_orders()``), sans analyse du champ « Origine ».
    """,
    'author': 'Otiten',
    'website': 'https://www.otiten.com',
    'license': 'LGPL-3',
    'depends': ['sale_order_tracking', 'sale_purchase_stock'],
    'data': [],
    'installable': True,
    'application': False,
    'auto_install': True,
}
