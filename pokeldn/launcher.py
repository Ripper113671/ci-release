"""Small argument helpers shared by the command-line launchers."""


def add_hold_after_trade_argument(ap, *, host: bool = False):
    """Add --hold-after-trade, the delay before a finished session leaves or closes."""
    what = "close the session" if host else "leave the seat"
    ap.add_argument("--hold-after-trade", type=float, default=None, metavar="SECONDS",
                    help=f"{what} this long after the last queued trade; by default the run keeps it "
                         "until the console leaves or the time limit ends")
