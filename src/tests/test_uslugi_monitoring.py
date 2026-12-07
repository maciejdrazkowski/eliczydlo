"""Kalendarz publikacji przepisowych (`uslugi.monitoring`): braki liczone z
rejestru reguł po dacie granicznej okna, potwierdzenie przeglądu i wpięcie
pozycji w skrzynkę pracy.

Daty dobrane do stanu rejestru: minimalne wynagrodzenie zna się na 2027 r.
(od 01.01.2027 do 31.12.2027), składka zdrowotna na 2027 r. (od 01.02.2027
do 31.01.2028), limit odliczenia na 2027 r. (od 01.01.2027 do 31.12.2027).
Rok 2028 rejestr nie zna, więc każda z tych wartości po swoim końcu daje brak."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import monitoring, skrzynka
from tests.conftest import kontekst_testowy
from tests.test_uslugi_skrzynka import cfg, conn  # noqa: F401 — fikstury `cfg`, `conn`

ROZPORZADZENIE_2027 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"
ROZPORZADZENIE_2028 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2028"


def _kontekst():
    return kontekst_testowy("potwierdzenie przeglądu kalendarza")


def test_grudzien_2026_rejestr_zna_2027_wiec_nic_nie_czeka(conn):
    """7 grudnia 2026 okna trwają albo już minęły, a rejestr zna wartości na
    2027 r.: kalendarz nie zgłasza braku i wszystkie publikacje są „ok"."""
    dzien = date(2026, 12, 7)

    assert monitoring.braki(conn, dzisiaj=dzien) == ()
    assert {s.stan for s in monitoring.stan_kalendarza(conn, dzisiaj=dzien)} == {"ok"}


def test_granica_okna_15_wrzesnia_jest_wlaczna(conn):
    """15.09.2027 okno rozporządzenia o minimalnym wynagrodzeniu jeszcze trwa;
    16.09.2027 minęło, a rejestr nie zna 2028 r., więc pozycja się pojawia."""
    assert monitoring.braki(conn, dzisiaj=date(2027, 9, 15)) == ()

    (brak,) = [
        b
        for b in monitoring.braki(conn, dzisiaj=date(2027, 9, 16))
        if b.identyfikator == ROZPORZADZENIE_2027
    ]

    assert brak.rok_graniczny == 2027
    assert brak.termin_odmowy == date(2028, 1, 1)
    assert "od 01.01.2028" in monitoring.zdanie_braku(brak)
    assert "art. 2 ust. 5" in monitoring.zdanie_braku(brak)


def test_kazdy_klucz_ma_wlasny_dzien_odmowy(conn):
    """Pozycja wymienia wszystkie klucze publikacji bez wartości, każdy z
    własnym dniem odmowy (minimalne wynagrodzenie od 01.01, podstawa składki
    od 01.02 roku następnego)."""
    (brak,) = [
        b
        for b in monitoring.braki(conn, dzisiaj=date(2027, 9, 16))
        if b.identyfikator == ROZPORZADZENIE_2027
    ]

    odmowy = {k.klucz: k.odmowa for k in brak.brakujace}

    assert odmowy == {
        "minimalne_wynagrodzenie": date(2028, 1, 1),
        "podstawa_minimalna_skladki_zdrowotnej": date(2028, 2, 1),
        "skladka_zdrowotna_minimum": date(2028, 2, 1),
    }


def test_potwierdzenie_zamyka_pozycje_i_zostawia_slad_w_dzienniku(conn):
    dzien = date(2027, 9, 16)

    wiersz_id = monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=dzien, kontekst=_kontekst())

    assert ROZPORZADZENIE_2027 not in {b.identyfikator for b in monitoring.braki(conn, dzisiaj=dzien)}
    stan = {s.identyfikator: s for s in monitoring.stan_kalendarza(conn, dzisiaj=dzien)}
    assert stan[ROZPORZADZENIE_2027].stan == "potwierdzony"
    wpisy = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen WHERE operacja = ?",
        (monitoring.OPERACJA_POTWIERDZENIA,),
    ).fetchall()
    assert [w[0] for w in wpisy] == [wiersz_id]


def test_drugie_potwierdzenie_i_rok_bez_okna_odmawiaja(conn):
    dzien = date(2027, 9, 16)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=dzien, kontekst=_kontekst())

    with pytest.raises(NieprawidloweDaneError) as blad:
        monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=dzien, kontekst=_kontekst())
    assert blad.value.kod == "monitoring.pozycja_nieaktualna"

    with pytest.raises(NieprawidloweDaneError):
        monitoring.potwierdz(
            conn,
            "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2016",
            dzisiaj=dzien,
            kontekst=_kontekst(),
        )


def test_potwierdzenie_nie_usypia_roku_nastepnego(conn):
    """Potwierdzenie roku 2027 nie ucisza tego samego rozporządzenia na 2028 r.:
    kolejny rok ma własny identyfikator i wraca jako brak."""
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=date(2027, 9, 16), kontekst=_kontekst())

    identyfikatory = {b.identyfikator for b in monitoring.braki(conn, dzisiaj=date(2028, 9, 16))}

    assert ROZPORZADZENIE_2028 in identyfikatory
    assert ROZPORZADZENIE_2027 not in identyfikatory


def test_skrzynka_pokazuje_pozycje_kalendarza_z_terminem_odmowy(conn, cfg):  # noqa: F811
    dzien = date(2027, 9, 16)

    pozycje = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje
    (pozycja,) = [p for p in pozycje if p.identyfikator == ROZPORZADZENIE_2027]

    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin == date(2028, 1, 1)
    assert pozycja.cel_nawigacji == ""


def test_potwierdzona_pozycja_znika_ze_skrzynki(conn, cfg):  # noqa: F811
    dzien = date(2027, 9, 16)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=dzien, kontekst=_kontekst())

    skrzynka_dzis = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien)

    assert ROZPORZADZENIE_2027 not in {p.identyfikator for p in skrzynka_dzis.pozycje}
    assert all(nazwa != "Kalendarz publikacji" for nazwa, _ in skrzynka_dzis.bledy_zrodel)
