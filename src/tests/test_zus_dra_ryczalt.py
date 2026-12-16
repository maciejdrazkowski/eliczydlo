"""Składka zdrowotna ryczałtu w DRA płatnika (`uslugi.zus._zdrowotna_wlasciciela`): kwota
z ewidencji przychodów (art. 81 ust. 2f ustawy o świadczeniach), nie z dochodu.

Ręcznie: przychód narastająco 10 000 zł do progu niskiego, czyli 60 % przeciętnego
wynagrodzenia z IV kwartału 2025 r. 9 228,64 zł (obwieszczenie GUS, M.P. 2026 poz. 117):
podstawa 9 228,64 × 60 % = 5 537,184, po zaokrągleniu 5 537,18 zł; składka 5 537,18 × 9 % =
498,3462, po zaokrągleniu 498,35 zł (art. 79 ust. 1). Ta sama kwota jest w planie kroku K2.18.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.uslugi import zus as uslugi_zus
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze


def test_skladka_ryczaltu_w_dra_liczy_sie_z_ewidencji(tmp_path):
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        # Tryb składek społecznych nie dotyczy zdrowotnej ryczałtu, więc przekazujemy None.
        wynik, podstawa = uslugi_zus._zdrowotna_wlasciciela(conn, "2026-03", None, Decimal("3499.50"))
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    assert wynik.dochod_podstawy == Decimal("5537.18")
    assert wynik.stopa == Decimal("0.09")
    assert wynik.skladka == Decimal("498.35")


def test_skladka_ryczaltu_w_dra_przy_braku_przychodu_jest_minimalna_podstawa_zero(tmp_path):
    # Próg niski (60 %) obejmuje także zero przychodów narastająco, więc bez wpisów podstawa
    # to te same 60 % przeciętnego wynagrodzenia.
    _cfg, conn = _zbuduj_baze(tmp_path)
    try:
        wynik, podstawa = uslugi_zus._zdrowotna_wlasciciela(conn, "2026-03", None, Decimal("3499.50"))
    finally:
        conn.close()
    assert wynik.forma == "ryczalt"
    assert podstawa == Decimal("5537.18")
    assert wynik.skladka == Decimal("498.35")
