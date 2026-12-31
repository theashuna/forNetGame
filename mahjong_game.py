import itertools
import random
import secrets
import threading
import time
from collections import deque

from mahjong.constants import EAST, NORTH, SOUTH, WEST
from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules
from mahjong.meld import Meld
from mahjong.shanten import Shanten
from mahjong.tile import TilesConverter


ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROOMS = {}
ROOMS_LOCK = threading.Lock()
ROOM_TTL_SECONDS = 21600
SAVE_FORMAT = "fornetgame-mahjong-save"
SAVE_VERSION = 1
CHAT_MAX_MESSAGES = 50
CHAT_MAX_TEXT_LENGTH = 200
WINDS = (EAST, SOUTH, WEST, NORTH)
WIND_NAMES = ("東", "南", "西", "北")
TILE_NAMES = (
    [f"{number}萬" for number in range(1, 10)]
    + [f"{number}筒" for number in range(1, 10)]
    + [f"{number}索" for number in range(1, 10)]
    + ["東", "南", "西", "北", "白", "發", "中"]
)
RED_TILE_IDS = {16, 52, 88}


class MahjongGameError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def _error(message, status=400):
    raise MahjongGameError(message, status)


def _tile_type(tile_id):
    return tile_id // 4


def _tile_data(tile_id):
    tile_type = _tile_type(tile_id)
    return {
        "id": tile_id,
        "type": tile_type,
        "label": TILE_NAMES[tile_type],
        "red": tile_id in RED_TILE_IDS,
    }


def _normalize_settings(data):
    names = ("aka_dora", "kuitan", "kuikae", "tobi")
    settings = {}
    for name in names:
        value = data.get(name, name in ("aka_dora", "kuitan", "tobi"))
        if type(value) is not bool:
            _error("ルール設定の形式が正しくありません。")
        settings[name] = value
    return settings


def _new_wall(aka_dora):
    tiles = list(range(136))
    random.SystemRandom().shuffle(tiles)
    return tiles


def _start_hand(room):
    wall = _new_wall(room["settings"]["aka_dora"])
    room["wall"] = wall[:-14]
    room["dead_wall"] = wall[-14:]
    room["hands"] = [[] for _ in range(4)]
    room["melds"] = [[] for _ in range(4)]
    room["rivers"] = [[] for _ in range(4)]
    room["riichi"] = [False] * 4
    room["ippatsu"] = [False] * 4
    room["furiten"] = [set() for _ in range(4)]
    room["temporary_furiten"] = [False] * 4
    room["riichi_furiten"] = [False] * 4
    room["dora_indicators"] = [room["dead_wall"][0]]
    room["ura_indicators"] = [room["dead_wall"][1]]
    room["kan_count"] = 0
    room["current_discard"] = None
    room["pending"] = None
    room["phase"] = "turn"
    room["turn_seat"] = room["dealer"]
    room["last_draw"] = None
    room["last_draw_source"] = None
    room["draw_count"] = 0
    room["kuikae_forbidden"] = {}
    for _ in range(13):
        for seat in range(4):
            room["hands"][seat].append(room["wall"].pop())
    for hand in room["hands"]:
        hand.sort(key=lambda tile: (_tile_type(tile), tile in RED_TILE_IDS, tile))
    _draw(room, room["dealer"], replacement=False)
    room["message"] = f"{WIND_NAMES[room['round_wind']]}場{room['hand_number']}局。{WIND_NAMES[room['dealer']]}家の手番です。"


def _draw(room, seat, replacement, rinshan=False):
    if replacement:
        if room["kan_count"] >= 4 or room["draw_count"] >= len(room["dead_wall"]) - 10 or not room["wall"]:
            _finish_draw(room, "王牌から補充できません。流局です。")
            return
        room["wall"].pop()
        tile_id = room["dead_wall"][10 + room["draw_count"]]
        room["draw_count"] += 1
        room["kan_count"] += 1
        room["dora_indicators"].append(room["dead_wall"][room["kan_count"] * 2])
        room["ura_indicators"].append(room["dead_wall"][room["kan_count"] * 2 + 1])
        room["last_draw_source"] = "rinshan" if rinshan else "kan"
    else:
        if not room["wall"]:
            _finish_draw(room, "山牌がなくなりました。流局です。")
            return
        tile_id = room["wall"].pop()
        room["last_draw_source"] = "normal"
    room["hands"][seat].append(tile_id)
    room["hands"][seat].sort(key=lambda tile: (_tile_type(tile), tile in RED_TILE_IDS, tile))
    room["last_draw"] = tile_id
    room["temporary_furiten"][seat] = False
    room["turn_seat"] = seat
    room["phase"] = "turn"
    room["pending"] = None


def create_game(data):
    settings = _normalize_settings(data)
    with ROOMS_LOCK:
        _expire_rooms(time.time())
        while True:
            code = "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(5))
            if code not in ROOMS:
                break
        token = secrets.token_urlsafe(24)
        room = {
            "created_at": time.time(),
            "players": [token, None, None, None],
            "settings": settings,
            "points": [25000, 25000, 25000, 25000],
            "riichi_sticks": 0,
            "honba": 0,
            "dealer": 0,
            "round_wind": 0,
            "hand_number": 1,
            "match_over": False,
            "last_result": None,
        }
        ROOMS[code] = room
        return {"room": code, "token": token, "seat": 0}


def join_game(data):
    code = str(data.get("room", "")).strip().upper()
    with ROOMS_LOCK:
        _expire_rooms(time.time())
        room = _find_room(code)
        if room["match_over"] or room.get("phase") not in (None, "waiting"):
            _error("この対局はすでに始まっています。", 409)
        try:
            seat = room["players"].index(None)
        except ValueError:
            _error("この対局ルームは満員です。", 409)
        token = secrets.token_urlsafe(24)
        room["players"][seat] = token
        if all(player is not None for player in room["players"]):
            _start_hand(room)
        else:
            room["phase"] = "waiting"
            room["message"] = f"あと{4 - sum(player is not None for player in room['players'])}人の参加を待っています。"
        return {"room": code, "token": token, "seat": seat}


def get_state(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        return _public_state(code, room, seat)


def discard(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        if room["phase"] != "turn" or seat != room["turn_seat"]:
            _error("今はあなたの手番ではありません。", 409)
        tile_id = data.get("tile")
        if type(tile_id) is not int or tile_id not in room["hands"][seat]:
            _error("その牌は手牌にありません。")
        if room["riichi"][seat] and tile_id != room["last_draw"]:
            _error("リーチ後はツモった牌を捨ててください。", 409)
        if _tile_type(tile_id) in room.get("kuikae_forbidden", {}).get(seat, set()):
            _error("喰い替え禁止のため、その牌は捨てられません。")

        declares_riichi = data.get("riichi", False)
        if type(declares_riichi) is not bool:
            _error("リーチ指定の形式が正しくありません。")
        if declares_riichi:
            if room["riichi"][seat] or room["melds"][seat] or room["points"][seat] < 1000 or len(room["wall"]) < 4:
                _error("この状態ではリーチできません。")
            remaining = list(room["hands"][seat])
            remaining.remove(tile_id)
            if not _is_tenpai(remaining):
                _error("その牌を捨ててもテンパイになりません。")
            room["points"][seat] -= 1000
            room["riichi_sticks"] += 1
            room["riichi"][seat] = True
            room["ippatsu"][seat] = True

        was_riichi = room["riichi"][seat] and not declares_riichi
        room["hands"][seat].remove(tile_id)
        room["rivers"][seat].append({
            "tile": tile_id,
            "tsumogiri": tile_id == room["last_draw"],
            "riichi": declares_riichi,
        })
        room["furiten"][seat].add(_tile_type(tile_id))
        room["kuikae_forbidden"] = {}
        if was_riichi:
            room["ippatsu"][seat] = False
        room["last_draw"] = None
        room["phase"] = "reaction"
        room["current_discard"] = {"seat": seat, "tile": tile_id}
        options = {}
        for other in range(4):
            if other != seat:
                options[other] = _reaction_options(room, other, seat, tile_id)
        room["pending"] = {
            "options": options,
            "responses": {other: None for other, values in options.items() if values},
        }
        room["message"] = f"{WIND_NAMES[seat]}家が{TILE_NAMES[_tile_type(tile_id)]}を捨てました。"
        if not room["pending"]["responses"]:
            _resolve_reactions(room)
        return _public_state(code, room, seat)


def respond(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        pending = room.get("pending")
        if room["phase"] != "reaction" or pending is None:
            _error("鳴き・ロンを選べる状態ではありません。", 409)
        choices = pending["options"].get(seat, [])
        if not choices:
            _error("この牌に対して選べる操作はありません。", 409)
        if pending["responses"].get(seat) is not None:
            _error("すでに応答しています。", 409)
        action = data.get("action")
        tiles = data.get("tiles", [])
        if not isinstance(tiles, list) or any(type(tile) is not int for tile in tiles):
            _error("鳴き牌の指定が不正です。")
        selected = next(
            (choice for choice in choices if choice["action"] == action and choice.get("tiles", []) == tiles),
            None,
        )
        if selected is None:
            _error("その操作はできません。", 409)
        if selected["action"] == "pass" and any(choice["action"] == "ron" for choice in choices):
            if room["riichi"][seat]:
                room["riichi_furiten"][seat] = True
            else:
                room["temporary_furiten"][seat] = True
        pending["responses"][seat] = selected
        if all(response is not None for response in pending["responses"].values()):
            _resolve_reactions(room)
        return _public_state(code, room, seat)


def declare_tsumo(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        if room["phase"] != "turn" or seat != room["turn_seat"]:
            _error("今はあなたの手番ではありません。", 409)
        if room["last_draw"] is None:
            _error("ツモ牌がありません。", 409)
        score = _score_hand(room, seat, room["last_draw"], True)
        if score is None:
            _error("役がないか、和了形ではありません。")
        _finish_win(room, [seat], None, {seat: score}, "ツモ")
        return _public_state(code, room, seat)


def declare_kan(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        if room["phase"] != "turn" or seat != room["turn_seat"] or room["last_draw"] is None:
            _error("自分のツモ番にカンを宣言してください。", 409)
        action = data.get("action")
        tiles = data.get("tiles")
        if not isinstance(tiles, list) or any(type(tile) is not int for tile in tiles):
            _error("カンする牌の指定が不正です。")
        choice = next(
            (option for option in _kan_options(room, seat)
             if option["action"] == action and option["tiles"] == tiles),
            None,
        )
        if choice is None:
            _error("そのカンはできません。", 409)

        if action == "ankan":
            _complete_kan(room, seat, choice)
        else:
            added_tile = choice["tiles"][0]
            options = {}
            for other in range(4):
                if other == seat:
                    continue
                reaction = [{"action": "pass", "tiles": [], "label": "パス"}]
                if not room["riichi_furiten"][other] and not room["temporary_furiten"][other] and not _winning_wait_types(room, other).intersection(room["furiten"][other]):
                    if _score_hand(room, other, added_tile, False, chankan=True) is not None:
                        reaction.append({"action": "ron", "tiles": [], "label": "槍槓ロン"})
                if len(reaction) > 1:
                    options[other] = reaction
            room["current_discard"] = {"seat": seat, "tile": added_tile, "kan_rob": True}
            room["pending"] = {
                "options": options,
                "responses": {other: None for other in options},
                "kan": {"seat": seat, "action": action, "tiles": choice["tiles"], "meldIndex": choice.get("meldIndex")},
            }
            room["phase"] = "reaction"
            room["message"] = f"{WIND_NAMES[seat]}家が加カンを宣言しました。"
            if not room["pending"]["responses"]:
                _resolve_reactions(room)
        return _public_state(code, room, seat)


def _compute_next_hand(room):
    if room.get("phase") != "ended" or room.get("match_over"):
        return None
    result = room.get("last_result")
    if not isinstance(result, dict):
        return None
    if room["settings"]["tobi"] and any(points < 0 for points in room["points"]):
        return None
    round_wind = room["round_wind"]
    hand_number = room["hand_number"]
    dealer = room["dealer"]
    honba = room["honba"]
    if result.get("repeat_dealer", False):
        honba += 1
    else:
        honba = 0
        dealer = (dealer + 1) % 4
        hand_number += 1
        if hand_number > 4:
            hand_number = 1
            round_wind += 1
        if round_wind > 1:
            return None
    return {
        "round_wind": round_wind,
        "hand_number": hand_number,
        "dealer": dealer,
        "honba": honba,
        "riichi_sticks": room["riichi_sticks"],
        "points": list(room["points"]),
    }


def _validate_save_data(save):
    if not isinstance(save, dict):
        _error("セーブデータの形式が正しくありません。")
    if save.get("format") != SAVE_FORMAT or save.get("version") != SAVE_VERSION:
        _error("対応していないセーブデータ形式です。")
    raw_settings = save.get("settings")
    if not isinstance(raw_settings, dict):
        _error("セーブデータのルール設定が不正です。")
    required_settings = ("aka_dora", "kuitan", "kuikae", "tobi")
    settings = {}
    for name in required_settings:
        value = raw_settings.get(name)
        if type(value) is not bool:
            _error("セーブデータのルール設定が不正です。")
        settings[name] = value

    raw_next = save.get("next")
    if not isinstance(raw_next, dict):
        _error("セーブデータの進行情報が不正です。")
    round_wind = raw_next.get("round_wind")
    hand_number = raw_next.get("hand_number")
    dealer = raw_next.get("dealer")
    honba = raw_next.get("honba")
    riichi_sticks = raw_next.get("riichi_sticks")
    points = raw_next.get("points")
    if type(round_wind) is not int or round_wind not in (0, 1):
        _error("セーブデータの場風が不正です。")
    if type(hand_number) is not int or not (1 <= hand_number <= 4):
        _error("セーブデータの局数が不正です。")
    if type(dealer) is not int or not (0 <= dealer <= 3):
        _error("セーブデータの親情報が不正です。")
    if type(honba) is not int or not (0 <= honba <= 100):
        _error("セーブデータの本場数が不正です。")
    if type(riichi_sticks) is not int or not (0 <= riichi_sticks <= 100):
        _error("セーブデータの供託本数が不正です。")
    if (
        not isinstance(points, list)
        or len(points) != 4
        or any(type(value) is not int or not (-500000 <= value <= 500000) for value in points)
    ):
        _error("セーブデータの持ち点が不正です。")
    if settings["tobi"] and any(value < 0 for value in points):
        _error("飛び終了状態のセーブデータは再開できません。")
    raw_room = save.get("room")
    preferred_room = None
    if raw_room is not None:
        if not isinstance(raw_room, str):
            _error("セーブデータのルームコードが不正です。")
        candidate = raw_room.strip().upper()
        if candidate:
            if len(candidate) != 5 or any(ch not in ROOM_CODE_ALPHABET for ch in candidate):
                _error("セーブデータのルームコード形式が不正です。")
            preferred_room = candidate

    return settings, {
        "round_wind": round_wind,
        "hand_number": hand_number,
        "dealer": dealer,
        "honba": honba,
        "riichi_sticks": riichi_sticks,
        "points": list(points),
    }, preferred_room


def export_save(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        if room.get("phase") != "ended":
            _error("局終了時のみセーブできます。", 409)
        if room.get("match_over"):
            _error("対局が終了しているためセーブできません。", 409)
        next_state = _compute_next_hand(room)
        if next_state is None:
            _error("この局で対局が終了するためセーブできません。", 409)
        wind_label = WIND_NAMES[next_state["round_wind"]]
        point_summary = "・".join(
            f"{WIND_NAMES[(index - next_state['dealer']) % 4]}家{next_state['points'][index]:,}点"
            for index in range(4)
        )
        save = {
            "format": SAVE_FORMAT,
            "version": SAVE_VERSION,
            "room": code,
            "savedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "settings": dict(room["settings"]),
            "next": next_state,
            "summary": f"{wind_label}場{next_state['hand_number']}局 {next_state['honba']}本場 / 供託{next_state['riichi_sticks']}本 / {point_summary}",
        }
        wind_key = "east" if next_state["round_wind"] == 0 else "south"
        filename = f"mahjong-{code}-{wind_key}{next_state['hand_number']}-h{next_state['honba']}.json"
        return {"filename": filename, "save": save}


def load_save(data):
    settings, next_state, preferred_room = _validate_save_data(data.get("save"))
    with ROOMS_LOCK:
        _expire_rooms(time.time())
        reused_room = False
        if preferred_room and preferred_room not in ROOMS:
            code = preferred_room
            reused_room = True
        else:
            while True:
                code = "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(5))
                if code not in ROOMS:
                    break
        token = secrets.token_urlsafe(24)
        wind_label = WIND_NAMES[next_state["round_wind"]]
        note = ""
        if preferred_room and not reused_room:
            note = f"（元のコード {preferred_room} は使用中のため、新しいコード {code} を発行しました）"
        room = {
            "created_at": time.time(),
            "players": [token, None, None, None],
            "settings": settings,
            "points": next_state["points"],
            "riichi_sticks": next_state["riichi_sticks"],
            "honba": next_state["honba"],
            "dealer": next_state["dealer"],
            "round_wind": next_state["round_wind"],
            "hand_number": next_state["hand_number"],
            "match_over": False,
            "last_result": None,
            "phase": "waiting",
            "message": (
                f"セーブデータ（{wind_label}場{next_state['hand_number']}局 {next_state['honba']}本場・"
                f"供託{next_state['riichi_sticks']}本）から復元しました。あと3人の参加を待っています。{note}"
            ),
        }
        ROOMS[code] = room
        return {
            "room": code,
            "token": token,
            "seat": 0,
            "reusedRoom": reused_room,
            "requestedRoom": preferred_room,
        }


def create_handover(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        if room.get("match_over"):
            _error("対局は終了しています。", 409)
        target_seat = data.get("targetSeat", seat)
        if type(target_seat) is not int or not (0 <= target_seat <= 3):
            _error("交代する席の指定が不正です。")
        if target_seat != seat and seat != 0:
            _error("他の席の交代リンクはホスト（起家席）のみ発行できます。", 403)
        if room["players"][target_seat] is None:
            _error("その席にはまだ参加者がいません。", 409)
        handover_token = secrets.token_urlsafe(12)
        room.setdefault("handovers", {})[target_seat] = handover_token
        wind_label = WIND_NAMES[(target_seat - room["dealer"]) % 4]
        return {
            "room": code,
            "seat": target_seat,
            "wind": wind_label,
            "handover": handover_token,
        }


def cancel_handover(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        target_seat = data.get("targetSeat", seat)
        if type(target_seat) is not int or not (0 <= target_seat <= 3):
            _error("席の指定が不正です。")
        if target_seat != seat and seat != 0:
            _error("他の席の交代リンクはホスト（起家席）のみ取り消せます。", 403)
        room.get("handovers", {}).pop(target_seat, None)
        return {"room": code, "seat": target_seat, "cancelled": True}


def takeover_seat(data):
    code = str(data.get("room", "")).strip().upper()
    handover_token = data.get("handover")
    if not isinstance(handover_token, str) or not handover_token:
        _error("交代コードが指定されていません。")
    with ROOMS_LOCK:
        _expire_rooms(time.time())
        room = _find_room(code)
        handovers = room.get("handovers", {})
        matched_seat = None
        for seat, saved_token in handovers.items():
            if secrets.compare_digest(saved_token, handover_token):
                matched_seat = seat
                break
        if matched_seat is None:
            _error("交代リンクが無効か、すでに使用済みです。", 403)
        new_token = secrets.token_urlsafe(24)
        room["players"][matched_seat] = new_token
        room.setdefault("away", [False] * 4)[matched_seat] = False
        del handovers[matched_seat]
        _append_chat(room, matched_seat, f"{WIND_NAMES[(matched_seat - room['dealer']) % 4]}家が交代しました。", system=True)
        return {"room": code, "token": new_token, "seat": matched_seat}


def _append_chat(room, seat, text, system=False):
    chat = room.setdefault("chat", deque(maxlen=CHAT_MAX_MESSAGES))
    message_id = room.get("chat_next_id", 1)
    room["chat_next_id"] = message_id + 1
    entry = {
        "id": message_id,
        "seat": seat,
        "wind": WIND_NAMES[(seat - room["dealer"]) % 4],
        "text": text,
        "system": system,
        "createdAt": time.time(),
    }
    chat.append(entry)
    return entry


def send_chat(data):
    code, room, seat = _authorized_room(data)
    raw_text = data.get("text")
    if not isinstance(raw_text, str):
        _error("メッセージを入力してください。")
    cleaned = "".join(
        " " if ch in "\r\n\t" else ch
        for ch in raw_text
        if ch in "\r\n\t" or ch.isprintable()
    )
    text = " ".join(cleaned.split()).strip()
    if not text or len(text) > CHAT_MAX_TEXT_LENGTH:
        _error(f"メッセージは1〜{CHAT_MAX_TEXT_LENGTH}文字で入力してください。")
    with ROOMS_LOCK:
        _append_chat(room, seat, text, system=False)
        return _public_state(code, room, seat)


def set_away(data):
    code, room, seat = _authorized_room(data)
    away = data.get("away")
    if type(away) is not bool:
        _error("中座状態の指定が正しくありません。")
    with ROOMS_LOCK:
        away_flags = room.setdefault("away", [False] * 4)
        changed = away_flags[seat] != away
        away_flags[seat] = away
        if changed:
            wind_label = WIND_NAMES[(seat - room["dealer"]) % 4]
            _append_chat(
                room,
                seat,
                f"{wind_label}家が中座しました。" if away else f"{wind_label}家が戻りました。",
                system=True,
            )
        return _public_state(code, room, seat)


def next_hand(data):
    code, room, seat = _authorized_room(data)
    with ROOMS_LOCK:
        if room["phase"] != "ended":
            _error("局が終わってから次局へ進めます。", 409)
        if room["match_over"]:
            _error("対局は終了しています。", 409)
        if room["settings"]["tobi"] and any(points < 0 for points in room["points"]):
            room["match_over"] = True
            room["message"] = "飛び終了により対局が終了しました。"
            room["last_result"]["matchOver"] = True
            return _public_state(code, room, seat)
        next_state = _compute_next_hand(room)
        if next_state is None:
            room["match_over"] = True
            room["message"] = "半荘が終了しました。"
            room["last_result"]["matchOver"] = True
            return _public_state(code, room, seat)
        room["round_wind"] = next_state["round_wind"]
        room["hand_number"] = next_state["hand_number"]
        room["dealer"] = next_state["dealer"]
        room["honba"] = next_state["honba"]
        _start_hand(room)
        return _public_state(code, room, seat)


def _expire_rooms(now):
    for code, room in list(ROOMS.items()):
        if now - room["created_at"] > ROOM_TTL_SECONDS:
            del ROOMS[code]


def _find_room(code):
    room = ROOMS.get(code)
    if room is None:
        _error("対局ルームが見つかりません。コードを確認してください。", 404)
    return room


def _authorized_room(data):
    code = str(data.get("room", "")).strip().upper()
    with ROOMS_LOCK:
        _expire_rooms(time.time())
        room = _find_room(code)
        token = data.get("token")
        if not isinstance(token, str):
            _error("この対局ルームに参加していません。", 403)
        try:
            seat = room["players"].index(token)
        except ValueError:
            _error("この対局ルームに参加していません。", 403)
        return code, room, seat


def _is_tenpai(tiles):
    if sum(TilesConverter.to_34_array(tiles)) % 3 != 1:
        return False
    return Shanten.calculate_shanten(TilesConverter.to_34_array(tiles)) == 0


def _winning_wait_types(room, seat):
    return _wait_types_for_hand(room["hands"][seat], room["melds"][seat])


def _wait_types_for_hand(tiles, melds):
    visible_tiles = list(tiles) + [tile for meld in melds for tile in meld["tiles"]]
    counts = TilesConverter.to_34_array(tiles)
    visible_counts = TilesConverter.to_34_array(visible_tiles)
    waits = set()
    for tile_type, count in enumerate(counts):
        if visible_counts[tile_type] >= 4:
            continue
        trial = list(counts)
        trial[tile_type] += 1
        if Shanten.calculate_shanten(trial) == -1:
            waits.add(tile_type)
    return waits


def _ankan_preserves_riichi_waits(room, seat, kan_tiles):
    drawn_tile = room["last_draw"]
    if drawn_tile not in kan_tiles:
        return False
    before_hand = list(room["hands"][seat])
    before_hand.remove(drawn_tile)
    waits_before = _wait_types_for_hand(before_hand, room["melds"][seat])

    after_hand = list(room["hands"][seat])
    for tile in kan_tiles:
        after_hand.remove(tile)
    after_melds = room["melds"][seat] + [{
        "tiles": kan_tiles,
        "type": Meld.KAN,
        "open": False,
    }]
    return waits_before == _wait_types_for_hand(after_hand, after_melds)


def _player_wind(room, seat):
    return WINDS[(seat - room["dealer"]) % 4]


def _score_hand(room, seat, win_tile, tsumo, chankan=False):
    all_tiles = list(room["hands"][seat]) if tsumo else list(room["hands"][seat]) + [win_tile]
    melds = []
    for meld_data in room["melds"][seat]:
        melds.append(Meld(
            meld_type=meld_data["type"],
            tiles=meld_data["tiles"],
            opened=meld_data.get("open", True),
            called_tile=meld_data["called"],
            who=seat,
            from_who=meld_data["from"],
        ))
        all_tiles.extend(meld_data["tiles"])

    optional_rules = OptionalRules(
        has_open_tanyao=room["settings"]["kuitan"],
        has_aka_dora=room["settings"]["aka_dora"],
    )
    is_last_tile = not room["wall"]
    is_rinshan = tsumo and room["last_draw_source"] == "rinshan"
    config = HandConfig(
        is_tsumo=tsumo,
        is_riichi=room["riichi"][seat],
        is_ippatsu=room["ippatsu"][seat],
        is_rinshan=is_rinshan,
        is_chankan=chankan,
        is_haitei=tsumo and is_last_tile and not is_rinshan,
        is_houtei=not tsumo and is_last_tile,
        player_wind=_player_wind(room, seat),
        round_wind=WINDS[min(room["round_wind"], 1)],
        tsumi_number=room["honba"],
        options=optional_rules,
    )
    result = HandCalculator.estimate_hand_value(
        all_tiles,
        win_tile,
        melds=melds,
        dora_indicators=room["dora_indicators"],
        ura_dora_indicators=room["ura_indicators"] if room["riichi"][seat] else [],
        config=config,
    )
    return None if result.error else result


def _combinations_for_type(hand, tile_type, count):
    matching = [tile for tile in hand if _tile_type(tile) == tile_type]
    return [list(values) for values in itertools.combinations(matching, count)]


def _chi_combinations(hand, called_type):
    if called_type >= 27:
        return []
    rank = called_type % 9
    suit_start = called_type - rank
    results = []
    for sequence_start in range(max(0, rank - 2), min(rank, 6) + 1):
        sequence = [suit_start + sequence_start + offset for offset in range(3)]
        if called_type not in sequence:
            continue
        missing = [tile_type for tile_type in sequence if tile_type != called_type]
        by_type = [_combinations_for_type(hand, tile_type, 1) for tile_type in missing]
        if all(by_type):
            for first, second in itertools.product(*by_type):
                results.append(first + second)
    return results


def _reaction_options(room, seat, discarder, tile_id):
    hand = room["hands"][seat]
    called_type = _tile_type(tile_id)
    options = [{"action": "pass", "tiles": [], "label": "パス"}]
    if room.get("current_discard", {}).get("kan_rob"):
        if not room["riichi_furiten"][seat] and not room["temporary_furiten"][seat] and not _winning_wait_types(room, seat).intersection(room["furiten"][seat]):
            if _score_hand(room, seat, tile_id, False, chankan=True) is not None:
                options.append({"action": "ron", "tiles": [], "label": "槍槓ロン"})
        return options if len(options) > 1 else []
    if not room["riichi"][seat]:
        pon = _combinations_for_type(hand, called_type, 2)
        kan = _combinations_for_type(hand, called_type, 3) if room["wall"] and room["kan_count"] < 4 else []
        options.extend({"action": "pon", "tiles": tiles, "label": f"ポン {TILE_NAMES[called_type]}"}
                       for tiles in pon)
        options.extend({"action": "kan", "tiles": tiles, "label": f"カン {TILE_NAMES[called_type]}"}
                       for tiles in kan)
        if seat == (discarder + 1) % 4:
            options.extend({"action": "chi", "tiles": tiles, "label": "チー"}
                           for tiles in _chi_combinations(hand, called_type))
    waits = _winning_wait_types(room, seat)
    if not room["temporary_furiten"][seat] and not waits.intersection(room["furiten"][seat]):
        if _score_hand(room, seat, tile_id, False) is not None:
            options.append({"action": "ron", "tiles": [], "label": "ロン"})
    return options if len(options) > 1 else []


def _resolve_reactions(room):
    pending = room["pending"]
    responses = pending["responses"]
    discarder = room["current_discard"]["seat"]
    tile_id = room["current_discard"]["tile"]
    rons = [seat for seat, response in responses.items() if response["action"] == "ron"]
    if rons:
        scores = {
            seat: _score_hand(
                room, seat, tile_id, False,
                chankan=bool(room.get("current_discard", {}).get("kan_rob")),
            )
            for seat in rons
        }
        _finish_win(room, rons, discarder, scores, "ロン")
        return

    if pending.get("kan"):
        kan = pending["kan"]
        _complete_kan(room, kan["seat"], kan)
        return

    claims = [
        (seat, response)
        for seat, response in responses.items()
        if response["action"] in ("pon", "kan", "chi")
    ]
    if claims:
        priority = {"kan": 0, "pon": 0, "chi": 1}
        claims.sort(key=lambda entry: (priority[entry[1]["action"]], (entry[0] - discarder) % 4))
        seat, response = claims[0]
        _apply_call(room, seat, discarder, tile_id, response)
        return

    room["pending"] = None
    room["current_discard"] = None
    next_seat = (discarder + 1) % 4
    if not room["wall"]:
        _finish_draw(room, "山牌がなくなりました。流局です。")
    else:
        _draw(room, next_seat, replacement=False)
        room["message"] = f"{WIND_NAMES[next_seat]}家のツモ番です。"


def _apply_call(room, seat, discarder, called_tile, response):
    action = response["action"]
    hand = room["hands"][seat]
    own_tiles = response["tiles"]
    for tile in own_tiles:
        hand.remove(tile)
    meld_tiles = list(own_tiles) + [called_tile]
    meld_type = {"chi": Meld.CHI, "pon": Meld.PON, "kan": Meld.KAN}[action]
    room["melds"][seat].append({
        "type": meld_type,
        "tiles": meld_tiles,
        "called": called_tile,
        "from": discarder,
        "open": True,
    })
    room["ippatsu"] = [False] * 4
    room["pending"] = None
    room["current_discard"] = None
    room["turn_seat"] = seat
    room["phase"] = "turn"
    if action == "kan":
        room["last_draw"] = None
        _draw(room, seat, replacement=True, rinshan=True)
    else:
        room["last_draw"] = None
        room["last_draw_source"] = None
        if not room["settings"]["kuikae"]:
            called_type = _tile_type(called_tile)
            forbidden = {called_type}
            if action == "chi":
                own_types = sorted({_tile_type(tile) for tile in own_tiles})
                rank = own_types[0] % 9
                suit_start = own_types[0] - rank
                for start in range(max(0, rank - 2), min(rank, 6) + 1):
                    sequence = {suit_start + start + offset for offset in range(3)}
                    if set(own_types).issubset(sequence):
                        forbidden.update(sequence - set(own_types))
            room.setdefault("kuikae_forbidden", {})[seat] = forbidden
    room["message"] = f"{WIND_NAMES[seat]}家が{action.upper()}しました。打牌してください。"


def _kan_options(room, seat):
    if room["kan_count"] >= 4 or not room["wall"]:
        return []
    hand = room["hands"][seat]
    options = []
    for tile_type in sorted({_tile_type(tile) for tile in hand}):
        matching = [tile for tile in hand if _tile_type(tile) == tile_type]
        if len(matching) == 4 and (
            not room["riichi"][seat] or _ankan_preserves_riichi_waits(room, seat, matching)
        ):
            options.append({
                "action": "ankan",
                "tiles": matching,
                "label": f"暗カン {TILE_NAMES[tile_type]}",
            })
    for meld_index, meld in enumerate(room["melds"][seat]):
        if not room["riichi"][seat] and meld["type"] == Meld.PON:
            tile_type = _tile_type(meld["tiles"][0])
            matching = [tile for tile in hand if _tile_type(tile) == tile_type]
            if matching:
                options.append({
                    "action": "kakan",
                    "tiles": [matching[0]],
                    "meldIndex": meld_index,
                    "label": f"加カン {TILE_NAMES[tile_type]}",
                })
    return options


def _complete_kan(room, seat, choice):
    action = choice["action"]
    hand = room["hands"][seat]
    if action == "ankan":
        for tile in choice["tiles"]:
            hand.remove(tile)
        room["melds"][seat].append({
            "type": Meld.KAN,
            "tiles": list(choice["tiles"]),
            "called": None,
            "from": None,
            "open": False,
        })
    else:
        tile_id = choice["tiles"][0]
        hand.remove(tile_id)
        meld = room["melds"][seat][choice["meldIndex"]]
        meld["type"] = Meld.SHOUMINKAN
        meld["tiles"].append(tile_id)
    room["ippatsu"] = [False] * 4
    room["pending"] = None
    room["current_discard"] = None
    room["kuikae_forbidden"] = {}
    _draw(room, seat, replacement=True, rinshan=True)
    room["message"] = f"{WIND_NAMES[seat]}家がカンしました。嶺上牌をツモりました。"


def _finish_win(room, winners, loser, results, method):
    for winner in winners:
        result = results[winner]
        cost = result.cost
        if loser is None:
            for payer in range(4):
                if payer == winner:
                    continue
                payment = cost["main"] if room["dealer"] == winner or payer == room["dealer"] else cost["additional"]
                payment += cost["main_bonus"] if room["dealer"] == winner or payer == room["dealer"] else cost["additional_bonus"]
                room["points"][payer] -= payment
                room["points"][winner] += payment
        else:
            payment = cost["main"] + cost["main_bonus"]
            room["points"][loser] -= payment
            room["points"][winner] += payment
        room["points"][winner] += cost["kyoutaku_bonus"]
    if room["riichi_sticks"] and winners:
        nearest = min(winners, key=lambda seat: (seat - (loser if loser is not None else seat)) % 4)
        room["points"][nearest] += room["riichi_sticks"] * 1000
        room["riichi_sticks"] = 0
    dealer_won = room["dealer"] in winners
    _end_round(room, {
        "type": method,
        "winners": winners,
        "loser": loser,
        "scores": {
            str(seat): {
                "han": results[seat].han,
                "fu": results[seat].fu,
                "yaku": [yaku.name for yaku in results[seat].yaku],
                "points": results[seat].cost["total"],
            }
            for seat in winners
        },
        "repeat_dealer": dealer_won,
        "tenpai": [],
    }, f"{'・'.join(WIND_NAMES[seat] + '家' for seat in winners)}の{method}。")


def _finish_draw(room, message):
    tenpai = [
        seat for seat in range(4)
        if _is_tenpai(room["hands"][seat])
    ]
    if tenpai and len(tenpai) < 4:
        payment = 3000 // len(tenpai)
        loss = 3000 // (4 - len(tenpai))
        for seat in range(4):
            room["points"][seat] += payment if seat in tenpai else -loss
    _end_round(room, {
        "type": "draw",
        "winners": [],
        "loser": None,
        "scores": {},
        "repeat_dealer": room["dealer"] in tenpai,
        "tenpai": tenpai,
    }, message + (" テンパイ: " + "、".join(WIND_NAMES[seat] + "家" for seat in tenpai) if tenpai else " 全員ノーテンです。"))


def _end_round(room, result, message):
    room["phase"] = "ended"
    room["pending"] = None
    room["current_discard"] = None
    room["last_result"] = result
    if room["settings"]["tobi"] and any(points < 0 for points in room["points"]):
        room["match_over"] = True
        result["matchOver"] = True
        message += " 飛び終了です。"
    room["message"] = message


def _public_state(code, room, seat):
    phase = room.get("phase", "waiting")
    waiting = phase in (None, "waiting")
    own_hand = room.get("hands", [[], [], [], []])[seat]
    reaction_options = []
    if room.get("pending") and seat in room["pending"]["options"] and room["pending"]["responses"].get(seat) is None:
        reaction_options = room["pending"]["options"][seat]

    legal_discards = list(own_hand) if room.get("phase") == "turn" and room.get("turn_seat") == seat else []
    if room.get("riichi", [False] * 4)[seat] and room.get("last_draw") is not None:
        legal_discards = [room["last_draw"]] if room.get("turn_seat") == seat else []
    riichi_discards = []
    if legal_discards and not room.get("riichi", [False] * 4)[seat] and not room.get("melds", [[], [], [], []])[seat] and room["points"][seat] >= 1000 and len(room.get("wall", [])) >= 4:
        for tile in legal_discards:
            remaining = list(own_hand)
            remaining.remove(tile)
            if _is_tenpai(remaining):
                riichi_discards.append(tile)

    handovers = room.get("handovers", {})
    away_flags = room.get("away", [False] * 4)
    players = []
    for player_seat, token in enumerate(room["players"]):
        players.append({
            "seat": player_seat,
            "wind": WIND_NAMES[(player_seat - room["dealer"]) % 4],
            "joined": token is not None,
            "points": room["points"][player_seat],
            "riichi": room.get("riichi", [False] * 4)[player_seat],
            "handCount": len(room.get("hands", [[], [], [], []])[player_seat]),
            "away": bool(away_flags[player_seat]),
            "handoverPending": player_seat in handovers,
            "melds": [
                {
                    "type": meld["type"],
                    "tiles": [_tile_data(tile) for tile in meld["tiles"]],
                    "called": meld["called"],
                    "from": meld["from"],
                }
                for meld in room.get("melds", [[], [], [], []])[player_seat]
            ],
            "river": [
                {**_tile_data(discard["tile"]), "tsumogiri": discard["tsumogiri"], "riichi": discard["riichi"]}
                for discard in room.get("rivers", [[], [], [], []])[player_seat]
            ],
        })
    return {
        "room": code,
        "seat": seat,
        "players": players,
        "settings": room["settings"],
        "phase": phase,
        "waiting": waiting,
        "message": room.get("message", "4人の参加を待っています。"),
        "turnSeat": room.get("turn_seat"),
        "hand": [_tile_data(tile) for tile in own_hand],
        "legalDiscards": legal_discards,
        "riichiDiscards": riichi_discards,
        "canTsumo": bool(
            room.get("phase") == "turn"
            and room.get("turn_seat") == seat
            and room.get("last_draw") is not None
            and _score_hand(room, seat, room["last_draw"], True) is not None
        ),
        "reactionOptions": reaction_options,
        "kanOptions": _kan_options(room, seat) if room.get("phase") == "turn" and room.get("turn_seat") == seat and room.get("last_draw") is not None else [],
        "doraIndicators": [_tile_data(tile) for tile in room.get("dora_indicators", [])],
        "wallCount": len(room.get("wall", [])),
        "roundWind": WIND_NAMES[min(room["round_wind"], 1)],
        "handNumber": room["hand_number"],
        "dealer": room["dealer"],
        "honba": room["honba"],
        "riichiSticks": room["riichi_sticks"],
        "currentDiscard": (
            {**_tile_data(room["current_discard"]["tile"]), "seat": room["current_discard"]["seat"]}
            if room.get("current_discard") else None
        ),
        "result": room.get("last_result"),
        "matchOver": room["match_over"],
        "canSave": _compute_next_hand(room) is not None,
        "chat": list(room.get("chat", ())),
    }
