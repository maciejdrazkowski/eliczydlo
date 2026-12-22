"""Okres zasiłkowy i podstawa kontynuowanej niezdolności idą przez umowy tej samej osoby.

Art. 9 ust. 4 ustawy zasiłkowej (wejście w życie 1.01.2027): niezależnie od liczby tytułów ubezpieczenia chorobowego
ustala się jeden okres zasiłkowy, więc niezdolności z umowy poprzedniej wchodzą do limitu 182 dni nowej. Program
liczy okres po osobie także przed tą datą (art. 9 ust. 1-2). Podstawa nie jest ustalana na nowo, gdy przerwy nie ma
(art. 43), więc nowa umowa bez przerwy przejmuje podstawę poprzedniej.

Dane fikcyjne. Ręcznie: poprzednia umowa do 31.12.2026 ma zasiłek 313 za 11.2026 (30 dni) i 12.2026 (31 dni), razem
61 dni. Nowa umowa od 1.01.2027: 31 + 28 + 31 + 30 = 120 dni do końca kwietnia, łącznie 181 dni, a maj (31 dni) daje
212 dni, więc odmowa. Bez przeliczenia tej samej sumy na jedną umowę program przyjąłby cały maj.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.place import zasilki as place_zasilki
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import oznacz_podmiot
from tests.test_place_lista import _cfg, _historia_12, _stopa, _umowa
from tests.test_zus_kedu_platnika import _zasilek


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zasilek_313(cfg, conn, kontekst, umowa_id: int, miesiac: str, od: str, do: str) -> None:
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_id,
            miesiac_naleznosci=miesiac,
            okres_od_tekst=od,
            okres_do_tekst=do,
        ),
    )


def test_okres_zasilkowy_od_2027_liczy_niezdolnosci_z_poprzedniej_umowy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    poprzednia = _umowa(cfg, conn, kontekst, od="2025-01-01", do="2026-12-31")
    _historia_12(cfg, conn, kontekst, poprzednia)
    nowa = _umowa(cfg, conn, kontekst, od="2027-01-01")
    _zasilek_313(cfg, conn, kontekst, poprzednia, "2026-11", "2026-11-01", "2026-11-30")
    _zasilek_313(cfg, conn, kontekst, poprzednia, "2026-12", "2026-12-01", "2026-12-31")
    for miesiac, od, do in (
        ("2027-01", "2027-01-01", "2027-01-31"),
        ("2027-02", "2027-02-01", "2027-02-28"),
        ("2027-03", "2027-03-01", "2027-03-31"),
        ("2027-04", "2027-04-01", "2027-04-30"),
    ):
        _zasilek_313(cfg, conn, kontekst, nowa, miesiac, od, do)

    with pytest.raises(NieprawidloweDaneError, match="miałby 212 dni") as blad:
        _zasilek_313(cfg, conn, kontekst, nowa, "2027-05", "2027-05-01", "2027-05-31")
    assert blad.value.kod == "place.okres_zasilkowy"
    assert conn.execute(
        "SELECT COUNT(*) FROM nieobecnosc_zus_rsa WHERE umowa_placowa_id = ?", (nowa,)
    ).fetchone()[0] == 4


def test_podstawa_nowej_umowy_bez_przerwy_przejmuje_podstawe_poprzedniej(tmp_path, conn, kontekst, monkeypatch):
    # Art. 43: bez przerwy podstawy nie ustala się na nowo, więc styczeń 2027 na nowej umowie ma podstawę
    # grudnia 2026 z poprzedniej (kwota z zapisanego wpisu, nie z 12 miesięcy nowej umowy, których nie ma).
    # Podstawa zapisuje się tylko przy zasiłku wypłacanym przez płatnika (art. 61 ust. 1: powyżej 20 ubezpieczonych).
    # Scena ma jedną osobę, więc bez wymuszenia ZUS wypłaca, podstawy nie ma i nie ma czego przejąć. Wymuszamy płatnika
    # tak jak test_place_zwolnienie_mlodych.py.
    monkeypatch.setattr(place_zasilki, "platnik_wyplaca_zasilki", lambda liczba, **kwargs: True)
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    poprzednia = _umowa(cfg, conn, kontekst, od="2025-01-01", do="2026-12-31")
    _historia_12(cfg, conn, kontekst, poprzednia)
    nowa = _umowa(cfg, conn, kontekst, od="2027-01-01")
    _zasilek_313(cfg, conn, kontekst, poprzednia, "2026-11", "2026-11-01", "2026-11-30")
    _zasilek_313(cfg, conn, kontekst, poprzednia, "2026-12", "2026-12-01", "2026-12-31")
    _zasilek_313(cfg, conn, kontekst, nowa, "2027-01", "2027-01-01", "2027-01-31")

    podstawa = dict(
        conn.execute(
            "SELECT umowa_placowa_id, podstawa_wymiaru FROM nieobecnosc_zus_rsa WHERE okres_od IN ('2026-12-01', '2027-01-01')"
        ).fetchall()
    )
    assert Decimal(podstawa[nowa]) == Decimal(podstawa[poprzednia])
