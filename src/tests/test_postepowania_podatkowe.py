"""Rejestr kontroli i postępowań oraz blokada korekty przez art. 81b § 1 pkt 1 Ordynacji.

Oczekiwane daty liczone ręcznie z przepisu: korekta jest zawieszona na czas trwania
kontroli albo postępowania w zakresie, którego dotyczą (§ 1 pkt 1). Po zakończeniu
kontroli prawo wraca (§ 1 pkt 2 lit. a). Po postępowaniu prawo wraca, o ile nie
zakończyła go decyzja określająca zobowiązanie w tym zakresie (§ 1 pkt 2 lit. b).
Korekta złożona w czasie zawieszenia nie wywołuje skutków (§ 2), więc program jej
nie składa.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import postepowania as uslugi_postepowania
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_korekta_uzasadnienie import _zloz_pit36l_2026
from tests.test_korekta_uzasadnienie import jdg  # noqa: F401  (fixtura: konfiguracja JDG i baza)
from tests.test_pit36l_xml import _DZIS, _zbuduj_rok_2026
from tests.test_uslugi_rozliczenie_procesy import _zasiej_podmiot
from tests.conftest import oznacz_podmiot

_WYTWORZONO_MARZEC = datetime(2027, 3, 2, 8, 0, 0)


@pytest.fixture
def podmiot(tmp_path: Path):
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _kontekst() -> Kontekst:
    return kontekst_testowy("rejestr kontroli podatkowej", nip=NIP_TESTOWY)


def _wpisz(conn, **zmiany) -> int:
    dane = {
        "rodzaj": "kontrola",
        "organ": "Urząd Skarbowy testowy",
        "podatek": "VAT",
        "okres_od": "2026-09",
        "okres_do": "2026-09",
        "data_wszczecia": "2027-03-01",
    }
    return uslugi_postepowania.dodaj(conn, _kontekst(), **{**dane, **zmiany})


def _wiersze(conn) -> list[tuple]:
    return conn.execute("SELECT id, rodzaj, data_zakonczenia, decyzja FROM postepowanie_podatkowe").fetchall()


# --- usługa rejestru --------------------------------------------------------


def test_dodaj_zapisuje_wiersz_i_wpis_dziennika(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    assert _wiersze(conn) == [(numer, "kontrola", None, 0)]
    wpisy = [w["operacja"] for w in dziennik.wpisy(conn, uslugi_postepowania.ENCJA)]
    assert wpisy == ["postepowanie_dodane"]


@pytest.mark.parametrize(
    ("zmiana", "kod"),
    [
        ({"rodzaj": "inne"}, "postepowanie.zly_rodzaj"),
        ({"organ": "   "}, "postepowanie.brak_organu"),
        ({"podatek": "akcyza"}, "postepowanie.zly_podatek"),
        ({"okres_od": "2026-13"}, "postepowanie.zly_okres"),
        ({"okres_od": "2026-10"}, "postepowanie.okres_odwrotny"),
        ({"data_wszczecia": "1.03.2027"}, "postepowanie.zla_data"),
    ],
)
def test_zle_dane_odmawiaja_bez_wiersza(podmiot, zmiana, kod):
    _cfg, conn = podmiot
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(conn, **zmiana)
    assert blad.value.kod == kod
    assert _wiersze(conn) == []


def test_zakonczenie_bez_decyzji_zapisuje_date_i_slad(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    uslugi_postepowania.zakoncz(
        conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-04-30", decyzja=False
    )
    assert _wiersze(conn) == [(numer, "kontrola", "2027-04-30", 0)]
    assert [w["operacja"] for w in dziennik.wpisy(conn, uslugi_postepowania.ENCJA)][-1] == "postepowanie_zakonczone"


def test_decyzja_tylko_w_postepowaniu_nie_w_kontroli(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_postepowania.zakoncz(
            conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-04-30", decyzja=True
        )
    assert blad.value.kod == "postepowanie.decyzja_tylko_w_postepowaniu"
    assert _wiersze(conn) == [(numer, "kontrola", None, 0)]


def test_zakonczenie_dwa_razy_i_przed_wszczeciem_odmawia(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    with pytest.raises(NieprawidloweDaneError) as przed:
        uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-02-01", decyzja=False)
    assert przed.value.kod == "postepowanie.zakonczenie_przed_wszczeciem"
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-04-30", decyzja=False)
    with pytest.raises(NieprawidloweDaneError) as drugi:
        uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-05-02", decyzja=False)
    assert drugi.value.kod == "postepowanie.juz_zakonczony"


def test_zakonczenie_nieistniejacego_wpisu_odmawia(podmiot):
    _cfg, conn = podmiot
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=999, data_zakonczenia="2027-04-30", decyzja=False)
    assert blad.value.kod == "postepowanie.brak_wpisu"


# --- blokada korekty (art. 81b § 1 pkt 1 i 2) ------------------------------


def _blokada(conn, *, podatek="VAT", okres_od="2026-09", okres_do="2026-09", dzien):
    return podatki_postepowania.blokada_korekty(
        conn, podatek=podatek, okres_od=okres_od, okres_do=okres_do, na_dzien=dzien
    )


def test_bez_wpisu_nic_nie_blokuje(podmiot):
    _cfg, conn = podmiot
    assert _blokada(conn, dzien=datetime(2027, 3, 2).date()) is None


def test_kontrola_vat_09_2026_od_1_03_2027_bez_konca(podmiot):
    """Kontrola VAT za 09.2026 od 1.03.2027, bez końca: korekta 09.2026 blokowana, 10.2026 nie."""
    _cfg, conn = podmiot
    _wpisz(conn)
    assert _blokada(conn, dzien=date(2027, 2, 28)) is None  # przed wszczęciem
    assert _blokada(conn, dzien=date(2027, 3, 2)) is not None  # korekta 09.2026
    assert _blokada(conn, okres_od="2026-10", okres_do="2026-10", dzien=date(2027, 3, 2)) is None
    assert _blokada(conn, podatek="PIT", dzien=date(2027, 3, 2)) is None


def test_po_zakonczeniu_kontroli_korekta_wraca(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-04-30", decyzja=False)
    assert _blokada(conn, dzien=date(2027, 4, 29)) is not None
    assert _blokada(conn, dzien=date(2027, 4, 30)) is None
    assert _blokada(conn, dzien=date(2027, 5, 2)) is None


def test_postepowanie_zakonczone_decyzja_blokuje_na_stale_w_zakresie(podmiot):
    """§ 1 pkt 2 lit. b: po postępowaniu prawo wraca tylko poza zakresem decyzji."""
    _cfg, conn = podmiot
    numer = _wpisz(conn, rodzaj="postepowanie")
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=True)
    wpis = _blokada(conn, dzien=date(2027, 8, 1))
    assert wpis is not None and wpis.decyzja is True
    assert _blokada(conn, okres_od="2026-10", okres_do="2026-10", dzien=date(2027, 8, 1)) is None


def test_postepowanie_bez_decyzji_zakonczone_nie_blokuje(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn, rodzaj="postepowanie")
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=False)
    assert _blokada(conn, dzien=date(2027, 8, 1)) is None


def test_korekta_kwartalna_v7k_przecina_kwartal_wpisu(podmiot):
    """Kwartalny JPK za 09.2026 obejmuje 07 do 09.2026, więc wpis miesięczny za 08.2026 go blokuje."""
    _cfg, conn = podmiot
    _wpisz(conn, okres_od="2026-08", okres_do="2026-08")
    od, do = podatki_postepowania.okres_kwartalu("2026-09")
    assert (od, do) == ("2026-07", "2026-09")
    with pytest.raises(PodatkiError) as blad:
        podatki_postepowania.sprawdz_korekty(
            conn, deklaracja="JPK_V7K", okres_od=od, okres_do=do, cel_zlozenia=2, na_dzien=date(2027, 3, 2)
        )
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"


def test_pit36l_za_rok_objety_wpisem_odmawia_korekty(podmiot):
    _cfg, conn = podmiot
    _wpisz(conn, podatek="PIT", okres_od="2026-01", okres_do="2026-12")
    with pytest.raises(PodatkiError):
        podatki_postepowania.sprawdz_korekty(
            conn, deklaracja="PIT-36L", okres_od="2026-01", okres_do="2026-12", cel_zlozenia=2, na_dzien=date(2027, 3, 2)
        )


def test_zlozenie_pierwotne_nie_podlega_blokadzie(podmiot):
    _cfg, conn = podmiot
    _wpisz(conn)
    podatki_postepowania.sprawdz_korekty(
        conn, deklaracja="JPK_V7M", okres_od="2026-09", okres_do="2026-09", cel_zlozenia=1, na_dzien=date(2027, 3, 2)
    )


# --- generator JPK: ta sama blokada na wyjściu do pliku -------------------


def _dane_okresu(monkeypatch, okres: str) -> None:
    """Dane okresu bez sprzedaży i zakupu, CelZlozenia 2: odmowa ma przyjść przed plikiem."""
    dane = jpk_dane.DaneOkresuJPK(
        okres=okres,
        sprzedaz=(),
        zakup=(),
        p_39_nadwyzka_z_poprzedniej=Decimal("0"),
        cel_zlozenia=2,
    )
    monkeypatch.setattr(jpk_dane, "zbierz", lambda conn, okres, korekty=None, zwrot_termin=None: dane)


def test_jpk_v7m_korekta_09_2026_odmowa_10_2026_przechodzi_po_zakonczeniu(jdg, monkeypatch):
    """Korekta JPK 09.2026 z 2.03.2027 jest odmawiana, korekta 10.2026 przechodzi,
    a po zakończeniu kontroli 30.04.2027 korekta 09.2026 przechodzi."""
    cfg, conn = jdg
    # Stan bazy wpisany wprost: fixtura `jdg` nie zapisuje podmiotu, a usługa tego wymaga.
    conn.execute(
        "INSERT INTO postepowanie_podatkowe (rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia) "
        "VALUES ('kontrola', 'Urząd Skarbowy testowy', 'VAT', '2026-09', '2026-09', '2027-03-01')"
    )
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"

    _dane_okresu(monkeypatch, "2026-09")
    with pytest.raises(PodatkiError) as odmowa:
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
        v7m.generuj(
            conn, cfg, "2026-09", uzasadnienie="Pomyłka w poz. 47", data_wytworzenia=_WYTWORZONO_MARZEC
        )
    assert odmowa.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert not (katalog / "JPK_V7M_2026-09_korekta.xml").exists()

    _dane_okresu(monkeypatch, "2026-10")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    v7m.generuj(conn, cfg, "2026-10", uzasadnienie="Pomyłka w poz. 47", data_wytworzenia=_WYTWORZONO_MARZEC)
    assert (katalog / "JPK_V7M_2026-10_korekta.xml").exists()

    conn.execute("UPDATE postepowanie_podatkowe SET data_zakonczenia = '2027-04-30'")
    _dane_okresu(monkeypatch, "2026-09")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    v7m.generuj(
        conn, cfg, "2026-09", uzasadnienie="Pomyłka w poz. 47", data_wytworzenia=datetime(2027, 5, 2, 8, 0, 0)
    )
    assert (katalog / "JPK_V7M_2026-09_korekta.xml").exists()


# --- art. 81b § 1a: korekta w postępowaniu z art. 119g ----------------------
#
# Terminy liczone ręcznie z art. 12 § 1 i 5 Ordynacji: dzień doręczenia się nie liczy,
# 14 dni biegnie od dnia następnego, a ostatni dzień na sobotę albo dzień wolny przesuwa
# się na następny dzień roboczy. Wielkanoc 2027 to 28.03, więc 29.03 jest świętem.


def _wpisz_119g(conn, doreczenie: str | None = "2027-03-10", **zmiany) -> int:
    numer = _wpisz(conn, rodzaj="postepowanie_119g", **zmiany)
    if doreczenie is not None:
        uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=numer, data_doreczenia=doreczenie)
    return numer


def _korekta_v7m(conn, dzien: date, okres_od: str = "2026-09", okres_do: str = "2026-09") -> None:
    podatki_postepowania.sprawdz_korekty(
        conn, deklaracja="JPK_V7M", okres_od=okres_od, okres_do=okres_do, cel_zlozenia=2, na_dzien=dzien
    )


def test_koniec_terminu_119g_liczy_dni_i_przesuniecia(podmiot):
    """Doręczenie 10.03.2027: 14. dzień to 24.03 (środa). Doręczenie 13.03.2027 (sobota):
    14. dzień to 27.03 (sobota), 28.03 niedziela, 29.03 Poniedziałek Wielkanocny, więc 30.03."""
    assert podatki_postepowania.koniec_terminu_119g(date(2027, 3, 10)) == date(2027, 3, 24)
    assert podatki_postepowania.koniec_terminu_119g(date(2027, 3, 13)) == date(2027, 3, 30)


def test_termin_119g_czyta_liczbe_dni_z_rejestru(monkeypatch: pytest.MonkeyPatch):
    """Liczba dni z art. 81b § 1a idzie z rejestru: po zmianie wpisu na 7 dni doręczenie 10.03.2027 (środa)
    daje 17.03.2027 (środa), a nie 24.03.2027."""
    from dataclasses import replace

    from eliczydlo.podatki import rejestr_regul

    zmienione = tuple(
        replace(r, wartosc=Decimal("7")) if r.klucz == rejestr_regul.KOREKTA_119G_TERMIN_DNI else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    assert podatki_postepowania.koniec_terminu_119g(date(2027, 3, 10)) == date(2027, 3, 17)


def test_119g_korekta_w_14_dniach_przechodzi_a_25_marca_odmawia(podmiot):
    """Zawiadomienie doręczone 10.03.2027: korekta 24.03.2027 przechodzi, 25.03.2027 odmawia."""
    _cfg, conn = podmiot
    _wpisz_119g(conn)
    _korekta_v7m(conn, date(2027, 3, 11))
    _korekta_v7m(conn, date(2027, 3, 24))
    with pytest.raises(PodatkiError) as blad:
        _korekta_v7m(conn, date(2027, 3, 25))
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert "upłynął 2027-03-24" in str(blad.value)
    assert "art. 81b § 1a" in str(blad.value)


def test_119g_korekta_w_dniu_doreczenia_odmawia_bo_termin_biegnie_od_nastepnego_dnia(podmiot):
    _cfg, conn = podmiot
    _wpisz_119g(conn)
    with pytest.raises(PodatkiError) as blad:
        _korekta_v7m(conn, date(2027, 3, 10))
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert "biegnie od dnia następnego po doręczeniu" in str(blad.value)


def test_119g_ostatni_dzien_na_sobote_i_swieta_przesuwa_termin_na_30_marca(podmiot):
    _cfg, conn = podmiot
    _wpisz_119g(conn, doreczenie="2027-03-13")
    _korekta_v7m(conn, date(2027, 3, 30))
    with pytest.raises(PodatkiError) as blad:
        _korekta_v7m(conn, date(2027, 3, 31))
    assert "upłynął 2027-03-30" in str(blad.value)


def test_119g_bez_daty_doreczenia_odmawia_z_kodem_i_poleceniem(podmiot):
    """Program nie zgaduje terminu: brak daty to odmowa z poleceniem uzupełnienia."""
    _cfg, conn = podmiot
    _wpisz_119g(conn, doreczenie=None)
    assert _blokada(conn, dzien=date(2027, 3, 11)) is not None
    with pytest.raises(PodatkiError) as blad:
        _korekta_v7m(conn, date(2027, 3, 11))
    assert blad.value.kod == "podatki.korekta_119g_bez_doreczenia"
    assert "podatki postepowanie doreczenie --id 1 --data RRRR-MM-DD" in str(blad.value)


def test_119g_decyzja_w_terminie_zamyka_korekte(podmiot):
    """Decyzja wydana przed dniem korekty zamyka drogę z § 1a, nawet w 14 dniach."""
    _cfg, conn = podmiot
    numer = _wpisz_119g(conn)
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-03-15", decyzja=True)
    with pytest.raises(PodatkiError) as blad:
        _korekta_v7m(conn, date(2027, 3, 16))
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert "decyzja określająca zobowiązanie" in str(blad.value)


def test_119g_zakonczenie_bez_decyzji_po_terminie_daje_zwrot_prawa(podmiot):
    """Doręczenie 10.03.2027 daje termin do 24.03.2027. Korekta 25.03.2027 jest po terminie, więc bez zakończenia
    odmawia. Zakończenie 15.03.2027 bez decyzji zwraca prawo, więc ta sama data przechodzi."""
    _cfg, conn = podmiot
    numer = _wpisz_119g(conn)
    with pytest.raises(PodatkiError):
        _korekta_v7m(conn, date(2027, 3, 25))
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-03-15", decyzja=False)
    _korekta_v7m(conn, date(2027, 3, 25))


def test_119g_wpis_nie_blokuje_innego_okresu(podmiot):
    """Korekta 25.03.2027 jest po terminie z art. 81b § 1a, więc wpis 119g trwa i blokuje tylko okres 09.2026.
    Za 10.2026 korekta przechodzi, bo okresy się nie przecinają."""
    _cfg, conn = podmiot
    _wpisz_119g(conn)
    _korekta_v7m(conn, date(2027, 3, 25), okres_od="2026-10", okres_do="2026-10")


def test_zakonczenie_postepowania_119g_decyzja_jest_dozwolona(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz_119g(conn)
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=True)
    assert _wiersze(conn) == [(numer, "postepowanie_119g", "2027-06-30", 1)]


def test_doreczenie_zapisuje_date_raz_i_slad(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz_119g(conn, doreczenie=None)
    uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=numer, data_doreczenia="2027-03-10")
    assert conn.execute(
        "SELECT data_doreczenia_zawiadomienia FROM postepowanie_podatkowe WHERE id = ?", (numer,)
    ).fetchall() == [("2027-03-10",)]
    assert [w["operacja"] for w in dziennik.wpisy(conn, uslugi_postepowania.ENCJA)][-1] == "postepowanie_doreczenie"
    with pytest.raises(NieprawidloweDaneError) as drugi:
        uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=numer, data_doreczenia="2027-03-12")
    assert drugi.value.kod == "postepowanie.doreczenie_juz_jest"


def test_anulowanie_omylkowej_decyzji_zdejmuje_blokade_na_stale(podmiot):
    """Umorzone postępowanie zakończone omyłkowo decyzją blokuje korektę na stałe w zakresie decyzji.
    Anulowanie cofa zakończenie: wpis znów trwa, a zakończenie bez decyzji puszcza korektę po 30.06.2027."""
    _cfg, conn = podmiot
    numer = _wpisz(conn, rodzaj="postepowanie")
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=True)
    assert _blokada(conn, dzien=date(2027, 8, 1)) is not None
    uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="umorzono, decyzji nie było")
    assert _wiersze(conn) == [(numer, "postepowanie", None, 0)]
    assert _blokada(conn, dzien=date(2027, 8, 1)) is not None
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=False)
    assert _blokada(conn, dzien=date(2027, 8, 1)) is None


def test_anulowanie_zakonczenia_wymaga_zakonczenia_i_powodu_i_zapisuje_go_w_dzienniku(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    with pytest.raises(NieprawidloweDaneError) as bez_zakonczenia:
        uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="pomyłka")
    assert bez_zakonczenia.value.kod == "postepowanie.nie_zakonczony"
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-04-30", decyzja=False)
    with pytest.raises(NieprawidloweDaneError) as bez_powodu:
        uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="   ")
    assert bez_powodu.value.kod == "postepowanie.brak_powodu"
    assert _wiersze(conn) == [(numer, "kontrola", "2027-04-30", 0)]
    uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="zły dzień, miało być 2027-05-02")
    wpis = dziennik.wpisy(conn, uslugi_postepowania.ENCJA)[-1]
    assert wpis["operacja"] == "postepowanie_zakonczenie_anulowane"
    assert '"data_zakonczenia": "2027-04-30"' in wpis["dane_przed"]
    assert '"powod": "zły dzień, miało być 2027-05-02"' in wpis["dane_po"]


def test_anulowanie_omylkowej_decyzji_zdejmuje_blokade_na_stale(podmiot):
    """Umorzone postępowanie zakończone omyłkowo decyzją blokuje korektę na stałe w zakresie decyzji.
    Anulowanie cofa zakończenie: wpis znów trwa, a zakończenie bez decyzji puszcza korektę po 30.06.2027."""
    _cfg, conn = podmiot
    numer = _wpisz(conn, rodzaj="postepowanie")
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=True)
    assert _blokada(conn, dzien=date(2027, 8, 1)) is not None
    uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="umorzono, decyzji nie było")
    assert _wiersze(conn) == [(numer, "postepowanie", None, 0)]
    assert _blokada(conn, dzien=date(2027, 8, 1)) is not None
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-06-30", decyzja=False)
    assert _blokada(conn, dzien=date(2027, 8, 1)) is None


def test_anulowanie_zakonczenia_wymaga_zakonczenia_i_powodu_i_zapisuje_go_w_dzienniku(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    with pytest.raises(NieprawidloweDaneError) as bez_zakonczenia:
        uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="pomyłka")
    assert bez_zakonczenia.value.kod == "postepowanie.nie_zakonczony"
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-04-30", decyzja=False)
    with pytest.raises(NieprawidloweDaneError) as bez_powodu:
        uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="   ")
    assert bez_powodu.value.kod == "postepowanie.brak_powodu"
    assert _wiersze(conn) == [(numer, "kontrola", "2027-04-30", 0)]
    uslugi_postepowania.anuluj_zakonczenie(conn, _kontekst(), wpis_id=numer, powod="zły dzień, miało być 2027-05-02")
    wpis = dziennik.wpisy(conn, uslugi_postepowania.ENCJA)[-1]
    assert wpis["operacja"] == "postepowanie_zakonczenie_anulowane"
    assert '"data_zakonczenia": "2027-04-30"' in wpis["dane_przed"]
    assert '"powod": "zły dzień, miało być 2027-05-02"' in wpis["dane_po"]


def test_doreczenie_tylko_dla_119g(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=numer, data_doreczenia="2027-03-10")
    assert blad.value.kod == "postepowanie.doreczenie_tylko_119g"
    assert conn.execute("SELECT data_doreczenia_zawiadomienia FROM postepowanie_podatkowe").fetchall() == [(None,)]


@pytest.mark.parametrize(
    ("doreczenie", "kod"),
    [
        ("2027-02-28", "postepowanie.doreczenie_przed_wszczeciem"),
        ("10.03.2027", "postepowanie.zla_data"),
    ],
)
def test_doreczenie_zle_dane_odmawia_bez_zapisu(podmiot, doreczenie, kod):
    _cfg, conn = podmiot
    numer = _wpisz_119g(conn, doreczenie=None)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=numer, data_doreczenia=doreczenie)
    assert blad.value.kod == kod
    assert conn.execute("SELECT data_doreczenia_zawiadomienia FROM postepowanie_podatkowe").fetchall() == [(None,)]


def test_doreczenie_po_zakonczeniu_odmawia(podmiot):
    _cfg, conn = podmiot
    numer = _wpisz_119g(conn, doreczenie=None)
    uslugi_postepowania.zakoncz(conn, _kontekst(), wpis_id=numer, data_zakonczenia="2027-03-15", decyzja=False)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=numer, data_doreczenia="2027-03-16")
    assert blad.value.kod == "postepowanie.doreczenie_po_zakonczeniu"


def test_doreczenie_nieistniejacego_wpisu_odmawia(podmiot):
    _cfg, conn = podmiot
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_postepowania.zapisz_doreczenie(conn, _kontekst(), wpis_id=99, data_doreczenia="2027-03-10")
    assert blad.value.kod == "postepowanie.brak_wpisu"


def test_zeznanie_pit36l_korekta_w_czasie_kontroli_odmawia_bez_pliku(jdg):
    """Usługa PIT-36L wywołuje blokadę z art. 81b § 1 pkt 1 (`sprawdz_korekty`, uslugi/podatki.py).
    Kontrola PIT za 2026 od 1.03.2027 trwa 15.03.2027 (dzień wytworzenia), więc korekta
    CelZlozenia 2 ma dać odmowę przed zapisem pliku. Złożone zeznanie pierwotne jest w bazie,
    więc odmowa nie idzie z braku złożenia."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    _zloz_pit36l_2026(conn)
    conn.execute(
        "INSERT INTO postepowanie_podatkowe (rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia) "
        "VALUES ('kontrola', 'Urząd Skarbowy testowy', 'PIT', '2026-01', '2026-12', '2027-03-01')"
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(
            cfg, conn, 2026, dzis=_DZIS, cel_zlozenia=2, uzasadnienie="Pomyłka w poz. 47"
        )
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l_korekta.xml").exists()
