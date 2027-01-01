"""Trade back: after each queued trade, return the Pokemon the console sent in the next trade so
trade evolutions happen on the console. Returned records are the console's bytes, unchanged."""
import threading

from pokeldn import panel

CARD = "trade-back"
CARD_TITLE = "Send it back"
CARD_LINE = "Trade again on the console: offer any Pokemon, and the one you just sent comes back."


def add_arguments(ap):
    ap.add_argument("--trade-back", action="store_true",
                    help="after each trade, trade again and offer the Pokemon the console just sent, "
                         "so a Pokemon that evolves by trade evolves on the console")


def check(ap, args, offer_flag, *flags):
    if not getattr(args, "trade_back", False):
        return
    for flag in flags:
        if getattr(args, flag.lstrip("-").replace("-", "_"), None):
            ap.error(f"--trade-back cannot be combined with {flag}")
    if not getattr(args, offer_flag.lstrip("-").replace("-", "_"), None):
        ap.error(f"--trade-back needs {offer_flag} for the first trade")


class Rounds:
    """What each trade of one seat offers: queued offer, the console's record back, and so on."""

    def __init__(self, offers, log=print):
        self.offers = [bytes(o) for o in offers]
        self.log = log
        self.round = 0
        self.back = None

    @property
    def finished(self):
        return self.round >= 2 * len(self.offers)

    @property
    def returning(self):
        return self.round % 2 == 1 and self.back is not None

    def current(self):
        if self.returning:
            return self.back
        if not self.offers:
            return None
        return self.offers[min(self.round // 2, len(self.offers) - 1)]

    def done(self, received):
        if self.round % 2 == 0:
            self.back = bytes(received) if received is not None else None
            if self.back is None:
                self.log("[trade-back] the console's Pokemon was not kept: the next trade offers the queue")
                self.round += 1
        else:
            self.back = None
        self.round += 1
        if self.returning:
            self.log(f"[trade-back] trade {self.round + 1} returns the console's Pokemon")
            panel.show(CARD, CARD_TITLE, [CARD_LINE])
        else:
            panel.clear(CARD)


class Offer:
    def __init__(self):
        self.offer = None
        self.accepted = True
        self.withdrawn = 0
        self.done = False
        self.refused = ""
        self.shared = {}


class TradeBack:
    """The stand-in partner for native hosts; `done()` advances to the returning round."""

    state = "paired"
    paired = True
    validate = None

    def __init__(self, game, offers, log=print):
        self.game = game
        self.log = log
        self.rounds = Rounds(offers, log=log)
        if not self.rounds.offers:
            raise ValueError("--trade-back needs an offer for the first trade")
        self.lock = threading.Lock()
        self.theirs_now = self._next()
        self.last = None
        log("[trade-back] each trade is followed by one returning the console's Pokemon")

    def _next(self):
        up = Offer()
        up.offer = self.rounds.current()
        return up

    def theirs(self):
        with self.lock:
            return self.theirs_now

    def offer(self, body):
        with self.lock:
            self.last = bytes(body)

    def withdraw(self):
        pass

    def accept(self):
        pass

    def unaccept(self):
        pass

    def share(self, key, data):
        pass

    def refuse(self, reason):
        self.log(f"[trade-back] refused: {reason}")

    def tick(self):
        pass

    def done(self):
        with self.lock:
            self.rounds.done(self.last)
            self.last = None
            self.theirs_now = self._next()

    def close(self, reason="closed"):
        pass
