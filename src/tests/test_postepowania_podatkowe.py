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

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.uslugi import postepowania as uslugi_postepowania
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_korekta_uzasadnienie import jdg  # noqa: F401  (fixtura: konfiguracja JDG i baza)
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
        v7m.generuj(
            conn, cfg, "2026-09", uzasadnienie="Pomyłka w poz. 47", data_wytworzenia=_WYTWORZONO_MARZEC
        )
    assert odmowa.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    assert not (katalog / "JPK_V7M_2026-09_korekta.xml").exists()

    _dane_okresu(monkeypatch, "2026-10")
    v7m.generuj(conn, cfg, "2026-10", uzasadnienie="Pomyłka w poz. 47", data_wytworzenia=_WYTWORZONO_MARZEC)
    assert (katalog / "JPK_V7M_2026-10_korekta.xml").exists()

    conn.execute("UPDATE postepowanie_podatkowe SET data_zakonczenia = '2027-04-30'")
    _dane_okresu(monkeypatch, "2026-09")
    v7m.generuj(
        conn, cfg, "2026-09", uzasadnienie="Pomyłka w poz. 47", data_wytworzenia=datetime(2027, 5, 2, 8, 0, 0)
    )
    assert (katalog / "JPK_V7M_2026-09_korekta.xml").exists()
