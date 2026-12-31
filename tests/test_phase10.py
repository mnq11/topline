"""Container drafts: saved at any stage, never received half-finished."""
import unittest

from test_phase5 import Base, catalog  # noqa: F401
import containers


class Drafts(Base):
    def setUp(self):
        super().setUp()
        self.p = self.conn.execute("SELECT id FROM products WHERE root_id IS NULL LIMIT 1").fetchone()[0]

    def form(self, **k):
        return dict({"goods_currency": "USD", "lines": [{"p": "Shark", "q": "", "u": "5"}], "costs": [{"kind": "freight", "a": "200", "cur": "USD"}]}, **k)

    def test_unfinished_draft_is_kept_and_completed(self):
        c = containers.save(self.conn, self.adm, {"supplier": "Ali", "goods_currency": "USD", "form": self.form()})
        self.assertEqual((c["status"], c["items"], c["form"]["lines"][0]["p"], c["supplier"]), ("draft", [], "Shark", "Ali"))
        self.assertTrue([x for x in containers.list_all(self.conn) if x["id"] == c["id"]][0]["incomplete"])
        self.err("container_incomplete", containers.receive, self.conn, self.adm, c["id"])
        self.err("container_incomplete", containers.apply_prices, self.conn, self.adm, c["id"])
        containers.sheet(self.conn, c["id"])
        self.assertEqual(c["goods_currency"], "USD")                       # no rate typed yet
        part = containers.save(self.conn, self.adm, {"items": [{"product_id": self.p, "qty": 10, "unit_cost_p": 100}], "form": self.form()}, c["id"])
        self.assertEqual((part["goods_p"], bool(part["form"])), (1000, True))
        done = containers.save(self.conn, self.adm, {"items": [{"product_id": self.p, "qty": 10, "unit_cost_p": 100}], "costs": [{"kind": "freight", "amount_p": 500}]}, c["id"])
        self.assertEqual((done["form"], done["landed_p"]), (None, 1500))
        containers.receive(self.conn, self.adm, c["id"])
        self.err("container_received", containers.save, self.conn, self.adm, {"form": self.form()}, c["id"])

    def test_bad_input(self):
        self.err("no_items", containers.save, self.conn, self.adm, {})
        for bad in ([1], "x", {"lines": "x"}, {"lines": [1]}, {"note": "x" * 200001}):
            self.err("invalid_item", containers.save, self.conn, self.adm, {"form": bad})


if __name__ == "__main__":
    unittest.main()
