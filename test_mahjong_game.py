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
            "river_layout": "compact",
        })

        states = self.start_game()
        self.assertTrue(all(not state["waiting"] for state in states))
        self.assertEqual([len(state["hand"]) for state in states], [14, 13, 13, 13])
        self.assertEqual([state["players"][0]["handCount"] for state in states], [14] * 4)
        self.assertEqual(sum(len(hand) for hand in mahjong_game.ROOMS[self.host["room"]]["hands"]), 53)

    def test_invalid_settings_are_rejected(self):
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.create_game({"aka_dora": "yes"})
        with self.assertRaises(mahjong_game.MahjongGameError):
            mahjong_game.create_game({"river_layout": "sideways"})

    def test_table_river_layout_is_shared_with_room_players(self):
        table_host = mahjong_game.create_game({"river_layout": "table"})
        self.assertEqual(mahjong_game.get_state(table_host)["settings"]["river_layout"], "table")
        table_guest = mahjong_game.join_game({"room": table_host["room"]})
        self.assertEqual(mahjong_game.get_state(table_guest)["settings"]["river_layout"], "table")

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


if __name__ == "__main__":
    unittest.main()
