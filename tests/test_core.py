"""Тесты ядра без Telegram. Запуск: python -m unittest discover -s tests -v"""
import asyncio
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
try:
    import aiogram  # noqa: F401
except ImportError:
    sys.path.insert(0, str(ROOT / "tests" / "stubs"))

import devserver  # noqa: E402
from bot import repo, service  # noqa: E402
from bot.ctx import ctx  # noqa: E402
from bot.db import Database  # noqa: E402
from bot.service import AwardError  # noqa: E402
from bot.webapp import api  # noqa: E402
from bot.webapp.auth import validate_init_data  # noqa: E402


def sign(token: str, user: dict, age: int = 0) -> str:
    data = {"user": json.dumps(user), "auth_date": str(int(time.time()) - age), "query_id": "x"}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


class Auth(unittest.TestCase):
    def test_valid(self):
        u = validate_init_data(sign("1:T", {"id": 5, "first_name": "A"}), "1:T")
        self.assertEqual(u["id"], 5)

    def test_wrong_token(self):
        self.assertIsNone(validate_init_data(sign("1:T", {"id": 5}), "1:OTHER"))

    def test_tampered(self):
        s = sign("1:T", {"id": 5}).replace("5", "6", 1)
        self.assertIsNone(validate_init_data(s, "1:T"))

    def test_expired(self):
        self.assertIsNone(validate_init_data(sign("1:T", {"id": 5}, age=999999), "1:T"))

    def test_empty(self):
        self.assertIsNone(validate_init_data("", "1:T"))
        self.assertIsNone(validate_init_data("garbage", "1:T"))


class Logic(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = Database(os.path.join(self.dir, "t.db"))

    def mk(self, c, **kw):
        base = dict(title="Лучший", mode="vote")
        base.update(kw)
        aid = service.create_award(c, 10, **base)
        service.add_nominee(c, aid, "Аня")
        service.add_nominee(c, aid, "Боря")
        service.activate(c, aid)
        return aid

    def test_vote_and_finish(self):
        def tx(c):
            aid = self.mk(c)
            n = repo.nominees(c, aid)
            self.assertEqual(service.vote(c, aid, 1, n[0]["id"])[0], "new")
            self.assertEqual(service.vote(c, aid, 1, n[0]["id"])[0], "same")
            self.assertEqual(service.vote(c, aid, 1, n[1]["id"])[0], "changed")
            service.vote(c, aid, 2, n[1]["id"])
            res = service.finish(c, aid)
            self.assertEqual([w["name"] for w in res["winners"]], ["Боря"])
            with self.assertRaises(AwardError):
                service.vote(c, aid, 3, n[0]["id"])
        self.db.run_sync(tx)

    def test_tie_gives_cowinners(self):
        def tx(c):
            aid = self.mk(c)
            n = repo.nominees(c, aid)
            service.vote(c, aid, 1, n[0]["id"])
            service.vote(c, aid, 2, n[1]["id"])
            self.assertEqual(len(service.finish(c, aid)["winners"]), 2)
        self.db.run_sync(tx)

    def test_no_votes_no_winner(self):
        def tx(c):
            aid = self.mk(c)
            self.assertEqual(service.finish(c, aid)["winners"], [])
        self.db.run_sync(tx)

    def test_judge_mode(self):
        def tx(c):
            aid = self.mk(c, mode="judge")
            n = repo.nominees(c, aid)
            with self.assertRaises(AwardError):
                service.vote(c, aid, 1, n[0]["id"])
            with self.assertRaises(AwardError):
                service.finish(c, aid)
            res = service.finish(c, aid, [n[1]["id"]])
            self.assertEqual(res["winners"][0]["name"], "Боря")
        self.db.run_sync(tx)

    def test_hidden_results(self):
        def tx(c):
            aid = self.mk(c, hide_results=True)
            v = service.build_view(c, aid, 1)
            self.assertTrue(v["hidden"])
            self.assertTrue(all(n["votes"] is None for n in v["nominees"]))
        self.db.run_sync(tx)

    def test_join_rules(self):
        def tx(c):
            aid = self.mk(c, join_open=True)
            service.add_nominee(c, aid, "Я", user_id=7, self_join=True)
            with self.assertRaises(AwardError):
                service.add_nominee(c, aid, "Я", user_id=7, self_join=True)
            aid2 = self.mk(c, join_open=False)
            with self.assertRaises(AwardError):
                service.add_nominee(c, aid2, "Я", user_id=8, self_join=True)
        self.db.run_sync(tx)

    def test_payment_idempotent(self):
        def tx(c):
            self.assertTrue(repo.add_payment(c, 1, 5, 1, "chg1"))
            self.assertFalse(repo.add_payment(c, 1, 5, 1, "chg1"))
        self.db.run_sync(tx)

    def test_credits(self):
        def tx(c):
            repo.upsert_user(c, 3, "u", "U")
            self.assertFalse(repo.use_credit(c, 3))
            repo.add_credits(c, 3, 2)
            self.assertTrue(repo.use_credit(c, 3))
            self.assertTrue(repo.use_credit(c, 3))
            self.assertFalse(repo.use_credit(c, 3))
        self.db.run_sync(tx)

    def test_backup_restore_roundtrip(self):
        self.db.run_sync(lambda c: self.mk(c))
        data = self.db.backup_bytes()
        p = os.path.join(self.dir, "b.db")
        Path(p).write_bytes(data)
        ok, info = Database.validate_backup(p)
        self.assertTrue(ok, info)
        other = Database(os.path.join(self.dir, "other.db"))
        self.assertEqual(other.run_sync(lambda c: repo.stats(c)["awards"]), 0)
        other.restore_from(p)
        self.assertEqual(other.run_sync(lambda c: repo.stats(c)["awards"]), 1)
        self.assertEqual(other.run_sync(lambda c: len(repo.nominees(c, 1))), 2)

    def test_restore_rejects_garbage(self):
        p = os.path.join(self.dir, "x.db")
        Path(p).write_bytes(b"not a database at all" * 100)
        ok, _ = Database.validate_backup(p)
        self.assertFalse(ok)
        with self.assertRaises(ValueError):
            self.db.restore_from(p)
        # текущая база осталась рабочей
        self.db.run_sync(lambda c: self.mk(c))


class Api(unittest.TestCase):
    """API целиком (с поддельным ботом)."""

    @classmethod
    def setUpClass(cls):
        devserver.setup()

    def call(self, fn, uid, p=None, q=None, body=None):
        return devserver.run(fn(uid, p or {}, q or {}, body or {}))

    def test_full_flow(self):
        me = self.call(api.get_me, 1)
        self.assertTrue(me["is_admin"] and me["free"])
        r = self.call(api.create_award, 1, body={"title": "Тест", "mode": "vote", "nominees": "А | один\nБ", "hours": 24})
        self.assertEqual(r["how"], "free")
        aid = r["id"]
        a = self.call(api.get_award, 2, {"id": aid})
        self.assertTrue(a["can_vote"] and not a["is_owner"])
        nid = a["nominees"][0]["id"]
        self.assertEqual(self.call(api.vote, 2, {"id": aid}, body={"nominee_id": nid})["outcome"], "new")
        with self.assertRaises(api.ApiError):
            self.call(api.finish, 2, {"id": aid})  # не владелец
        res = self.call(api.finish, 1, {"id": aid})
        self.assertEqual(res["winners"], ["А"])
        a = self.call(api.get_award, 2, {"id": aid})
        self.assertEqual(a["status"], "finished")
        self.assertEqual(self.call(api.list_awards, 2, q={"tab": "joined"})["items"][0]["winners"], ["А"])

    def test_paid_flow(self):
        r = self.call(api.create_award, 5, body={"title": "Платная", "nominees": "А\nБ"})
        self.assertEqual(r["how"], "pay")
        self.assertEqual(r["status"], "draft")
        inv = self.call(api.make_invoice, 5, {"id": r["id"]})
        self.assertTrue(inv["link"].startswith("https://"))
        with self.assertRaises(api.ApiError):
            self.call(api.get_award, 6, {"id": r["id"]})  # чужой черновик скрыт
        devserver.run(ctx.db.run(lambda c: service.activate(c, r["id"], 1)))
        self.assertEqual(self.call(api.get_award, 5, {"id": r["id"]})["status"], "active")

    def test_credit_makes_free(self):
        devserver.run(ctx.db.run(lambda c: repo.add_credits(c, 8, 1)))
        r = self.call(api.create_award, 8, body={"title": "По кредиту", "nominees": "А\nБ"})
        self.assertEqual(r["how"], "credit")
        self.assertEqual(r["status"], "active")

    def test_official_flag_is_ignored(self):
        r = self.call(api.create_award, 1, body={"title": "Офиц", "nominees": "А\nБ", "official": True})
        self.assertFalse(self.call(api.get_award, 1, {"id": r["id"]})["official"])

    def test_validation(self):
        with self.assertRaises(api.ApiError):
            self.call(api.create_award, 5, body={"title": "", "nominees": "А"})
        with self.assertRaises(api.ApiError):
            self.call(api.create_award, 5, body={"title": "T", "nominees": ""})

    def test_join_and_photo(self):
        r = self.call(api.create_award, 1, body={"title": "Заявки", "nominees": "А", "join_open": True})
        up = devserver.run(api.upload(3, devserver.tiny_jpeg()))
        self.call(api.join, 3, {"id": r["id"]}, body={"name": "Я", "photo": up["file_id"]})
        a = self.call(api.get_award, 3, {"id": r["id"]})
        self.assertTrue(a["already_in"])
        mine = [n for n in a["nominees"] if n["mine"]][0]
        self.assertTrue(mine["photo"])
        self.assertTrue(devserver.run(api.nominee_photo(3, mine["id"])).startswith(b"\xff\xd8"))

    def test_share(self):
        r = self.call(api.create_award, 1, body={"title": "Шеринг", "nominees": "А\nБ"})
        self.assertEqual(self.call(api.share, 1, {"id": r["id"]})["message_id"], "prepared-1")

    def test_edit_and_cancel(self):
        r = self.call(api.create_award, 1, body={"title": "Правка", "nominees": "А\nБ"})
        self.call(api.edit, 1, {"id": r["id"]}, body={"title": "Новое", "extend_hours": 24})
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertEqual(a["title"], "Новое")
        self.assertTrue(a["ends_at"])
        self.call(api.cancel, 1, {"id": r["id"]})
        with self.assertRaises(api.ApiError):
            self.call(api.get_award, 2, {"id": r["id"]})


class Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        devserver.setup()

    def call(self, fn, uid, p=None, q=None, body=None):
        return devserver.run(fn(uid, p or {}, q or {}, body or {}))

    def test_code_unique_6(self):
        r = self.call(api.create_award, 1, body={"title": "К", "nominees": "А\nБ"})
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertRegex(a["code"], r"^[a-z0-9]{6}$")
        found = devserver.run(ctx.db.run(lambda c: repo.get_award_by_code(c, a["code"].upper())))
        self.assertEqual(found["id"], r["id"])

    def _bots_vote(self, aid, nid, start, n):
        for uid in range(start, start + n):  # пустые аккаунты (id >= 9000 без фото, без username)
            self.call(api.vote, uid, {"id": aid}, body={"nominee_id": nid})

    def test_owner_hidden_by_default_and_tz_saved(self):
        r = self.call(api.create_award, 1, body={"title": "Т", "nominees": "А\nБ", "tz": 4})
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertEqual((a["show_owner"], a["tz"], a["tz_label"]), (False, 4, "МСК+4"))
        r = self.call(api.create_award, 1, body={"title": "Т2", "nominees": "А\nБ", "tz": 99, "show_owner": True})
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertEqual((a["show_owner"], a["tz"]), (True, 0))

    def test_antibot_small_series_not_suspicious(self):
        r = self.call(api.create_award, 1, body={"title": "Мало", "nominees": "А\nБ"})
        nid = self.call(api.get_award, 1, {"id": r["id"]})["nominees"][0]["id"]
        self._bots_vote(r["id"], nid, 9200, 7)  # серия меньше всех порогов (8 и 12)
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertEqual((a["nominees"][0]["votes"], a["suspects"]), (7, 0))

    def test_antibot_default_marks_but_keeps_until_owner_removes(self):
        r = self.call(api.create_award, 1, body={"title": "Боты", "nominees": "А\nБ"})
        aid = r["id"]
        nid = self.call(api.get_award, 1, {"id": aid})["nominees"][0]["id"]
        self._bots_vote(aid, nid, 9300, 14)
        from bot.ctx import ctx
        for uid in range(100, 103):  # 3 обычных (с username и фото)
            devserver.run(ctx.db.run(lambda c, u=uid: repo.upsert_user(c, u, "real%d" % u, "Иван")))
            self.call(api.vote, uid, {"id": aid}, body={"nominee_id": nid})
        a = self.call(api.get_award, 1, {"id": aid})
        self.assertFalse(a["anti_bot_auto"])
        self.assertEqual(a["suspects"], 14)          # найдены
        self.assertEqual(a["nominees"][0]["votes"], 17)  # но пока засчитаны
        self.assertEqual(self.call(api.suspects, 1, {"id": aid}, body={"action": "remove"})["changed"], 14)
        a = self.call(api.get_award, 1, {"id": aid})
        self.assertEqual((a["nominees"][0]["votes"], a["flagged"], a["suspects"]), (3, 14, 0))
        self.assertEqual(self.call(api.suspects, 1, {"id": aid}, body={"action": "restore"})["changed"], 14)
        a = self.call(api.get_award, 1, {"id": aid})
        self.assertEqual(a["nominees"][0]["votes"], 17)
        self._bots_vote(aid, nid, 9400, 2)  # серия продолжается: помечаются только новые, возвращённые не трогаем
        self.assertEqual(self.call(api.get_award, 1, {"id": aid})["suspects"], 2)

    def test_antibot_auto_removes(self):
        r = self.call(api.create_award, 1, body={"title": "Авто", "nominees": "А\nБ", "anti_bot_auto": True})
        aid = r["id"]
        nid = self.call(api.get_award, 1, {"id": aid})["nominees"][0]["id"]
        self._bots_vote(aid, nid, 9500, 13)
        a = self.call(api.get_award, 1, {"id": aid})
        self.assertEqual((a["nominees"][0]["votes"], a["flagged"]), (0, 13))
        self.call(api.edit, 1, {"id": aid}, body={"anti_bot_auto": False})
        self.assertFalse(self.call(api.get_award, 1, {"id": aid})["anti_bot_auto"])

    def test_risk_score(self):
        self.assertEqual(service.risk_score({"username": "x", "first_name": "Аня"}, 1), 0)
        self.assertEqual(service.risk_score({"first_name": "Аня"}, 0), 3)
        self.assertEqual(service.risk_score({"first_name": "123"}, 0), 4)
        self.assertEqual(service.risk_score({"first_name": "Аня", "premium": 1}, 0), 1)

    def test_antibot_off_counts_all(self):
        r = self.call(api.create_award, 1, body={"title": "Без защиты", "nominees": "А\nБ", "anti_bot": False})
        nid = self.call(api.get_award, 1, {"id": r["id"]})["nominees"][0]["id"]
        self._bots_vote(r["id"], nid, 9100, 20)
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertEqual((a["nominees"][0]["votes"], a["suspects"]), (20, 0))

    def test_paid_votes(self):
        r = self.call(api.create_award, 1, body={"title": "Платные", "nominees": "А\nБ", "vote_price": 5})
        a = self.call(api.get_award, 2, {"id": r["id"]})
        nid = a["nominees"][0]["id"]
        with self.assertRaises(AwardError):
            self.call(api.vote, 2, {"id": r["id"]}, body={"nominee_id": nid})  # бесплатно нельзя
        inv = self.call(api.vote_invoice, 2, {"id": r["id"]}, body={"nominee_id": nid, "qty": 5})
        self.assertTrue(inv["link"])
        with self.assertRaises(AwardError):
            self.call(api.vote_invoice, 2, {"id": r["id"]}, body={"nominee_id": nid, "qty": 3})
        ok = devserver.run(ctx.db.run(lambda c: service.paid_vote(c, r["id"], 2, nid, 5, 25, "chg-pv1")))
        self.assertTrue(ok)
        again = devserver.run(ctx.db.run(lambda c: service.paid_vote(c, r["id"], 2, nid, 5, 25, "chg-pv1")))
        self.assertFalse(again)
        self.assertEqual(self.call(api.get_award, 2, {"id": r["id"]})["nominees"][0]["votes"], 5)
        devserver.run(ctx.db.run(lambda c: repo.delete_paid_vote(c, "chg-pv1")))
        self.assertEqual(self.call(api.get_award, 2, {"id": r["id"]})["nominees"][0]["votes"], 0)

    def test_live_and_auto_finish(self):
        r = self.call(api.create_award, 1, body={"title": "Эфир", "nominees": "А\nБ", "hours": 1})
        aid = r["id"]
        nid = self.call(api.get_award, 1, {"id": aid})["nominees"][1]["id"]
        self.call(api.vote, 2, {"id": aid}, body={"nominee_id": nid})
        d = self.call(api.live, 3, {"id": aid})
        self.assertEqual(d["status"], "active")
        self.assertGreaterEqual(d["viewers"], 1)
        self.assertTrue(d["recent"])
        devserver.run(ctx.db.run(lambda c: repo.update_award(c, aid, ends_at=repo.now() - 1)))
        d = self.call(api.live, 3, {"id": aid})  # время вышло: эфир сам завершает премию
        self.assertEqual(d["status"], "finished")
        self.assertEqual([n["name"] for n in d["nominees"] if n["winner"]], ["Б"])

    def test_custom_deadline(self):
        t = int(time.time()) + 7200
        r = self.call(api.create_award, 1, body={"title": "Дата", "nominees": "А\nБ", "ends_at": t})
        self.assertEqual(self.call(api.get_award, 1, {"id": r["id"]})["ends_at"], t)
        with self.assertRaises(api.ApiError):
            self.call(api.create_award, 1, body={"title": "Д2", "nominees": "А", "ends_at": 5})

    def test_chats_publish_many(self):
        devserver.run(ctx.db.run(lambda c: repo.upsert_chat(c, -1001, "Группа", "supergroup", None, 1)))
        devserver.run(ctx.db.run(lambda c: repo.upsert_chat(c, -1002, "Канал", "channel", None, 1)))
        self.assertEqual(len(self.call(api.my_chats, 1)["items"]), 2)
        r = self.call(api.create_award, 1, body={"title": "Мульти", "nominees": "А\nБ"})
        res = self.call(api.publish_many, 1, {"id": r["id"]}, body={"chat_ids": [-1001, -1002, -999]})
        self.assertEqual([x["ok"] for x in res["results"]], [True, True])


class Widgets(unittest.TestCase):
    def view(self, n=10, long=True):
        noms = [{"id": i, "name": ("Очень длинное имя участника номер %d" % i) if long else "Имя%d" % i,
                 "votes": 100 - i, "is_winner": i == 0} for i in range(n)]
        return {"award": {"title": "Лучший стример года среди всех участников сообщества", "mode": "vote", "status": "active"},
                "nominees": noms, "total": 5000, "hidden": False}

    def test_html_within_telegram_limits(self):
        from bot import widgets
        raw, packed = widgets.html_size()
        self.assertLess(raw, 32768)
        self.assertLess(packed, 4096)
        self.assertNotIn("\x00", widgets.HTML)

    def test_data_fits_1024_bytes_and_sorted(self):
        import json
        from bot import widgets
        for n in (3, 10, 15):
            raw = widgets.build_data(self.view(n), 10)
            self.assertLessEqual(len(raw.encode("utf-8")), 1000)
            d = json.loads(raw)
            self.assertLessEqual(len(d["n"]), 10)
            self.assertEqual([x[1] for x in d["n"]], sorted([x[1] for x in d["n"]], reverse=True))

    def test_hidden_results_have_no_numbers(self):
        import json
        from bot import widgets
        v = self.view(5, long=False)
        v["hidden"] = True
        self.assertTrue(all(x[1] is None for x in json.loads(widgets.build_data(v, 10))["n"]))
        self.assertNotIn("100", widgets.caption(v, 10))

    def test_caption_for_old_clients(self):
        from bot import widgets
        self.assertLessEqual(len(widgets.caption(self.view(12), 10)), 1024)


class PostLook(unittest.TestCase):
    def v(self, **a):
        base = {"id": 1, "title": "Т", "description": "", "mode": "vote", "status": "active", "official": 0, "vote_price": 0,
                "anti_bot": 1, "ends_at": None, "require_chat": None, "show_owner": 1, "code": "ipk2m5"}
        base.update(a)
        noms = [{"id": 1, "name": "А", "votes": 3, "is_winner": False}, {"id": 2, "name": "Б", "votes": 1, "is_winner": False}]
        return {"award": base, "nominees": noms, "total": 4, "hidden": False, "owner_name": "Олег", "can_vote": True, "can_join": False}

    def cfg(self, **kw):
        from bot.config import Config
        return Config(bot_token="1:T", bot_username="triumph_bot", webapp_url="https://x.example", **kw)

    def test_emoji_bars_and_exact_percent(self):
        from bot import render
        text, _ = render.render_post(self.v(), self.cfg())
        self.assertIn("🟨🟨🟨🟨🟨🟨🟨🟨⬜⬜ <b>75%</b>", text)
        self.assertEqual(render.pct_text(1 / 3), "33,3%")
        self.assertNotIn("накрутк", text)

    def test_time_zone_label(self):
        from bot import render, tz
        self.assertEqual([tz.label(o) for o in (-1, 0, 1, 9)], ["МСК-1", "МСК", "МСК+1", "МСК+9"])
        a = {"tz": 0}
        self.assertTrue(render.fmt_dt(1800000000, a).endswith("(МСК)"))
        self.assertEqual(render.fmt_dt(1800000000, {"tz": 2})[-7:], "(МСК+2)")
        self.assertEqual(tz.clean(5), 5)
        self.assertEqual(tz.clean(42), 0)
        self.assertEqual(tz.clean("x"), 0)
        # 1800000000 = 2027-01-15 08:00:00 UTC; МСК = 11:00, МСК+2 (UTC+5) = 13:00
        self.assertIn("11:00", render.fmt_dt(1800000000, {"tz": 0}))
        self.assertIn("13:00", render.fmt_dt(1800000000, {"tz": 2}))

    def test_owner_line_toggle(self):
        from bot import render
        self.assertIn("Организатор: Олег", render.render_post(self.v(), self.cfg())[0])
        self.assertNotIn("Организатор", render.render_post(self.v(show_owner=0), self.cfg())[0])

    def test_post_buttons_open_and_live_links(self):
        from bot import render
        _, kb = render.render_post(self.v(), self.cfg(webapp_shortname="app"))
        urls = {b.text: b.url for row in kb.inline_keyboard for b in row if getattr(b, "url", None)}
        self.assertEqual(urls["🏆 Открыть"], "https://t.me/triumph_bot?start=p_ipk2m5")
        self.assertEqual(urls["📺 Эфир"], "https://t.me/triumph_bot/app?startapp=e_ipk2m5")

    def test_links_without_direct_app_use_start_codes(self):
        from bot import render
        _, kb = render.render_post(self.v(), self.cfg())
        urls = {b.text: b.url for row in kb.inline_keyboard for b in row if getattr(b, "url", None)}
        self.assertEqual(urls["🏆 Открыть"], "https://t.me/triumph_bot?start=p_ipk2m5")
        self.assertEqual(urls["📺 Эфир"], "https://t.me/triumph_bot?start=e_ipk2m5")

    def test_nominee_separator(self):
        self.assertEqual(service.parse_nominee_line("Иван Петров - лучший игрок"), ("Иван Петров", "лучший игрок"))
        self.assertEqual(service.parse_nominee_line("Анна-Мария"), ("Анна-Мария", ""))
        self.assertEqual(service.parse_nominee_line("Иван | старый формат"), ("Иван", "старый формат"))


class Persist(unittest.TestCase):
    """Автовосстановление базы из закреплённого бэкапа после деплоя без Volume."""

    def test_restore_from_pinned_when_empty_and_never_overwrite_with_empty(self):
        from types import SimpleNamespace as O
        from bot import persist
        d = tempfile.mkdtemp()
        old = Database(os.path.join(d, "old.db"))

        def seed(c):
            repo.upsert_user(c, 7, "anya", "Аня")
            service.create_award(c, 7, title="Была", is_admin=True, open_limit=5)
        old.run_sync(seed)
        blob = old.backup_bytes()

        class Bot:
            sent = []

            async def get_chat(self, chat):
                return O(pinned_message=O(message_id=5, document=O(file_id="F", file_name="premia-1.db")))

            async def download(self, file_id, destination):
                open(destination, "wb").write(blob)

            async def send_message(self, chat_id, text, **kw):
                Bot.sent.append(text)

            async def send_document(self, *a, **kw):
                raise AssertionError("пустую базу сохранять нельзя")

        new = Database(os.path.join(d, "new.db"))
        saved = (ctx.db, ctx.bot, ctx.cfg)
        ctx.db, ctx.bot = new, Bot()
        ctx.cfg = O(backup_chat_id=None, admin_ids=[7])
        try:
            self.assertFalse(run(persist.push()))  # пустая база не сохраняется
            self.assertTrue(run(persist.restore_if_empty()))
            s = run(ctx.db.run(repo.stats))
            self.assertEqual(s["users"], 1)
            self.assertEqual(len(run(ctx.db.run(lambda c: repo.q(c, "SELECT id FROM awards")))), 1)
            self.assertFalse(run(persist.restore_if_empty()))  # непустую не трогаем
        finally:
            ctx.db, ctx.bot, ctx.cfg = saved


class WidgetAvailability(unittest.TestCase):
    def test_not_allowed_hides_widget_button(self):
        from bot import render, wstate
        self.assertTrue(wstate.is_not_allowed("Telegram server says - Bad Request: INPUT_MEDIA_WIDGET_NOT_ALLOWED"))
        v = PostLook().v()
        cfg = PostLook().cfg()
        txt = lambda: [b.text for row in render.render_post(v, cfg, private=True)[1].inline_keyboard for b in row]
        wstate.mark_ok()
        self.assertTrue(any("Живой топ" in t for t in txt()))
        wstate.mark_unavailable()
        try:
            self.assertFalse(any("Живой топ" in t for t in txt()))
        finally:
            wstate.mark_ok()


class Links(unittest.TestCase):
    def cfg(self, **kw):
        from bot.config import Config
        return Config(bot_token="1:T", bot_username="triumph_bot", **kw)

    def test_app_link_priority(self):
        from bot import render
        self.assertEqual(render.app_link(self.cfg(webapp_shortname="app"), "a_5"), "https://t.me/triumph_bot/app?startapp=a_5")
        self.assertEqual(render.app_link(self.cfg(has_main_app=True), "a_5"), "https://t.me/triumph_bot?startapp=a_5")
        self.assertEqual(render.app_link(self.cfg(), "a_5"), "https://t.me/triumph_bot?start=a_5")

    def test_db_path_defaults_to_railway_volume(self):
        from bot.config import load_config
        os.environ["BOT_TOKEN"] = "1:T"
        os.environ.pop("DB_PATH", None)
        os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = "/data"
        try:
            self.assertEqual(load_config().db_path, "/data/premia.db")
        finally:
            os.environ.pop("RAILWAY_VOLUME_MOUNT_PATH", None)

    def test_shortname_validation(self):
        from bot.config import _shortname
        self.assertEqual(_shortname("app"), "app")
        self.assertEqual(_shortname("https://t.me/custom_premia_bot/triumf_app"), "triumf_app")
        self.assertEqual(_shortname("🏆"), "")
        self.assertEqual(_shortname("🏆 Приложение"), "")

    def test_creation_always_free_by_default(self):
        from bot.config import load_config
        os.environ["BOT_TOKEN"] = "1:T"
        os.environ["PRICE_STARS"] = "1"  # забытая переменная на Railway больше не включает платное создание
        os.environ.pop("ENABLE_PAID_CREATION", None)
        self.assertEqual(load_config().price_stars, 0)


class Wallet(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = Database(os.path.join(self.dir, "w.db"))

    def paid_award(self, c, **kw):
        aid = service.create_award(c, 10, title="Платная", mode="vote", vote_price=5, **kw)
        service.add_nominee(c, aid, "Аня")
        service.add_nominee(c, aid, "Боря")
        service.activate(c, aid)
        return aid, repo.nominees(c, aid)[0]["id"]

    def test_credit_on_finish_once_and_only_owner(self):
        from bot import wallet

        def tx(c):
            aid, nid = self.paid_award(c)
            service.paid_vote(c, aid, 2, nid, 3, 15, "c1")
            service.paid_vote(c, aid, 3, nid, 2, 10, "c2")
            self.assertEqual(wallet.balance(c, 10), 0)  # до завершения ничего не начислено
            r = service.finish(c, aid)
            self.assertEqual(r["payout"]["stars"], 25)
            self.assertEqual(wallet.balance(c, 10), 25)
            self.assertEqual(wallet.balance(c, 2), 0)
            self.assertIsNone(wallet.credit_award(c, aid))  # повтор не начисляет
            self.assertEqual(wallet.balance(c, 10), 25)

        self.db.run_sync(tx)

    def test_refund_after_payout_reverses_ledger(self):
        from bot import wallet

        c = self.db.conn
        aid, nid = self.paid_award(c)
        service.paid_vote(c, aid, 2, nid, 4, 20, "c1")
        service.finish(c, aid)
        wallet.reverse_paid_vote(c, aid, 20, "c1")
        self.assertEqual(wallet.balance(c, 10), 0)

    def test_multi_vote_off_limits_to_one_paid_purchase(self):
        c = self.db.conn
        aid, nid = self.paid_award(c, multi_vote=False)
        self.assertTrue(service.paid_vote(c, aid, 2, nid, 1, 5, "m1"))
        with self.assertRaises(AwardError):
            service.paid_vote(c, aid, 2, nid, 1, 5, "m2")
        self.assertTrue(service.paid_vote(c, aid, 3, nid, 1, 5, "m3"))  # другой человек может

    def test_multi_vote_on_by_default(self):
        c = self.db.conn
        aid, nid = self.paid_award(c)
        self.assertTrue(service.paid_vote(c, aid, 2, nid, 1, 5, "d1"))
        self.assertTrue(service.paid_vote(c, aid, 2, nid, 1, 5, "d2"))

    def test_topup_idempotent_and_spend_needs_balance(self):
        from bot import wallet

        c = self.db.conn
        self.assertTrue(wallet.topup(c, 7, 100, "t1"))
        self.assertFalse(wallet.topup(c, 7, 100, "t1"))
        self.assertEqual(wallet.balance(c, 7), 100)
        self.assertFalse(wallet.spend_gift(c, 7, 150, "r1", "x"))
        self.assertTrue(wallet.spend_gift(c, 7, 60, "r2", "x"))
        self.assertEqual(wallet.balance(c, 7), 40)
        wallet.refund_gift(c, 7, 60, "r2", "x")
        self.assertEqual(wallet.balance(c, 7), 100)

    def test_profile_numbers_and_level(self):
        from bot import wallet

        c = self.db.conn
        aid, nid = self.paid_award(c)
        service.paid_vote(c, aid, 2, nid, 2, 10, "p1")
        service.finish(c, aid)
        wallet.log_gift(c, 10, "g", "🧸", 4, "sent")
        p = wallet.profile(c, 10)
        self.assertEqual((p["created"], p["finished"], p["earned"], p["paid_votes_received"], p["gifts_count"]), (1, 1, 10, 2, 1))
        self.assertEqual(p["level"], "Организатор")
        self.assertTrue(any("Первая" in t for _, t in p["badges"]))

    def test_shop_norm_and_filter(self):
        from bot import shop

        bear = shop._norm({"id": 1, "star_count": 50, "sticker": {"emoji": "🧸"}, "total_count": 100, "remaining_count": 7})
        plain = shop._norm({"id": 2, "star_count": 15, "sticker": {"emoji": "🎁"}})
        gone = shop._norm({"id": 3, "star_count": 20, "sticker": {"emoji": "🧸"}, "total_count": 10, "remaining_count": 0})
        self.assertTrue(bear["bear"] and bear["limited"] and not bear["sold_out"])
        self.assertFalse(plain["limited"])
        self.assertTrue(gone["sold_out"])
        self.assertIn("осталось 7", shop.label(bear))

    def test_topup_payload_parse(self):
        from bot.wallet import TOPUP_MAX, topup_invoice_args

        args = topup_invoice_args(5, 100)
        self.assertIn("topup:5:100", str(args))
        self.assertGreater(TOPUP_MAX, 100)


class WalletApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        devserver.setup()

    def call(self, fn, uid, p=None, q=None, body=None):
        return devserver.run(fn(uid, p or {}, q or {}, body or {}))

    def test_profile_endpoint(self):
        d = self.call(api.profile, 41)
        self.assertEqual(d["profile"]["balance"], 0)
        self.assertEqual(d["profile"]["level"], "Новичок")
        self.assertIn(100, d["topup"])

    def test_topup_amount_validated(self):
        with self.assertRaises(api.ApiError):
            self.call(api.topup_invoice, 41, body={"stars": 0})
        with self.assertRaises(api.ApiError):
            self.call(api.topup_invoice, 41, body={"stars": 10 ** 6})

    def test_shop_is_empty_stub_by_default(self):
        d = self.call(api.shop_list, 41)
        self.assertFalse(d["enabled"])
        self.assertEqual(d["items"], [])
        with self.assertRaises(api.ApiError):
            self.call(api.shop_buy, 41, body={"gift_id": "1"})

    def test_settings_are_remembered_for_next_award(self):
        self.assertEqual(self.call(api.get_me, 77)["prefs"], {})
        self.call(api.create_award, 1, body={"title": "П1", "nominees": "А\nБ", "public": True, "show_owner": True,
                                              "anti_bot": False, "multi_vote": False, "tz": 2})
        prefs = self.call(api.get_me, 1)["prefs"]
        self.assertTrue(prefs["public"] and prefs["show_owner"])
        self.assertFalse(prefs["anti_bot"] or prefs["multi_vote"])
        self.assertEqual(prefs["tz"], 2)
        self.assertEqual(self.call(api.get_me, 77)["prefs"], {})  # у других своё

    def test_pin_choice_is_remembered(self):
        self.call(api.create_award, 1, body={"title": "Пин", "nominees": "А\nБ", "pin_posts": True})
        self.assertTrue(self.call(api.get_me, 1)["prefs"]["pin_posts"])
        self.call(api.create_award, 1, body={"title": "Без пина", "nominees": "А\nБ"})
        self.assertFalse(self.call(api.get_me, 1)["prefs"]["pin_posts"])

    def test_pin_is_off_by_default_and_unpins_at_end(self):
        from bot import flows

        r = self.call(api.create_award, 1, body={"title": "Пин", "nominees": "А\nБ"})
        self.assertFalse(self.call(api.get_award, 1, {"id": r["id"]})["pin_posts"])
        r2 = self.call(api.create_award, 1, body={"title": "Пин2", "nominees": "А\nБ", "pin_posts": True})
        self.assertTrue(self.call(api.get_award, 1, {"id": r2["id"]})["pin_posts"])
        aid = r2["id"]
        devserver.run(ctx.db.run(lambda c: (repo.add_post(c, aid, -100500, 77), repo.set_pinned(c, aid, -100500, 77, True))))
        calls = []

        class Fake:
            async def unpin_chat_message(self, chat_id, message_id):
                calls.append((chat_id, message_id))

        old, ctx.bot = ctx.bot, Fake()
        try:
            posts = devserver.run(ctx.db.run(lambda c: repo.posts(c, aid)))
            devserver.run(flows.unpin_posts(aid, posts))
            devserver.run(flows.unpin_posts(aid, devserver.run(ctx.db.run(lambda c: repo.posts(c, aid)))))  # повтор не откреплять второй раз
        finally:
            ctx.bot = old
        self.assertEqual(calls, [(-100500, 77)])

    def test_result_image_default_on_and_remembered(self):
        r = self.call(api.create_award, 61, body={"title": "Ио1", "nominees": "А\nБ"})
        self.assertTrue(self.call(api.get_award, 61, {"id": r["id"]})["result_image"])
        r2 = self.call(api.create_award, 61, body={"title": "Ио2", "nominees": "А\nБ", "result_image": False})
        self.assertFalse(self.call(api.get_award, 61, {"id": r2["id"]})["result_image"])
        self.assertFalse(self.call(api.get_me, 61)["prefs"]["result_image"])
        self.call(api.edit, 61, {"id": r2["id"]}, body={"result_image": True})
        self.assertTrue(self.call(api.get_award, 61, {"id": r2["id"]})["result_image"])

    def test_parse_chat_ref(self):
        from bot import flows

        for s in ("https://t.me/my_channel", "t.me/my_channel/15", "@my_channel", "my_channel", "http://telegram.me/my_channel?x=1"):
            self.assertEqual(flows.parse_chat_ref(s), "my_channel", s)
        for s in ("https://t.me/+AbCdEf123", "t.me/joinchat/xyz", "", "ab", "https://example.com/foo bar"):
            self.assertIsNone(flows.parse_chat_ref(s), s)

    def test_subscription_conditions_saved_checked_and_removable(self):
        from bot import flows

        reqs = [{"chat_id": -1001, "title": "Канал А", "username": "chan_a"}, {"chat_id": -1002, "title": "Чат Б", "username": None},
                {"chat_id": -1001, "title": "дубль", "username": "chan_a"}, {"chat_id": "bad"}]
        r = self.call(api.create_award, 5, body={"title": "С подпиской", "nominees": "А\nБ", "reqs": reqs})
        devserver.run(ctx.db.run(lambda c: service.activate(c, r["id"], 0)))
        a = self.call(api.get_award, 5, {"id": r["id"]})
        self.assertEqual([x["title"] for x in a["reqs"]], ["Канал А", "Чат Б"])
        self.assertEqual([x["chat_id"] for x in self.call(api.get_me, 5)["saved_reqs"]], [-1001, -1002])

        class Fake:
            async def get_chat_member(self, chat_id, uid):
                class M:
                    status = "member" if chat_id == -1002 else "left"
                return M()

        old, ctx.bot = ctx.bot, Fake()
        try:
            miss = devserver.run(flows.missing_reqs(r["id"], 9))
            self.assertEqual([m["title"] for m in miss], ["Канал А"])
            with self.assertRaises(AwardError):
                devserver.run(flows._require_sub(devserver.run(ctx.db.run(lambda c: repo.get_award(c, r["id"]))), 9))
            self.assertFalse(self.call(api.get_award, 9, {"id": r["id"]})["subscribed"])
        finally:
            ctx.bot = old
        # убрали одно условие крестиком: следующая премия получает уже сокращённый список
        self.call(api.create_award, 5, body={"title": "Вторая", "nominees": "А\nБ", "reqs": reqs[1:2]})
        self.assertEqual([x["chat_id"] for x in self.call(api.get_me, 5)["saved_reqs"]], [-1002])
        self.call(api.create_award, 5, body={"title": "Третья", "nominees": "А\nБ", "reqs": []})
        self.assertEqual(self.call(api.get_me, 5)["saved_reqs"], [])

    def test_multi_vote_flag_roundtrip(self):
        r = self.call(api.create_award, 1, body={"title": "МВ", "mode": "vote", "nominees": "А\nБ", "vote_price": 5, "multi_vote": False})
        a = self.call(api.get_award, 1, {"id": r["id"]})
        self.assertFalse(a["multi_vote"])


class FinishedFolder(unittest.TestCase):
    def test_owner_lists_split_by_status(self):
        db = Database(os.path.join(tempfile.mkdtemp(), "f.db"))
        c = db.conn
        a1 = service.create_award(c, 10, title="Идёт", mode="vote")
        a2 = service.create_award(c, 10, title="Закончена", mode="vote")
        for a in (a1, a2):
            service.add_nominee(c, a, "А")
            service.add_nominee(c, a, "Б")
            service.activate(c, a)
        service.finish(c, a2)
        self.assertEqual([a["title"] for a in repo.awards_by_owner(c, 10, 50, 0, False)], ["Идёт"])
        self.assertEqual([a["title"] for a in repo.awards_by_owner(c, 10, 50, 0, True)], ["Закончена"])
        self.assertEqual(len(repo.awards_by_owner(c, 10, 50, 0)), 2)
        self.assertEqual((repo.count_awards_by_owner(c, 10, False), repo.count_awards_by_owner(c, 10, True), repo.count_awards_by_owner(c, 10)), (1, 1, 2))


class ExportTests(unittest.TestCase):
    @staticmethod
    def view(status="finished", hidden=False, mode="vote"):
        nm = lambda i, n, v, w=0: {"id": i, "name": n, "description": "", "votes": v, "is_winner": w}  # noqa: E731
        return {"award": {"title": "Тест; с \"кавычками\"", "status": status, "mode": mode, "tz": 0, "finished_at": 1760000000, "ends_at": None},
                "nominees": [nm(1, "Аня", 5), nm(2, "Боря", 9, 1), nm(3, "Вера", 5)], "total": 19, "hidden": hidden}

    def test_ranked_ties_share_place(self):
        from bot import export

        r = export.ranked(self.view())
        self.assertEqual([(n["name"], n["place"]) for n in r], [("Боря", 1), ("Аня", 2), ("Вера", 2)])

    def test_csv_content(self):
        from bot import export

        raw = export.build_csv(self.view())
        self.assertTrue(raw.startswith("\ufeff".encode("utf-8")))
        rows = raw.decode("utf-8-sig").splitlines()
        self.assertEqual(rows[0], "Место;Участник;Описание;Голоса;Доля, %;Победитель")
        self.assertEqual(rows[1], "1;Боря;;9;47,4;да")
        self.assertEqual(rows[-1], ";Всего голосов;;19")

    def test_png_with_avatars_and_username(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow не установлен")
        import io
        from PIL import Image
        from bot import export

        buf = io.BytesIO()
        Image.new("RGB", (200, 300), (200, 50, 50)).save(buf, "JPEG")
        v = self.view()
        plain = export.build_png(v)
        rich = export.build_png(v, {2: buf.getvalue(), 1: b"not an image"}, "custom_premia_bot")
        self.assertNotEqual(plain, rich)
        self.assertEqual(rich[:4], b"\x89PNG")

    def test_plural(self):
        from bot import export

        self.assertEqual([export._plural(n) for n in (1, 2, 5, 11, 21, 24)],
                         ["участник", "участника", "участников", "участников", "участник", "участника"])

    def test_hidden_active_or_draft_not_exportable(self):
        from bot import export

        with self.assertRaises(AwardError):
            export.build_csv(self.view(status="active", hidden=True))
        with self.assertRaises(AwardError):
            export.build_csv(self.view(status="draft"))
        self.assertTrue(export.build_csv(self.view(status="active")))

    def test_png_is_valid_image(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow не установлен")
        from bot import export

        for v in (self.view(), self.view(mode="judge"), {**self.view(), "nominees": [], "total": 0}):
            png = export.build_png(v)
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")


class Migration(unittest.TestCase):
    def test_old_schema_upgrades(self):
        import sqlite3
        d = tempfile.mkdtemp()
        p = os.path.join(d, "old.db")
        c = sqlite3.connect(p)
        c.executescript("""
        CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, credits INTEGER NOT NULL DEFAULT 0, banned INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);
        CREATE TABLE awards(id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'vote', status TEXT NOT NULL DEFAULT 'draft', join_open INTEGER NOT NULL DEFAULT 0, hide_results INTEGER NOT NULL DEFAULT 0, official INTEGER NOT NULL DEFAULT 0, public INTEGER NOT NULL DEFAULT 0, require_chat TEXT, ends_at INTEGER, created_at INTEGER NOT NULL, activated_at INTEGER, finished_at INTEGER, paid_stars INTEGER NOT NULL DEFAULT 0, end_notified INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE nominees(id INTEGER PRIMARY KEY AUTOINCREMENT, award_id INTEGER NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', photo TEXT, user_id INTEGER, added_by INTEGER, is_winner INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);
        CREATE TABLE votes(award_id INTEGER NOT NULL, user_id INTEGER NOT NULL, nominee_id INTEGER NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(award_id, user_id));
        CREATE TABLE posts(id INTEGER PRIMARY KEY AUTOINCREMENT, award_id INTEGER NOT NULL, chat_id INTEGER, message_id INTEGER, inline_id TEXT);
        CREATE TABLE payments(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, award_id INTEGER NOT NULL, stars INTEGER NOT NULL, charge_id TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL, refunded INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO awards(owner_id,title,status,created_at) VALUES(1,'Старая','active',1);
        INSERT INTO nominees(award_id,name,created_at) VALUES(1,'А',1);
        INSERT INTO votes VALUES(1,5,1,1);
        """)
        c.commit()
        c.close()
        db = Database(p)
        row = db.run_sync(lambda c: repo.get_award(c, 1))
        self.assertRegex(row["code"], r"^[a-z0-9]{6}$")
        self.assertEqual(row["anti_bot"], 1)
        self.assertEqual(db.run_sync(lambda c: repo.nominees(c, 1))[0]["votes"], 1)


if __name__ == "__main__":
    unittest.main()
