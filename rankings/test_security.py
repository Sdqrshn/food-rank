import os
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from .models import Category, Dish, PlacesUsage, ToEatItem

SECRET = "AliceSecret"


@override_settings(SECURE_SSL_REDIRECT=False)
class SecurityTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice@test.com", "alice@test.com", first_name="Alice")
        self.bob = User.objects.create_user("bob@test.com", "bob@test.com", first_name="Bob")
        self.cat_a = Category.objects.create(owner=self.alice, name=f"{SECRET}Cat", position=5)
        self.dish_a = Dish.objects.create(category=self.cat_a, restaurant=f"{SECRET}Restaurant")
        self.todo_a = ToEatItem.objects.create(owner=self.alice, restaurant=f"{SECRET}ToEat", position=3)
        self.cat_b = Category.objects.create(owner=self.bob, name="BobCat", position=0)
        self.dish_b = Dish.objects.create(category=self.cat_b, restaurant="BobRestaurant")
        self.a = APIClient()
        self.a.force_authenticate(self.alice)
        self.b = APIClient()
        self.b.force_authenticate(self.bob)
        self.anon = APIClient()

    # ---- seeing other people's data ----
    def test_lists_show_only_own_data(self):
        for url in ["/api/categories/?all=1", "/api/dishes/", "/api/to-eat/"]:
            r = self.b.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn(SECRET, r.content.decode(), url)

    def test_search_and_lookup_do_not_leak(self):
        r = self.b.get("/api/search/", {"q": SECRET})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(SECRET, r.content.decode())
        with mock.patch.dict(os.environ, {"GOOGLE_PLACES_API_KEY": ""}):
            leak = self.b.get("/api/places/autocomplete/", {"q": SECRET})
            self.assertNotIn(SECRET, leak.content.decode())
            mine = self.a.get("/api/places/autocomplete/", {"q": SECRET})
            self.assertIn(SECRET, mine.content.decode(), "sanity check: Alice should see her own")

    def test_search_finds_own_to_eat_entries(self):
        r = self.a.get("/api/search/", {"q": "ToEat"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["restaurant"] for x in r.json()["to_eat"]], [f"{SECRET}ToEat"])

    def test_delete_summary_counts_only_own(self):
        r = self.b.get("/api/auth/delete-summary/").json()
        self.assertEqual((r["categories"], r["dishes"], r["to_eat"]), (1, 1, 0))

    # ---- changing other people's data ----
    def test_cannot_read_change_or_delete_someone_elses_objects(self):
        targets = [
            ("categories", self.cat_a.id, {"name": "Hacked"}),
            ("dishes", self.dish_a.id, {"restaurant": "Hacked"}),
            ("to-eat", self.todo_a.id, {"restaurant": "Hacked"}),
        ]
        for route, pk, patch in targets:
            url = f"/api/{route}/{pk}/"
            self.assertEqual(self.b.get(url).status_code, 404, f"GET {url}")
            self.assertEqual(self.b.patch(url, patch, format="json").status_code, 404, f"PATCH {url}")
            self.assertEqual(self.b.delete(url).status_code, 404, f"DELETE {url}")
        self.cat_a.refresh_from_db()
        self.dish_a.refresh_from_db()
        self.todo_a.refresh_from_db()
        self.assertEqual(self.cat_a.name, f"{SECRET}Cat")
        self.assertEqual(self.dish_a.restaurant, f"{SECRET}Restaurant")
        self.assertEqual(self.todo_a.restaurant, f"{SECRET}ToEat")

    def test_cannot_put_dishes_into_someone_elses_category(self):
        r = self.b.post("/api/dishes/", {"category": self.cat_a.id, "restaurant": "Intruder"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Dish.objects.filter(restaurant="Intruder").exists())
        r = self.b.patch(f"/api/dishes/{self.dish_b.id}/", {"category": self.cat_a.id}, format="json")
        self.assertEqual(r.status_code, 400)
        self.dish_b.refresh_from_db()
        self.assertEqual(self.dish_b.category_id, self.cat_b.id)

    def test_actions_on_someone_elses_dish(self):
        url = f"/api/dishes/{self.dish_a.id}"
        self.assertEqual(self.b.post(f"{url}/place/", {"answers": []}, format="json").status_code, 404)
        self.assertEqual(self.b.post(f"{url}/move/", {"position": 0}, format="json").status_code, 404)
        r = self.b.post("/api/dishes/order/", {"category": self.cat_a.id, "order": [self.dish_a.id]}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_reordering_cannot_touch_someone_elses_items(self):
        self.b.post("/api/categories/reorder/", {"order": [self.cat_a.id, self.cat_b.id]}, format="json")
        self.cat_a.refresh_from_db()
        self.assertEqual(self.cat_a.position, 5)
        r = self.b.post("/api/to-eat/order/", {"order": [self.todo_a.id]}, format="json")
        self.assertEqual(r.status_code, 400)
        self.todo_a.refresh_from_db()
        self.assertEqual(self.todo_a.position, 3)

    def test_new_dish_cannot_delete_someone_elses_todo(self):
        self.b.post(
            "/api/dishes/",
            {"category": self.cat_b.id, "restaurant": "Mine", "to_eat": self.todo_a.id},
            format="json",
        )
        self.assertTrue(ToEatItem.objects.filter(pk=self.todo_a.pk).exists())

    # ---- rights and doors ----
    def test_anonymous_requests_are_refused(self):
        urls = [
            "/api/categories/", "/api/dishes/", "/api/to-eat/", "/api/search/?q=abc",
            "/api/auth/me/", "/api/auth/delete-summary/", "/api/places/autocomplete/?q=abc",
        ]
        for url in urls:
            self.assertIn(self.anon.get(url).status_code, (401, 403), url)
        self.assertEqual(self.anon.get("/api/health/").status_code, 200)

    def test_old_password_endpoints_are_gone(self):
        for path in ["login", "signup", "change-password", "delete-account"]:
            r = self.anon.post(f"/api/auth/{path}/", {}, format="json")
            self.assertEqual(r.status_code, 404, path)

    def test_cannot_gain_extra_rights_through_fields(self):
        body = {"display_name": "Bob2", "is_staff": True, "is_superuser": True, "username": "evil@x.com"}
        self.b.patch("/api/auth/me/", body, format="json")
        self.bob.refresh_from_db()
        self.assertFalse(self.bob.is_staff)
        self.assertFalse(self.bob.is_superuser)
        self.assertEqual(self.bob.username, "bob@test.com")
        self.b.post("/api/categories/", {"name": "Fake", "is_uncategorized": True, "owner": self.alice.id}, format="json")
        fake = Category.objects.filter(name="Fake").first()
        if fake:
            self.assertEqual(fake.owner_id, self.bob.id)
            self.assertFalse(fake.is_uncategorized, "a user could create a fake Uncategorized category")

    # ---- guests, logout, delete ----
    def test_guest_lifecycle(self):
        r = self.anon.post("/api/auth/guest/", {}, format="json")
        self.assertEqual(r.status_code, 201)
        guest = APIClient()
        guest.credentials(HTTP_AUTHORIZATION="Token " + r.json()["token"])
        user_id = r.json()["user"]["id"]
        self.assertTrue(r.json()["user"]["is_guest"])

        usage_before = list(PlacesUsage.objects.values_list("count", flat=True))
        with mock.patch("rankings.views.requests.post") as fake_post, \
                mock.patch.dict(os.environ, {"GOOGLE_PLACES_API_KEY": "x"}):
            res = guest.get("/api/places/autocomplete/", {"q": "biryani", "source": "google"})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), [])
            fake_post.assert_not_called()
        self.assertEqual(list(PlacesUsage.objects.values_list("count", flat=True)), usage_before)

        guest.post("/api/categories/", {"name": "GuestCat"}, format="json")
        guest.post("/api/auth/logout/")
        self.assertFalse(User.objects.filter(pk=user_id).exists(), "logging out should delete the guest")
        self.assertFalse(Category.objects.filter(name="GuestCat").exists())

    def test_normal_logout_keeps_the_account(self):
        Token.objects.create(user=self.bob)
        self.b.post("/api/auth/logout/")
        self.assertTrue(User.objects.filter(pk=self.bob.pk).exists())
        self.assertFalse(Token.objects.filter(user=self.bob).exists())

    def test_delete_needs_confirmation_and_removes_everything(self):
        self.assertEqual(self.b.post("/api/auth/delete/", {}, format="json").status_code, 400)
        self.assertTrue(User.objects.filter(pk=self.bob.pk).exists())
        self.assertEqual(self.b.post("/api/auth/delete/", {"confirm": True}, format="json").status_code, 200)
        self.assertFalse(User.objects.filter(pk=self.bob.pk).exists())
        self.assertFalse(Dish.objects.filter(pk=self.dish_b.pk).exists())
        self.assertTrue(Dish.objects.filter(pk=self.dish_a.pk).exists(), "Alice's data must survive")

    # ---- junk input ----
    def test_junk_input_never_crashes_the_server(self):
        client = APIClient()
        client.force_authenticate(self.bob)
        client.raise_request_exception = False
        junk = [None, "x", 12345, -1, [], [None], [{"a": 1}], {"a": 1}, "A" * 5000]
        calls = []
        for v in junk:
            calls += [
                ("post", "/api/categories/reorder/", {"order": v}),
                ("post", "/api/to-eat/order/", {"order": v}),
                ("post", "/api/dishes/order/", {"category": v, "order": v}),
                ("post", f"/api/dishes/{self.dish_b.id}/place/", {"answers": v}),
                ("post", f"/api/dishes/{self.dish_b.id}/move/", {"position": v}),
                ("post", "/api/dishes/", {"category": v, "restaurant": v}),
                ("post", "/api/dishes/", {"category": self.cat_b.id, "restaurant": v, "price": v, "name": v, "note": v}),
                ("post", "/api/categories/", {"name": v}),
                ("post", "/api/to-eat/", {"restaurant": v, "name": v}),
                ("patch", "/api/auth/me/", {"display_name": v}),
                ("post", "/api/auth/welcome/", {"display_name": v}),
                ("post", "/api/auth/google/", {"id_token": v}),
            ]
        failures = []
        with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "test-client-id"}):
            for method, url, body in calls:
                r = getattr(client, method)(url, body, format="json")
                if r.status_code >= 500:
                    failures.append(f"{method.upper()} {url} with {str(body)[:60]} gave {r.status_code}")
        self.assertEqual(failures, [], "\n".join(sorted(set(failures))))