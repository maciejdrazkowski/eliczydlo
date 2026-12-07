"""Kalendarz publikacji przepisowych (`uslugi.monitoring`): braki liczone z
rejestru reguł po dacie granicznej okna, potwierdzenie przeglądu i wpięcie
pozycji w skrzynkę pracy.

Daty dobrane do stanu rejestru: minimalne wynagrodzenie zna się na 2027 r.
(od 01.01.2027 do 31.12.2027), składka zdrowotna na 2027 r. (od 01.02.2027
do 31.01.2028), limit odliczenia na 2027 r. (od 01.01.2027 do 31.12.2027).
Testy, które dotyczą braku na 2028 r., podstawiają rejestr fixturą
`rejestr_do_konca_2027`: prawdziwy rejestr dostanie kiedyś wartości na 2028 r.
i test zmieniłby wynik bez zmiany kodu. Test grudnia 2026 czyta rejestr
prawdziwy, bo sprawdza właśnie to, co program ma w rejestrze dziś."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.transakcja import aktywna
from eliczydlo.uslugi import monitoring, skrzynka
from tests.conftest import kontekst_testowy
from tests.test_uslugi_skrzynka import cfg, conn  # noqa: F401 — fikstury `cfg`, `conn`

ROZPORZADZENIE_2027 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"
ROZPORZADZENIE_2028 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2028"
OBWIESZCZENIE_2027 = "monitoring:obwieszczenie-kwota-zdrowotna:2027"


def _kontekst():
    return kontekst_testowy("potwierdzenie przeglądu kalendarza")


def _brak(braki, identyfikator):
    """Dokładnie jedna pozycja braku o tym identyfikatorze."""
    (brak,) = [b for b in braki if b.identyfikator == identyfikator]
    return brak


def test_grudzien_2026_rejestr_zna_2027_wiec_nic_nie_czeka(conn):
    """7 grudnia 2026 okna trwają albo już minęły, a rejestr zna wartości na
    2027 r.: kalendarz nie zgłasza braku i wszystkie publikacje są „ok"."""
    dzien = date(2026, 12, 7)

    assert monitoring.braki(conn, dzisiaj=dzien) == ()
    assert {s.stan for s in monitoring.stan_kalendarza(conn, dzisiaj=dzien)} == {"ok"}


def test_granica_okna_15_wrzesnia_jest_wlaczna(conn, rejestr_do_konca_2027):
    """15.09.2027 rozporządzenie na 2027 r. jeszcze nie zgłasza braku (rejestr
    zna 2027 r.); 16.09.2027 okno minęło, a rejestr nie zna 2028 r., więc
    pozycja się pojawia."""
    rejestr_do_konca_2027()

    assert monitoring.braki(conn, dzisiaj=date(2027, 9, 15)) == ()

    brak = _brak(monitoring.braki(conn, dzisiaj=date(2027, 9, 16)), ROZPORZADZENIE_2027)

    assert brak.rok_graniczny == 2027
    assert brak.termin_odmowy == date(2028, 1, 1)
    assert "od 01.01.2028" in monitoring.zdanie_braku(brak)
    assert "art. 2 ust. 5" in monitoring.zdanie_braku(brak)


def test_granica_obwieszczenia_31_grudnia(conn, rejestr_do_konca_2027):
    """Obwieszczenie na rok następny: 31.12 okno jeszcze trwa, a od 1.01
    rejestr nie zna wartości na 2028 r., więc pozycja się pojawia."""
    rejestr_do_konca_2027()

    assert OBWIESZCZENIE_2027 not in {b.identyfikator for b in monitoring.braki(conn, dzisiaj=date(2027, 12, 31))}

    brak = _brak(monitoring.braki(conn, dzisiaj=date(2028, 1, 1)), OBWIESZCZENIE_2027)

    assert brak.termin_odmowy == date(2028, 1, 1)


def test_kazdy_klucz_ma_wlasny_dzien_odmowy(conn, rejestr_do_konca_2027):
    """Każdy klucz publikacji sprawdzany jest w swój dzień odmowy. Minimalne
    wynagrodzenie zna się do 15.01.2028 (test skraca regułę), więc w dniu 1.01
    jest znane i nie wchodzi na listę. Podstawa i minimum składki zdrowotnej
    znają się do 31.01.2028, więc 1.02 wypadają i wchodzą na listę. Gdyby
    znajomość sprawdzano jednego dnia dla wszystkich kluczy, lista gubiłaby
    albo dokładała klucze."""
    rejestr_do_konca_2027(minimalne_do=date(2028, 1, 15))

    brak = _brak(monitoring.braki(conn, dzisiaj=date(2027, 9, 16)), ROZPORZADZENIE_2027)

    assert {k.klucz: k.odmowa for k in brak.brakujace} == {
        "podstawa_minimalna_skladki_zdrowotnej": date(2028, 2, 1),
        "skladka_zdrowotna_minimum": date(2028, 2, 1),
    }


def test_potwierdzenie_zamyka_pozycje_i_zostawia_slad_w_dzienniku(conn, rejestr_do_konca_2027):
    rejestr_do_konca_2027()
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


def test_drugie_potwierdzenie_i_rok_bez_okna_odmawiaja(conn, rejestr_do_konca_2027):
    rejestr_do_konca_2027()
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


def test_potwierdzenie_roku_znanego_rejestrowi_odmawia(conn):
    """Obwieszczenie za 2026 r. w grudniu 2026 r. jest w stanie „ok": rejestr
    zna wartość na 2026 r. Taki rok nie jest pozycją skrzynki, więc jego
    potwierdzenie odmawia i nie zostawia ani wiersza, ani śladu w dzienniku."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        monitoring.potwierdz(
            conn,
            "monitoring:obwieszczenie-kwota-zdrowotna:2025",
            dzisiaj=date(2026, 12, 7),
            kontekst=_kontekst(),
        )

    assert blad.value.kod == "monitoring.pozycja_nieaktualna"
    assert conn.execute("SELECT count(*) FROM monitoring_potwierdzenia").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?",
            (monitoring.OPERACJA_POTWIERDZENIA,),
        ).fetchone()[0]
        == 0
    )


def test_stan_liczy_sie_w_transakcji_zapisu(conn, monkeypatch, rejestr_do_konca_2027):
    """Stan kalendarza liczony jest wewnątrz transakcji zapisu. Odczyt przed
    `BEGIN IMMEDIATE` pozwalał równoległemu potwierdzeniu wyprzedzić INSERT,
    a wtedy odmowa domenowa zamieniała się w `IntegrityError`."""
    rejestr_do_konca_2027()
    oryginalny = monitoring.stan_kalendarza
    w_transakcji: list[bool] = []

    def sprawdzajacy(conn_, *, dzisiaj):
        w_transakcji.append(aktywna(conn_))
        return oryginalny(conn_, dzisiaj=dzisiaj)

    monkeypatch.setattr(monitoring, "stan_kalendarza", sprawdzajacy)

    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=date(2027, 9, 16), kontekst=_kontekst())

    assert w_transakcji == [True]


def test_potwierdzenie_nie_usypia_roku_nastepnego(conn, rejestr_do_konca_2027):
    """Potwierdzenie roku 2027 nie ucisza tego samego rozporządzenia na 2028 r.:
    kolejny rok ma własny identyfikator i wraca jako brak."""
    rejestr_do_konca_2027()
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=date(2027, 9, 16), kontekst=_kontekst())

    identyfikatory = {b.identyfikator for b in monitoring.braki(conn, dzisiaj=date(2028, 9, 16))}

    assert ROZPORZADZENIE_2028 in identyfikatory
    assert ROZPORZADZENIE_2027 not in identyfikatory


def test_skrzynka_pokazuje_pozycje_kalendarza_z_terminem_odmowy(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)

    pozycje = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje
    (pozycja,) = [p for p in pozycje if p.identyfikator == ROZPORZADZENIE_2027]

    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin == date(2028, 1, 1)
    assert pozycja.cel_nawigacji == ""


def test_potwierdzona_pozycja_znika_ze_skrzynki(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    rejestr_do_konca_2027()
    dzien = date(2027, 9, 16)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=dzien, kontekst=_kontekst())

    skrzynka_dzis = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien)

    assert ROZPORZADZENIE_2027 not in {p.identyfikator for p in skrzynka_dzis.pozycje}
    assert all(nazwa != "Kalendarz publikacji" for nazwa, _ in skrzynka_dzis.bledy_zrodel)


def test_potwierdzenie_kalendarza_nie_zdejmuje_stawek_nastepnego_roku(conn, cfg, rejestr_do_konca_2027):  # noqa: F811
    """Dwa alarmy o tej samej dziurze to dwa zdarzenia: kalendarz pilnuje
    publikacji, karta roku pilnuje stawek. Przejrzenie publikacji nie zdejmuje
    karty roku 2028, bo program dalej nie zna stawek na ten rok."""
    rejestr_do_konca_2027()
    dzien = date(2027, 12, 15)
    monitoring.potwierdz(conn, ROZPORZADZENIE_2027, dzisiaj=dzien, kontekst=_kontekst())

    identyfikatory = {p.identyfikator for p in skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien).pozycje}

    assert ROZPORZADZENIE_2027 not in identyfikatory
    assert "stawki:2028" in identyfikatory
