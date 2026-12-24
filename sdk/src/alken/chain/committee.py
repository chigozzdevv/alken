"""Public validator enrollment for the two consecutive subnet 713 campaigns."""

from alken.rounds import get

from .evidence import Pending

TESTNET = "8f9cf856bf558a14440e75569c9e58594757048d7b3a84b5d25f6bd978263105"
SUBNET = (TESTNET, 713, 8654677)
ENROLLED = (
    "5C4pLHCh6ubEkxurH6TdPRQLnThAtg3Rpsb2bUjHA7WBz2i8",
    "5GpkBw4cMRDL2aUWFUPiCECPjUfiP132acCyxmARC2KU8tm3",
)
FIRST_SEED = get("2026-12-21/real-time-2").seed_at.timestamp()
LAST_SEED = get("2027-01-12/real-time-2").seed_at.timestamp()


def participants(network, seed_at, permits, members):
    if network != SUBNET or not FIRST_SEED <= seed_at <= LAST_SEED:
        return permits, members
    if not set(ENROLLED).issubset(permits):
        raise Pending("Both enrolled validators must hold permits at the seed")
    return ENROLLED, tuple(key for key in members if key not in ENROLLED)
