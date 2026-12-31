import unittest

import mahjong_game
from mahjong.meld import Meld
from mahjong.tile import TilesConverter


class MahjongGameTests(unittest.TestCase):
    def setUp(self):
        with mahjong_game.ROOMS_LOCK:
            mahjong_game.ROOMS.clear()
        self.host = mahjong_game.create_game({
            "aka_dora": False,
            "kuitan": True,
            "kuikae": False,
            "tobi": True,
        })
        self.players = [self.host]

    def start_game(self):
        for _ in range(3):
            self.players.append(mahjong_game.join_game({"room": self.host["room"]}))
        return [mahjong_game.get_state(player) for player in self.players]

    def test_four_players_start_with_hidden_hands_and_room_rules(self):
        waiting = mahjong_game.get_state(self.host)
        self.assertTrue(waiting["waiting"])
        self.assertEqual(waiting["settings"], {
            "aka_dora": False,
            "kuitan": True,
            "kuikae": False,
            "tobi": True,
        })

        states = self.start_game()
        self.assertTrue(all(not state["waiting"] for state in states))
        self.assertEqual([len(state["hand"]) for state in states], [14, 13, 13, 13])
        self.assertEqual([state["players"][0]["handCount"] for state in states], [14] * 4)
        self.assertEqual(sum(len(hand) for hand in mahjong_game.ROOMS[self.host["room"]]["hands"]), 53)

    def test_invalid_settings_are_rejected(self):
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.create_game({"aka_dora": "yes"})

    def test_turn_authentication_and_discard_progression(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        room["hands"][0] = [108] + [4 * tile_type for tile_type in range(13)]
        for seat in range(1, 4):
            room["hands"][seat] = [4 * tile_type + 1 for tile_type in range(13)]
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.discard({**self.players[1], "tile": 0})
        self.assertEqual(error.exception.status, 409)

        state = mahjong_game.get_state(self.players[0])
        state = mahjong_game.discard({**self.players[0], "tile": 108})
        while state["phase"] == "reaction":
            for player in self.players[1:]:
                options = mahjong_game.get_state(player)["reactionOptions"]
                if options:
                    state = mahjong_game.respond({
                        **player,
                        "action": "pass",
                        "tiles": [],
                    })
        next_state = mahjong_game.get_state(self.players[1])
        self.assertEqual(next_state["phase"], "turn")
        self.assertEqual(next_state["turnSeat"], 1)
        self.assertEqual(len(next_state["hand"]), 14)

    def test_library_scores_a_legal_self_draw(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        winning_hand = TilesConverter.one_line_string_to_136_array("123m123p123s789s11z")
        room["hands"][0] = winning_hand
        room["last_draw"] = winning_hand[-1]
        result = mahjong_game._score_hand(room, 0, winning_hand[-1], True)
        self.assertIsNotNone(result)
        self.assertGreater(result.han, 0)
        self.assertGreater(result.cost["total"], 0)

    def test_tsumo_settles_points_and_advances_dealer_repeat(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        winning_hand = TilesConverter.one_line_string_to_136_array("123m123p123s789s11z")
        room["hands"][0] = winning_hand
        room["last_draw"] = winning_hand[-1]
        room["turn_seat"] = 0
        room["points"] = [25000] * 4
        state = mahjong_game.declare_tsumo(self.host)
        self.assertEqual(state["phase"], "ended")
        self.assertEqual(sum(player["points"] for player in state["players"]), 100000)
        state = mahjong_game.next_hand(self.host)
        self.assertEqual(state["phase"], "turn")
        self.assertEqual(state["dealer"], 0)
        self.assertEqual(state["honba"], 1)

    def test_kuitan_setting_controls_open_tanyao(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        open_meld = TilesConverter.string_to_136_array(man="234")
        winning_tile = TilesConverter.string_to_136_array(man="8")[0]
        room["hands"][0] = TilesConverter.string_to_136_array(man="67", pin="22345", sou="456")
        room["melds"][0] = [{
            "type": Meld.CHI,
            "tiles": open_meld,
            "called": open_meld[0],
            "from": 1,
            "open": True,
        }]

        room["settings"]["kuitan"] = False
        self.assertIsNone(mahjong_game._score_hand(room, 0, winning_tile, False))
        room["settings"]["kuitan"] = True
        result = mahjong_game._score_hand(room, 0, winning_tile, False)
        self.assertIsNotNone(result)
        self.assertIn("Tanyao", [yaku.name for yaku in result.yaku])

    def test_aka_dora_setting_changes_win_value_by_one_han(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        hand = TilesConverter.one_line_string_to_136_array(
            "123m340p123s789s11z", has_aka_dora=True
        )
        winning_tile = next(tile for tile in hand if tile // 4 == 0)
        room["hands"][0] = hand
        room["settings"]["aka_dora"] = False
        without_aka = mahjong_game._score_hand(room, 0, winning_tile, True)
        room["settings"]["aka_dora"] = True
        with_aka = mahjong_game._score_hand(room, 0, winning_tile, True)
        self.assertEqual(with_aka.han - without_aka.han, 1)

    def test_kuikae_setting_controls_same_tile_discard(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        room["hands"][0].pop()
        room["hands"][1] = [0, 8, 5] + [4 * tile_type for tile_type in range(3, 13)]
        call = {"action": "chi", "tiles": [0, 8]}

        room["settings"]["kuikae"] = False
        mahjong_game._apply_call(room, 1, 0, 4, call)
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.discard({**self.players[1], "tile": 5})

        room["hands"][1] = [0, 8, 5] + [4 * tile_type for tile_type in range(3, 13)]
        room["melds"][1] = []
        room["kuikae_forbidden"] = {}
        room["settings"]["kuikae"] = True
        mahjong_game._apply_call(room, 1, 0, 4, call)
        state = mahjong_game.discard({**self.players[1], "tile": 5})
        self.assertIn(state["phase"], ("reaction", "turn", "ended"))

    def test_tobi_ends_match_below_zero(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        room["points"][2] = -100
        mahjong_game._end_round(room, {
            "type": "draw",
            "winners": [],
            "loser": None,
            "scores": {},
            "repeat_dealer": False,
            "tenpai": [],
        }, "流局")
        self.assertTrue(room["match_over"])
        self.assertTrue(room["last_result"]["matchOver"])

    def test_closed_kan_uses_rinshan_and_reveals_next_dora(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        room["hands"][0] = [0, 1, 2, 3] + [4 * tile_type for tile_type in range(5, 15)]
        room["last_draw"] = 3
        state = mahjong_game.get_state(self.host)
        option = next(option for option in state["kanOptions"] if option["action"] == "ankan")
        state = mahjong_game.declare_kan({
            **self.host,
            "action": option["action"],
            "tiles": option["tiles"],
        })
        self.assertEqual(len(state["players"][0]["melds"][0]["tiles"]), 4)
        self.assertEqual(state["players"][0]["melds"][0]["type"], "kan")
        self.assertEqual(len(state["doraIndicators"]), 2)
        self.assertEqual(len(state["hand"]), 11)

    def test_riichi_ankan_is_allowed_only_when_waits_are_preserved(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        base_hand = TilesConverter.one_line_string_to_136_array("111m234p456s789m2z")
        room["hands"][0] = base_hand + [3]
        room["last_draw"] = 3
        room["riichi"][0] = True
        option = next(option for option in mahjong_game._kan_options(room, 0) if option["action"] == "ankan")
        state = mahjong_game.declare_kan({
            **self.host,
            "action": option["action"],
            "tiles": option["tiles"],
        })
        self.assertTrue(room["riichi"][0])
        self.assertEqual(state["players"][0]["melds"][0]["type"], "kan")

        room["hands"][0] = base_hand + [3]
        room["last_draw"] = base_hand[3]
        self.assertEqual(mahjong_game._kan_options(room, 0), [])

    def test_save_and_load_only_at_round_end_and_resume_next_hand(self):
        self.start_game()
        # 対局中はセーブ不可
        self.assertFalse(mahjong_game.get_state(self.host)["canSave"])
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.export_save(self.host)
        self.assertEqual(error.exception.status, 409)

        # 親流れの局終了状態を準備
        room = mahjong_game.ROOMS[self.host["room"]]
        room["points"] = [24000, 26000, 25000, 24000]
        room["riichi_sticks"] = 1
        room["honba"] = 2
        room["round_wind"] = 0
        room["hand_number"] = 2
        room["dealer"] = 1
        mahjong_game._end_round(room, {
            "type": "draw",
            "winners": [],
            "loser": None,
            "scores": {},
            "repeat_dealer": False,
            "tenpai": [],
        }, "流局")

        self.assertTrue(mahjong_game.get_state(self.host)["canSave"])
        exported = mahjong_game.export_save(self.host)
        save_data = exported["save"]
        self.assertEqual(save_data["next"], {
            "round_wind": 0,
            "hand_number": 3,
            "dealer": 2,
            "honba": 0,
            "riichi_sticks": 1,
            "points": [24000, 26000, 25000, 24000],
        })
        self.assertNotIn("hands", save_data)
        self.assertNotIn("wall", save_data)

        # ロードすると新しい待機ルームになり、4人そろうと次局から開始（元コード使用中なら新コード発行）
        self.assertEqual(save_data["room"], self.host["room"])
        restored_host = mahjong_game.load_save({"save": save_data})
        self.assertNotEqual(restored_host["room"], self.host["room"])
        self.assertFalse(restored_host["reusedRoom"])
        waiting = mahjong_game.get_state(restored_host)
        self.assertTrue(waiting["waiting"])
        self.assertEqual(waiting["handNumber"], 3)
        self.assertEqual(waiting["dealer"], 2)
        self.assertEqual(waiting["riichiSticks"], 1)
        self.assertEqual([p["points"] for p in waiting["players"]], [24000, 26000, 25000, 24000])

        for _ in range(3):
            mahjong_game.join_game({"room": restored_host["room"]})
        started = mahjong_game.get_state(restored_host)
        self.assertFalse(started["waiting"])
        self.assertEqual(started["phase"], "turn")
        self.assertEqual(started["turnSeat"], 2)
        self.assertEqual(started["handNumber"], 3)
        self.assertEqual(started["honba"], 0)
        self.assertEqual(started["riichiSticks"], 1)

        # 元ルームが消えた状態（再起動後など）でロードすると同じ招待コードを再利用
        del mahjong_game.ROOMS[self.host["room"]]
        reused_host = mahjong_game.load_save({"save": save_data})
        self.assertEqual(reused_host["room"], self.host["room"])
        self.assertTrue(reused_host["reusedRoom"])

    def test_handover_and_takeover_replaces_only_target_player(self):
        self.start_game()
        # 一般プレイヤーが他家の交代リンク発行を試みると拒否される
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.create_handover({**self.players[1], "targetSeat": 2})
        self.assertEqual(error.exception.status, 403)

        # 南家(seat 1)が自分用の交代リンクを発行
        handover = mahjong_game.create_handover(self.players[1])
        self.assertEqual(handover["seat"], 1)
        self.assertTrue(mahjong_game.get_state(self.players[0])["players"][1]["handoverPending"])

        # 交代完了：同じ卓コード・同じ席1のまま新トークンに切り替わる
        replacement = mahjong_game.takeover_seat({
            "room": self.host["room"],
            "handover": handover["handover"],
        })
        self.assertEqual(replacement["room"], self.host["room"])
        self.assertEqual(replacement["seat"], 1)
        self.assertNotEqual(replacement["token"], self.players[1]["token"])
        self.assertFalse(mahjong_game.get_state(self.players[0])["players"][1]["handoverPending"])

        # 旧トークンは無効化され、交代リンクも1回限りで再利用不可
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.get_state(self.players[1])
        self.assertEqual(error.exception.status, 403)
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.takeover_seat({
                "room": self.host["room"],
                "handover": handover["handover"],
            })
        self.assertEqual(error.exception.status, 403)

        # 他の3人は影響を受けず、新プレイヤーが席1の情報をそのまま見られる
        self.assertEqual(mahjong_game.get_state(self.players[0])["phase"], "turn")
        self.assertEqual(mahjong_game.get_state(replacement)["seat"], 1)

        # ホストは他家(seat 2)の交代リンクを発行・取消できる
        host_handover = mahjong_game.create_handover({**self.host, "targetSeat": 2})
        mahjong_game.cancel_handover({**self.host, "targetSeat": 2})
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.takeover_seat({
                "room": self.host["room"],
                "handover": host_handover["handover"],
            })
        self.assertEqual(error.exception.status, 403)

    def test_room_chat_and_away_status_are_isolated_to_room(self):
        self.start_game()
        other_host = mahjong_game.create_game({
            "aka_dora": True,
            "kuitan": True,
            "kuikae": False,
            "tobi": True,
        })

        # チャット送信とバリデーション
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.send_chat({**self.host, "text": "   "})
        mahjong_game.send_chat({**self.players[1], "text": "ちょっと中座します"})
        chat = mahjong_game.get_state(self.host)["chat"]
        self.assertEqual(len(chat), 1)
        self.assertEqual(chat[0]["text"], "ちょっと中座します")
        self.assertEqual(chat[0]["seat"], 1)
        self.assertFalse(chat[0]["system"])
        # 別の卓には漏れない
        self.assertEqual(mahjong_game.get_state(other_host)["chat"], [])

        # 中座状態の切り替えでプレイヤー状態とシステムログが更新される
        state = mahjong_game.set_away({**self.players[1], "away": True})
        self.assertTrue(state["players"][1]["away"])
        self.assertTrue(state["chat"][-1]["system"])
        self.assertIn("中座", state["chat"][-1]["text"])

        # 同じ状態への再送信では重複ログを増やさない
        count_before = len(state["chat"])
        state = mahjong_game.set_away({**self.players[1], "away": True})
        self.assertEqual(len(state["chat"]), count_before)

        # 交代完了時は中座状態が自動解除される
        handover = mahjong_game.create_handover(self.players[1])
        replacement = mahjong_game.takeover_seat({
            "room": self.host["room"],
            "handover": handover["handover"],
        })
        self.assertFalse(mahjong_game.get_state(replacement)["players"][1]["away"])

        # 解除（戻る）
        mahjong_game.set_away({**self.host, "away": True})
        state = mahjong_game.set_away({**self.host, "away": False})
        self.assertFalse(state["players"][0]["away"])
        self.assertIn("戻りました", state["chat"][-1]["text"])

    def test_save_rejected_when_match_ends_after_south_four(self):
        self.start_game()
        room = mahjong_game.ROOMS[self.host["room"]]
        room["round_wind"] = 1
        room["hand_number"] = 4
        room["dealer"] = 3
        mahjong_game._end_round(room, {
            "type": "draw",
            "winners": [],
            "loser": None,
            "scores": {},
            "repeat_dealer": False,
            "tenpai": [],
        }, "流局")
        self.assertFalse(mahjong_game.get_state(self.host)["canSave"])
        with self.assertRaises(mahjong_game.MahjongGameError) as error:
            mahjong_game.export_save(self.host)
        self.assertEqual(error.exception.status, 409)

        # 連荘なら南4局でもセーブ可
        room["last_result"]["repeat_dealer"] = True
        self.assertTrue(mahjong_game.get_state(self.host)["canSave"])
        save_data = mahjong_game.export_save(self.host)["save"]
        self.assertEqual(save_data["next"]["round_wind"], 1)
        self.assertEqual(save_data["next"]["hand_number"], 4)
        self.assertEqual(save_data["next"]["honba"], 1)

    def test_invalid_save_data_is_rejected(self):
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.load_save({"save": {"format": "wrong", "version": 1}})
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.load_save({"save": {
                "format": mahjong_game.SAVE_FORMAT,
                "version": mahjong_game.SAVE_VERSION,
                "settings": {"aka_dora": True, "kuitan": True, "kuikae": False, "tobi": True},
                "next": {
                    "round_wind": 0,
                    "hand_number": 1,
                    "dealer": 0,
                    "honba": 0,
                    "riichi_sticks": 0,
                    "points": [25000, 25000, 25000, -100],
                },
            }})


if __name__ == "__main__":
    unittest.main()
