"""The trainer of the console's save, as a run learns it."""
import json

PREFIX = "[trainer] "
GBA = ("frlg", "rse")
VERSIONS = {1: "Sapphire", 2: "Ruby", 3: "Emerald", 4: "FireRed", 5: "LeafGreen",
            42: "Let's Go Pikachu", 43: "Let's Go Eevee", 44: "Sword", 45: "Shield", 47: "Legends Arceus",
            48: "Brilliant Diamond", 49: "Shining Pearl", 50: "Scarlet", 51: "Violet", 52: "Legends Z-A"}
GAMES = {"frlg": "FireRed or LeafGreen", "rse": "Ruby, Sapphire or Emerald", "lgpe": "Let's Go",
         "swsh": "Sword or Shield", "pla": "Legends Arceus", "bdsp": "Brilliant Diamond or Shining Pearl",
         "sv": "Scarlet or Violet", "za": "Legends Z-A"}
GAME_VERSIONS = {"lgpe": (42, 43), "swsh": (44, 45), "pla": (47,), "bdsp": (48, 49), "sv": (50, 51), "za": (52,)}

_shown: set = set()


def shown(game: str, tid: int, sid: int) -> tuple[int, int]:
    if game in GBA:
        return tid, sid
    return divmod(sid << 16 | tid, 1_000_000)[::-1]


def show(game: str, fields: dict, source: str) -> None:
    if not fields or not fields.get("ot"):
        return
    message = {"game": game, "source": source, "ot": str(fields["ot"]), "tid": int(fields["tid"]),
               "sid": int(fields["sid"])}
    for key in ("gender", "language", "version"):
        if fields.get(key) is not None:
            message[key] = int(fields[key])
    key = json.dumps(message, sort_keys=True)
    if key in _shown:
        return
    _shown.add(key)
    print(PREFIX + json.dumps(message, ensure_ascii=False), flush=True)


def link_player_fields(lp):
    return {"ot": lp.name, "tid": lp.trainer_id & 0xFFFF, "sid": lp.trainer_id >> 16 & 0xFFFF,
            "gender": lp.gender if lp.gender in (0, 1) else None, "language": lp.language,
            "version": lp.version & 0xFF if lp.version >> 8 == 0x40 else None}


def from_link_player(game: str, lp) -> None:
    fields = link_player_fields(lp)
    if fields["version"] in (1, 2, 3):
        game = "rse"
    show(game, fields, "session")


def own(game: str, f: dict) -> dict | None:
    if game not in GAME_VERSIONS or f.get("egg") or f.get("handler") != 0 or not f.get("ot"):
        return None
    if f.get("version") not in GAME_VERSIONS[game]:
        return None
    return {key: f[key] for key in ("ot", "tid", "sid", "gender", "language", "version")}


def title(message: dict) -> str:
    return VERSIONS.get(message.get("version")) or GAMES.get(message["game"], message["game"])


def read(line: str) -> dict | None:
    if not line.startswith(PREFIX):
        return None
    try:
        message = json.loads(line[len(PREFIX):])
        int(message["tid"]), int(message["sid"]), str(message["ot"]), str(message["game"])
    except (ValueError, KeyError, TypeError):
        return None
    return message
