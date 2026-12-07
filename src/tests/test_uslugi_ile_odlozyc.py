"""Testy `uslugi.ile_odlozyc`: rezerwa przy wpłatach klienta i zestawienie
należne a wpłacone na dziś.

LICZBY POLICZONE RĘCZNIE (stawki 2026 z `rejestr_regul`: PIT liniowy
19%, skala 12% z kwotą zmniejszającą 3600 zł roczną, składka zdrowotna
4,9% liniowy / 9% skala z minimum 314,96 zł do stycznia 2026 włącznie i
432,54 zł od lutego 2026):

* wpłata 1230 zł rozlicza fakturę netto 1000 zł + VAT 230 zł;
  działalność od 2026-01-01, bez wpłat podatkowych, więc odliczenie
  zaliczki = 0.
* PIT liniowy za marzec: 1000 × 19% = 190,00 zł (zaokrąglenie do pełnych
  złotych nie rusza kwoty). Warunek: w ewidencji wpłat nie ma składki
  zdrowotnej zapłaconej do marca — odliczeniu podlega wyłącznie składka
  faktycznie zapłacona (art. 30c ust. 2 ustawy o PIT); zaliczka spada o 19%
  kwoty odliczenia.
* ten sam miesiąc ze składką zdrowotną 432,54 zł zapłaconą 15.03.2026
  (za luty): (1000 − 432,54) × 19% = 107,82 zł, zaokrąglone do pełnych
  złotych = 108,00 zł; razem 230,00 + 108,00 + 432,54 = 770,54 zł.
* PIT skala za marzec: max(0, 1000 × 12% − 3600) = 0,00 zł — kwota
  zmniejszająca odejmowana w pełnej wysokości od pierwszego miesiąca
  z podstawą (patrz docstring `obliczenia.zaliczka_narastajaco_calkowita_skala`).
* składka za marzec: podstawa = dochód LUTEGO = 0, więc minimum
  składkowe na 2026-03-01 = 432,54 zł (obie formy).
* rezerwa miesiąca liniowy: 230,00 + 190,00 + 432,54 = 852,54 zł;
  skala: 230,00 + 0,00 + 432,54 = 662,54 zł.
* zestawienie 2026 na 2026-03-25 (należne styczeń–marzec): VAT 230,00 zł;
  PIT 0 + 0 + 190,00 = 190,00 zł; składka 314,96 (styczeń, minimum na
  2026-01-01, podstawa grudnia 2025 = 0) + 432,54 + 432,54 = 1180,04 zł.
* przypadek nieznany: brak profilu podatkowego — PIT i składka „—"
  z powodem, VAT nadal policzony z faktury.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import oznacz_podmiot, zasiej_zbieg_tytulow

_DZISIAJ = date(2026, 3, 25)


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz_profil(
    conn, *, forma: str = "liniowy", od: date = date(2026, 1, 1), do: date | None = None
) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )


def _faktura_z_vatem(conn, *, numer: str = "FV/2026/1", data: str = "2026-03-10") -> int:
    """Faktura netto 1000 zł + VAT 230 zł (23%), z nagłówkową sumą VAT
    wpisaną jak robi to `faktury.wystaw` — rezerwa czyta tę kolumnę."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status
        ) VALUES (?, 2026, 1, ?, ?, '1122003017', '1111111111',
                  'Gmina Testowa', 'ul. Testowa 1', 'vat',
                  '1000.00', '230.00', '1230.00', 'przyjeta')
        """,
        (numer, data, data),
    )
    faktura_id = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa', '1', 'szt', '1000.00', '1000.00',
                  '23', '230.00', '1230.00')
        """,
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def _wplata_klienta(
    conn, *, faktura_id: int, kwota: str = "1230.00", data: str = "2026-03-20"
) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES (
            'PL61109010140000071219812874', ?, ?, 'Zapłata FV/2026/1',
            'test.csv', 'csv', 'hash-rezerwy-1', ?, 'pewne'
        )
        """,
        (data, kwota, faktura_id),
    )
    conn.commit()


def _zaksieguj_marzec(conn) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    rv.zasilanie_sprzedaz(conn, _faktura_z_vatem(conn))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 10),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )


# --- rezerwa miesiąca -----------------------------------------------------


def test_rezerwa_miesiaca_z_wplata_vat_pit_liniowy_i_zdrowotna(tmp_path, conn):
    """Miesiąc z wpłatą brutto 1230 zł (VAT 23%, PIT liniowy, zdrowotna):
    230,00 + 190,00 + 432,54 = 852,54 zł — liczby policzone w docstringu
    modułu."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)
    _wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert len(dane.wplaty) == 1
    w = dane.wplaty[0]
    assert w.kwota_tekst == "1230,00 zł"
    assert w.faktura == "FV/2026/1"
    assert w.vat_tekst == "230,00 zł"
    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "kwota" and dane.pit.kwota == Decimal("190.00")
    assert dane.zdrowotna.status == "kwota"
    assert dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.status == "kwota" and dane.razem.kwota == Decimal("852.54")


def test_rezerwa_miesiaca_skala_zaliczka_zero_z_kwota_zmniejszajaca(tmp_path, conn):
    """Skala: podstawa 1000 zł daje 120 zł podatku, kwota zmniejszająca
    3600 zł odjmowana w całości → zaliczka 0,00; razem 662,54 zł."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn, forma="skala")
    _zaksieguj_marzec(conn)
    _wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "kwota" and dane.pit.kwota == Decimal("0")
    assert dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.kwota == Decimal("662.54")


def test_rezerwa_wplata_bez_faktury_ma_vat_nieznana_i_zatiera_razem(tmp_path, conn):
    """Wpłata bez dopasowanej faktury: VAT „nieznana" z powodem, a razem
    NIE jest sumą z zerem w miejscu niewiadomej."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)
    _wplata_klienta(conn, faktura_id=None, kwota="500.00", data="2026-03-21")

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.status == "nieznana"
    assert "nie jest dopasowana" in dane.vat.powod
    assert dane.razem.status == "nieznana"
    assert dane.razem.napis() == "—"


def test_rezerwa_brak_profilu_to_nieznana_nie_gadanie_liniowego(tmp_path, conn):
    """Brak profilu: silnik ma fallback „liniowy", ale rezerwa ma odpowiadać
    „nieznana" z powodem — VAT z faktury nadal jest policzony."""
    cfg = _cfg(tmp_path)
    _zaksieguj_marzec(conn)
    _wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "nieznana"
    assert "profil podatkowy" in dane.pit.powod
    assert dane.zdrowotna.status == "nieznana"
    assert dane.razem.status == "nieznana"


def test_rezerwa_pit_liniowy_odlicza_zaplacona_skladke(tmp_path, conn):
    """Składka zdrowotna ZAPŁACONA 15.03.2026 za luty (432,54 zł) wchodzi do
    odliczenia od podstawy zaliczki marca (art. 30c ust. 2 ustawy o PIT):
    (1000,00 − 432,54) × 19% = 107,82 zł, zaokrąglone do pełnych złotych
    = 108,00 zł. Składka należna za marzec zostaje 432,54 zł, więc razem
    230,00 + 108,00 + 432,54 = 770,54 zł."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)
    _wplata_klienta(conn, faktura_id=1)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 3, 15),
        okres="2026-02",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "kwota" and dane.pit.kwota == Decimal("108")
    assert dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.kwota == Decimal("770.54")


def test_rezerwa_ryczalt_to_nieznana_z_powodem(tmp_path, conn):
    """Ryczałt: silnik zaliczki zna tylko liniowy i skalę, więc PIT i składka
    są „nieznana” z nazwą formy w powodzie, a VAT z faktury zostaje policzony."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn, forma="ryczalt")
    _zaksieguj_marzec(conn)
    _wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "nieznana" and "'ryczalt'" in dane.pit.powod
    assert dane.zdrowotna.status == "nieznana"
    assert dane.razem.status == "nieznana"


def test_zmiana_formy_w_roku_to_nieznana_z_miesiacem(tmp_path, conn):
    """Liniowy do 28.02, skala od 01.03: silnik liczy narastająco jedną formą,
    więc marzec (przebieg przez obie formy) jest „nieznana”, a zestawienie
    mówi, który miesiąc odmówił."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn, forma="liniowy", do=date(2026, 2, 28))
    _zapisz_profil(conn, forma="skala", od=date(2026, 3, 1))
    _zaksieguj_marzec(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    pit = dane.wiersze[1]
    assert pit.nalezne.status == "nieznana"
    assert "2026-03" in pit.nalezne.powod
    rezerwa = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    assert rezerwa.pit.status == "nieznana"


def test_odmowa_spoza_zbioru_wychodzi_w_gore(tmp_path, conn, monkeypatch):
    """Odmowa, której ekran nie przewidział (kod spoza `_KODY_NIEZNANEJ`), nie
    staje się „nieznana”: wyjątek leci dalej, bo to błąd, nie stan."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)

    def _odmowa(*_args, **_kwargs):
        raise PodatkiError("odmowa testowa", kod="podatki.nieprzewidziana_testowa")

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", _odmowa)

    with pytest.raises(PodatkiError) as blad:
        uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    assert blad.value.kod == "podatki.nieprzewidziana_testowa"


# --- zestawienie należne a wpłacone ----------------------------------------


def test_zestawienie_2026_do_marca_liczby_recznie(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    vat, pit, zdrowotna, cit = dane.wiersze
    assert vat.nalezne.kwota == Decimal("230.00")
    assert vat.wplacone == Decimal("0")
    assert vat.roznica_tekst == "brakuje 230,00 zł"
    assert pit.nalezne.kwota == Decimal("190.00")
    assert pit.roznica_tekst == "brakuje 190,00 zł"
    assert zdrowotna.nalezne.kwota == Decimal("1180.04")
    assert zdrowotna.roznica_tekst == "brakuje 1180,04 zł"
    assert cit.nalezne.status == "nie_dotyczy"
    assert cit.roznica_tekst == "nie dotyczy"


def test_zestawienie_wplacone_odejmuje_od_naleznych(tmp_path, conn):
    """Wpłata VAT 230 zł ZA marzec i PIT 190 zł ZA marzec domykają dwie
    różnice do zera; składka zostaje niedopłacona (1180,04 − 432,54)."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 4, 15),
        okres="2026-03",
        kwota=Decimal("230.00"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 15),
        okres="2026-03",
        kwota=Decimal("190.00"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 4, 15),
        okres="2026-02",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    vat, pit, zdrowotna, _cit = dane.wiersze
    assert vat.roznica_tekst == "wyrównane"
    assert pit.roznica_tekst == "wyrównane"
    assert zdrowotna.wplacone == Decimal("432.54")
    assert zdrowotna.roznica_tekst == "brakuje 747,50 zł"
    assert zdrowotna.roznica == Decimal("747.50")


def test_zestawienie_miesiace_przyszle_nie_sa_wliczane(tmp_path, conn):
    """Na 2026-03-25 należne liczone są do marca, choć rejestr VAT ma
    kwoty tylko w marcu; uwaga mówi do kiedy liczono."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    vat = dane.wiersze[0]
    assert vat.nalezne.kwota == Decimal("0")
    assert any("2026-03" in u for u in dane.uwagi)


def test_zestawienie_roku_przyszlego_odmawia_kwot(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(
        cfg, conn, 2027, dzisiaj=_DZISIAJ
    )

    assert all(w.nalezne.status == "nieznana" for w in dane.wiersze)


def test_vat_nalezny_zgadza_sie_z_p51_rejestru(tmp_path, conn):
    """Kotwica na źródło VAT: należne zestawienia = suma P_51 miesięcy
    z `jpk.dane.zbierz`, czyli ta sama liczba co na Płatnościach."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zaksieguj_marzec(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    p_51_marzec = jpk_dane.zbierz(conn, "2026-03").p_51_do_zaplaty
    assert p_51_marzec == Decimal("230.00")
    assert dane.wiersze[0].nalezne.kwota == p_51_marzec
