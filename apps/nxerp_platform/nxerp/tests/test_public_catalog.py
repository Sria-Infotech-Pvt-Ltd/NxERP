"""The information pages and the linked and announced products: public, honest, and never a way into NXDESK."""

import re

import frappe
from frappe.tests import IntegrationTestCase

from nxerp import public_catalog, registry
from nxerp.tests.utils import Client

SLUGS = ("platform", "security", "solutions", "roadmap", "company", "partners", "get-in-touch")


class TestPublicCatalog(IntegrationTestCase):
	def get(self, path):
		return Client().get(path)

	def test_every_information_page_renders_for_a_guest(self):
		for slug in SLUGS:
			r = self.get(f"/{slug}")
			self.assertEqual(r.status_code, 200, slug)
			self.assertEqual(r.text.count("<h1"), 1, slug)
			self.assertIn(public_catalog.PAGES[slug]["title"], r.text, slug)
			for word in ("Traceback", "NXERP Access", "System Manager"):
				self.assertNotIn(word, r.text, f"{slug} shows {word!r}")

	def test_the_header_menus_and_footer_are_on_every_public_page(self):
		for path in ("/", "/products", "/platform", "/products/helpdesk", "/products/aira-hrms"):
			html = self.get(path).text
			for label in ("Products", "Platform", "Solutions", "Company"):
				self.assertIn(f">{label}", html, f"{path}: {label}")
			self.assertIn("nxp-foot-cols", html, path)
			self.assertIn('id="nxp-burger"', html, path)

	def test_a_linked_product_links_to_its_own_site_and_is_not_a_way_into_nxdesk(self):
		for item in public_catalog.LINKED:
			html = self.get(f"/products/{item.key}").text
			main = html.split("<main")[1]
			self.assertIn(item.title, html)
			self.assertNotIn("Coming soon", main, item.key)
			self.assertIn(f'href="{item.url}"', main, item.key)
			self.assertIn("own sign-in", main, item.key)
			for forbidden in ("/signup", "/get-started", "/login?app=", "/welcome/", "Open application"):
				self.assertNotIn(forbidden, main, f"{item.key}: {forbidden}")

	def test_a_linked_product_has_no_nxdesk_account_flow(self):
		for item in public_catalog.LINKED:
			for path in (f"/signup?app={item.key}", f"/get-started?product={item.key}"):
				self.assertEqual(self.get(path).status_code, 404, path)

	def test_linked_products_are_listed_apart_from_the_installed_ones(self):
		for path in ("/", "/products"):
			html = self.get(path).text
			self.assertEqual(
				re.findall(r'data-product="([^"]+)"', html), [e.key for e in registry.public_entries()], path
			)
			self.assertEqual(
				re.findall(r'data-linked="([^"]+)"', html), [item.key for item in public_catalog.LINKED], path
			)
			self.assertEqual(re.findall(r'data-upcoming="([^"]+)"', html), [u.key for u in public_catalog.UPCOMING], path)

	def test_an_installed_product_replaces_its_linked_entry(self):
		self.assertEqual(public_catalog.linked(("aira-hrms", "project-budgeting")), [])
		self.assertIsNone(public_catalog.linked_entry("aira-hrms", ("aira-hrms",)))
		self.assertIsNotNone(public_catalog.linked_entry("aira-hrms", ("erpnext", "helpdesk")))

	def test_linked_urls_are_plain_https_origins(self):
		for item in public_catalog.LINKED:
			self.assertRegex(item.url, r"^https://[a-z0-9.-]+/$", item.key)

	def test_catalogue_copy_follows_the_card_limits(self):
		for item in (*public_catalog.UPCOMING, *public_catalog.LINKED):
			self.assertLessEqual(len(item.tagline), registry.TAGLINE_MAX)
			self.assertLessEqual(len(item.summary), registry.SUMMARY_MAX + 40)
			self.assertLessEqual(len(item.features), registry.FEATURES_MAX)
			for feature in item.features:
				self.assertLessEqual(len(feature.split()), registry.FEATURE_WORDS_MAX)
			self.assertTrue(frappe.get_app_path("nxerp", "public", "images", item.logo.rsplit("/", 1)[1]))

	def test_page_copy_makes_no_unprovable_claims(self):
		text = " ".join(
			[b["title"] + " " + b.get("body", "") for p in public_catalog.PAGES.values() for b in p["blocks"]]
			+ [p["lead"] for p in public_catalog.PAGES.values()]
		).lower()
		for word in (
			"award",
			"certified",
			"iso 27001",
			"uptime",
			"customers worldwide",
			"trusted by",
			"best-in-class",
			"!",
		):
			self.assertNotIn(word, text, word)

	def test_every_icon_used_exists(self):
		for page in public_catalog.PAGES.values():
			for block in page["blocks"]:
				self.assertIn(block["icon"], public_catalog.ICONS)

	def test_the_contact_page_shows_contact_details_offices_and_a_working_form(self):
		html = self.get("/get-in-touch").text
		self.assertIn(public_catalog.CONTACT["phone"], html)
		self.assertIn(public_catalog.CONTACT["email"], html)
		for office in public_catalog.OFFICES:
			self.assertIn(office["name"], html)
		self.assertIn('id="nxp-enquiry"', html)
		self.assertIn("nxerp.api.enquiry.submit", html)

	def test_every_page_has_content_beyond_its_intro(self):
		for slug in SLUGS:
			page = public_catalog.PAGES[slug]
			self.assertTrue(page["blocks"] or page.get("sections"), slug)
			html = self.get(f"/{slug}").text
			main = html.split("<main", 1)[1].split("</main>", 1)[0]
			self.assertGreater(len(re.sub(r"<[^>]+>", " ", main)), 700, slug)

	def test_section_types_are_known_and_icons_exist(self):
		known = {"steps", "faq", "table", "story", "products", "contact", "offices", "form"}
		for slug, page in public_catalog.PAGES.items():
			for sec in page.get("sections", ()):
				self.assertIn(sec["type"], known, slug)
				self.assertTrue(sec["title"], slug)
		for group in public_catalog.NAV_STATIC:
			for child in group.get("children", ()):
				self.assertIn(child["icon"], public_catalog.ICONS, child["title"])

	def test_section_copy_makes_no_unprovable_claims(self):
		text = repr([p.get("sections", ()) for p in public_catalog.PAGES.values()]).lower()
		for word in ("award", "certified", "iso 27001", "uptime", "trusted by", "best-in-class", "gold partner", "!"):
			self.assertNotIn(word, text, word)

	def test_the_enquiry_form_stores_a_message_and_the_honeypot_stores_nothing(self):
		from nxerp.api import enquiry

		before = frappe.db.count("NXERP Enquiry")
		out = enquiry.submit("Test Person", "user@example.test", "Hello from a test", kind="Partnership", company="Example")
		self.assertIn("message", out)
		self.assertEqual(frappe.db.count("NXERP Enquiry"), before + 1)
		enquiry.submit("Bot", "bot@example.test", "spam", website="http://spam.example.test")
		self.assertEqual(frappe.db.count("NXERP Enquiry"), before + 1)
		with self.assertRaises(frappe.ValidationError):
			enquiry.submit("No Mail", "not-an-email", "Hello")
		with self.assertRaises(frappe.ValidationError):
			enquiry.submit("", "user@example.test", "Hello")
		frappe.db.rollback()
