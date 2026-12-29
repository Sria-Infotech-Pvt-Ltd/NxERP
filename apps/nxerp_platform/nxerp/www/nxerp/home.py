"""The public Home page: "/" for a guest (see `nxerp.public_site.website_user_home_page`) and /nxerp/home for anyone.

Read-only. Lists the installed products from the registry; creates nothing and grants nothing.
"""

import frappe
from frappe import _

from nxerp import public_catalog, public_site

no_cache = True  # the header and the product buttons differ for a signed-in visitor


def get_context(context):
	public_site.send_to_public_site()
	public_site.base_context(
		context,
		title=_("{0}: your business applications in one place").format(public_site.branding.PLATFORM_NAME),
		description=_("One place for the business applications your team uses."),
		active="home",
		canonical=frappe.utils.get_url("/"),
	)
	context.products = public_site.products()
	context.icons = public_catalog.ICONS
	context.solutions = public_catalog.PAGES["solutions"]["blocks"]
