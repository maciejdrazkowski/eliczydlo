"""Faktura zaliczkowa jako `Zamowienie` i faktura rozliczeniowa ROZ (art. 106f
ustawy o VAT, Dz.U. 2026 poz. 1263 — tekst jednolity: ust. 1 pkt 3 „kwotę podatku
wyliczoną według wzoru: K_P = Z_B × S_P / (100 + S_P)"; ust. 3 „sumę wartości
towarów lub usług pomniejsza się o wartość otrzymanych części zapłaty, a kwotę
podatku pomniejsza się o sumę kwot podatku wykazanego w fakturach dokumentujących
otrzymanie części zapłaty"), z odjęciem zaliczek w sumach, rejestrze VAT i KPiR.

Liczby oczekiwane są liczone ręcznie, nie przez funkcje testowane:
- zaliczka 1230,00 zł brutto przy 23%: K_P = 1230 × 23 / 123 = 230,00, netto 1000,00;
- zamówienie 3000,00 zł netto: VAT 690,00, brutto 3690,00;
- ROZ: netto 3000 − 1000 = 2000,00, VAT 690 − 230 = 460,00, do zapłaty 3690 − 1230 = 2460,00;
- KPiR z ROZ: pełne netto 3000,00 — zaliczka nie jest przychodem (art. 14 ust. 3
  pkt 1 ustawy o PIT, Dz.U. 2026 poz. 592: „Do przychodów, o których mowa w
  ust. 1 i 2, nie zalicza się: 1) pobranych wpłat lub zarachowanych należności
  na poczet dostaw towarów i usług, które zostaną wykonane w następnych okresach
  sprawozdawczych"), a przychód powstaje przy wykonaniu (art. 14 ust. 1c).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.bledy import FakturyError, KsefError
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury import korekta as faktury_korekta
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3
from eliczydlo.faktury.model import (
    DaneFaktury,
    DaneZaliczki,
    Podmiot,
    PozycjaFaktury,
    ZaliczkaRozliczana,
    podsumuj_rozliczenie,
)
from eliczydlo.faktury.numeracja import zarezerwuj_numer
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import faktury as faktury_uslugi

_NS = {"f": _NS_MAIN}
_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd" / "schemat_FA(3)_v1-0E.xsd"
_NR_KSEF_ZAL = "1234563218-20260310-ABCDEF123456-AB"

_ZAMOWIENIE = (
    PozycjaFaktury(
        nazwa="Projekt instalacji",
        ilosc=Decimal("1"),
        jm="szt.",
        cena_netto=Decimal("3000.00"),
        stawka_vat="23",
    ),
)
_ZALICZKA = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10))

# Zamówienie dwustawkowe (dane fikcyjne): 4500,00 zł netto przy 23% (VAT 1035,00, brutto 5535,00)
# i 307500,00 zł netto przy 8% (VAT 24600,00, brutto 332100,00). Razem VAT 25635,00, brutto 337635,00.
_ZAMOWIENIE_DWIE_STAWKI = (
    PozycjaFaktury(
        nazwa="usługi dodatkowe", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("4500.00"), stawka_vat="23"
    ),
    PozycjaFaktury(
        nazwa="mieszkanie 50m2", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("307500.00"), stawka_vat="8"
    ),
)
_NR_KSEF_ZAL_KOR = "1234563218-20260310-ABCDEF123456-AB"


def _podmiot(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _zal() -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="ZAL/2026/1",
        data_wystawienia=date(2026, 3, 10),
        data_sprzedazy=_ZALICZKA.data_otrzymania,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE,
        zaliczka=_ZALICZKA,
    )


# Zamówienie 3 x 10,02 zł netto przy 23 % (VAT 3 x 2,30 = 6,90, brutto 36,96) i 100,00 zł netto przy 8 %
# (VAT 8,00, brutto 108,00). Zaliczka 36,96 zł w 23 %: K_P = 36,96 x 23 / 123 = 6,91, netto 30,05. Różnica
# netto i VAT w 23 % to grosz, a brutto stawki wyczerpane: ROZ ma tylko 8 %.
_ZAMOWIENIE_3_PO_10_02_I_8 = (
    PozycjaFaktury(nazwa="Usługa A", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("10.02"), stawka_vat="23"),
    PozycjaFaktury(nazwa="Usługa B", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("10.02"), stawka_vat="23"),
    PozycjaFaktury(nazwa="Usługa C", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("10.02"), stawka_vat="23"),
    PozycjaFaktury(nazwa="Usługa D", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("100.00"), stawka_vat="8"),
)


def _roz(
    rozliczane: tuple[ZaliczkaRozliczana, ...] | None = None,
    pozycje: tuple[PozycjaFaktury, ...] = _ZAMOWIENIE,
) -> DaneFaktury:
    if rozliczane is None:
        rozliczane = (
            ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=_NR_KSEF_ZAL, zaliczka=_ZALICZKA),
        )
    return DaneFaktury(
        jst=False, gv=False,
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=pozycje,
        rozliczone_zaliczki=rozliczane,
    )


# --- FA(3): zaliczka ma zamówienie, nie wiersze faktury ----------------------


def test_zaliczka_w_fa3_ma_zamowienie_a_nie_fawiersz():
    xml = buduj_fa3(_zal())
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.find("f:FaWiersz", _NS) is None
    zamowienie = fa.find("f:Zamowienie", _NS)
    # Wartość zamówienia z podatkiem: 3000,00 + 690,00 = 3690,00.
    assert zamowienie.findtext("f:WartoscZamowienia", namespaces=_NS) == "3690.00"
    wiersz = zamowienie.find("f:ZamowienieWiersz", _NS)
    assert wiersz.findtext("f:P_11NettoZ", namespaces=_NS) == "3000.00"
    assert wiersz.findtext("f:P_11VatZ", namespaces=_NS) == "690.00"
    assert wiersz.findtext("f:P_12Z", namespaces=_NS) == "23"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


# --- FA(3): ROZ -----------------------------------------------------------------


def test_roz_sumy_sa_pomniejszone_o_zaliczki_a_przychod_jest_pelnym_netto():
    dane = _roz()
    assert dane.netto == Decimal("2000.00")
    assert dane.vat == Decimal("460.00")
    assert dane.brutto == Decimal("2460.00")
    assert dane.netto_do_przychodu == Decimal("3000.00")


def test_roz_xml_odwoluje_zaliczke_i_przechodzi_xsd():
    xml = buduj_fa3(_roz())
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:RodzajFaktury", namespaces=_NS) == "ROZ"
    assert fa.findtext("f:P_13_1", namespaces=_NS) == "2000.00"
    assert fa.findtext("f:P_14_1", namespaces=_NS) == "460.00"
    assert fa.findtext("f:P_15", namespaces=_NS) == "2460.00"
    zaliczka = fa.find("f:FakturaZaliczkowa", _NS)
    assert zaliczka.findtext("f:NrKSeFFaZaliczkowej", namespaces=_NS) == _NR_KSEF_ZAL
    # Pełne zamówienie zostaje w wierszach; sumy w P_13 są pomniejszone.
    assert len(fa.findall("f:FaWiersz", _NS)) == 1
    assert fa.find("f:Zamowienie", _NS) is None
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_roz_bez_nr_ksef_zaliczki_wskazuje_ja_numerem_faktury():
    bez_ksef = ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=None, zaliczka=_ZALICZKA)
    xml = buduj_fa3(_roz((bez_ksef,)))
    zaliczka = etree.fromstring(xml).find("f:Fa/f:FakturaZaliczkowa", _NS)
    assert zaliczka.findtext("f:NrKSeFZN", namespaces=_NS) == "1"
    assert zaliczka.findtext("f:NrFaZaliczkowej", namespaces=_NS) == "ZAL/2026/1"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_roz_odmawia_gdy_zaliczki_przekraczaja_zamowienie():
    nadmiar = ZaliczkaRozliczana(
        numer="ZAL/2026/2",
        nr_ksef=None,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("4000.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )
    with pytest.raises(ValueError):
        _roz((nadmiar,))


def test_roz_wyczerpana_stawka_23_nie_odmawia_przez_grosz_i_rozlicza_reszte_8():
    """Brutto 23 % wyczerpane zaliczką 36,96 zł, a netto i VAT różnią się o grosz z zaokrągleń (30,06 zł netto
    zamówienia wobec 30,05 zł zaliczki, 6,90 zł VAT wobec 6,91 zł). Bez poprawki odmowa, bo VAT wychodzi -0,01.
    Po poprawce stawka 23 nie wchodzi do ROZ, a cała reszta to 8 %: netto 100,00, VAT 8,00, brutto 108,00."""
    zaliczka = ZaliczkaRozliczana(
        numer="ZAL/2026/1",
        nr_ksef=_NR_KSEF_ZAL,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("36.96"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )
    dane = _roz((zaliczka,), pozycje=_ZAMOWIENIE_3_PO_10_02_I_8)
    assert dane.sumy_per_stawka() == {"8": (Decimal("100.00"), Decimal("8.00"))}
    assert dane.netto == Decimal("100.00")
    assert dane.vat == Decimal("8.00")
    assert dane.brutto == Decimal("108.00")

    xml = buduj_fa3(dane)
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.find("f:P_13_1", _NS) is None
    assert fa.findtext("f:P_13_2", namespaces=_NS) == "100.00"
    assert fa.findtext("f:P_14_2", namespaces=_NS) == "8.00"
    assert fa.findtext("f:P_15", namespaces=_NS) == "108.00"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_roz_prawdziwe_przekroczenie_brutto_stawki_nadal_odmawia():
    """Zaliczka 36,97 zł przy zamówieniu 36,96 zł brutto w 23 %: brutto stawki przekroczone o grosz. Odmowa."""
    nadmiar = ZaliczkaRozliczana(
        numer="ZAL/2026/1",
        nr_ksef=_NR_KSEF_ZAL,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("36.97"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )
    with pytest.raises(ValueError, match=r"w stawce 23 są większe niż zamówienie w tej stawce \(brutto\)"):
        _roz((nadmiar,), pozycje=_ZAMOWIENIE_3_PO_10_02_I_8)


# --- baza: rejestr VAT, okres, powiązanie ZAL z ROZ ----------------------------


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "rozliczenie.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path):
    """Minimalna konfiguracja JDG: `_przygotuj_korekte` i `niezaksiegowane`
    biorą `Konfiguracja` od main (zamknięcie miesiąca, tor ksiąg), a ten plik
    testowy sprawdza odmowy i rejestry, nie konfigurację."""
    from eliczydlo.core.config import Konfiguracja

    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1234563218", "nazwa": "Testowa JDG", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _zapisz_xml(conn, tmp_path: Path, faktura_id: int, dane: DaneFaktury) -> None:
    """XML faktury tak, jak zapisuje go `faktury.wystaw`, i wskazanie na niego w bazie. Rejestr VAT
    i odtwarzanie rozliczenia czytają kwoty z tego dokumentu (`faktury.odtworz`)."""
    sciezka = tmp_path / f"faktura-{faktura_id}.xml"
    sciezka.write_bytes(buduj_fa3(dane))
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))


def _wystawiona_zaliczka(
    conn,
    tmp_path: Path,
    *,
    data_otrzymania: str,
    data_wystawienia: str,
    kwota: str = "1230.00",
    stawka: str = "23",
    pozycje: tuple[PozycjaFaktury, ...] = _ZAMOWIENIE,
    nr_ksef: str | None = None,
) -> int:
    """Wiersz ZAL tak, jak zapisuje go `faktury.wystaw`: nagłówek to kwoty zaliczki, pozycje to
    zamówienie. Domyślnie zaliczka 1230,00 zł brutto przy 23% (netto 1000,00, VAT 230,00)."""
    zaliczka = DaneZaliczki(
        kwota_zaplaty=Decimal(kwota), stawka=stawka, data_otrzymania=date.fromisoformat(data_otrzymania)
    )
    szkic = zarezerwuj_numer(conn, 2026, "ZAL")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = ?, data_sprzedazy = ?, "
        "sprzedawca_nip = '1234563218', nabywca_nip = '1111111111', nabywca_nazwa = 'Nabywca Testowy', "
        "tryb_vat = 'vat', netto = ?, vat = ?, brutto = ?, nr_ksef = ? WHERE id = ?",
        (
            data_wystawienia,
            data_otrzymania,
            str(zaliczka.netto),
            str(zaliczka.kwota_podatku),
            str(zaliczka.kwota_zaplaty),
            nr_ksef,
            szkic.id,
        ),
    )
    for lp, p in enumerate(pozycje, start=1):
        conn.execute(
            "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
            "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)",
            (
                szkic.id,
                lp,
                p.nazwa,
                str(p.ilosc),
                p.jm,
                str(p.cena_netto),
                str(p.wartosc_netto),
                p.stawka_vat,
                str(p.kwota_vat(zaliczka.data_otrzymania)),
                str(p.wartosc_brutto(zaliczka.data_otrzymania)),
            ),
        )
    _zapisz_xml(
        conn,
        tmp_path,
        szkic.id,
        DaneFaktury(
            jst=False, gv=False,
            numer=szkic.numer,
            data_wystawienia=date.fromisoformat(data_wystawienia),
            data_sprzedazy=zaliczka.data_otrzymania,
            miejsce_wystawienia="Testowo",
            sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
            nabywca=_podmiot("1111111111", "Nabywca Testowy"),
            tryb_vat="vat",
            pozycje=pozycje,
            zaliczka=zaliczka,
        ),
    )
    return szkic.id


def test_zaliczka_wplacona_w_marcu_a_wystawiona_w_kwietniu_idzie_do_marca(conn, tmp_path):
    faktura_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-04-02"
    )
    rv_model.zasilanie_sprzedaz(conn, faktura_id)
    okres = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0]
    # Obowiązek VAT z chwilą otrzymania zapłaty (art. 19a ust. 8), nie z daty wystawienia.
    assert okres == "2026-03"


def test_rejestr_vat_roz_odejmuje_zaliczke_od_pelnego_zamowienia(conn, tmp_path):
    zaliczka_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10"
    )
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = '2026-04-30', "
        "data_sprzedazy = '2026-04-30', sprzedawca_nip = '1234563218', nabywca_nip = '1111111111', "
        "nabywca_nazwa = 'Nabywca Testowy', tryb_vat = 'vat', netto = '2000.00', vat = '460.00', "
        "brutto = '2460.00', netto_przychodu = '3000.00' WHERE id = ?",
        (roz.id,),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Projekt instalacji', '1', 'szt.', '3000.00', '3000.00', '23', '690.00', '3690.00', 0, 0)",
        (roz.id,),
    )
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)",
        (roz.id, zaliczka_id),
    )
    _zapisz_xml(conn, tmp_path, roz.id, _roz())
    rv_model.zasilanie_sprzedaz(conn, roz.id)
    wiersz = conn.execute(
        "SELECT k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (roz.id,)
    ).fetchone()
    # VAT w rejestrze to część pozostała: 690,00 − 230,00 = 460,00; netto 3000 − 1000 = 2000.
    assert tuple(wiersz) == ("2000.00", "460.00")


def test_zaliczka_nie_rozlicza_sie_dwa_razy(conn, tmp_path):
    zaliczka_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10"
    )
    pierwsze = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (pierwsze.id,))
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)",
        (pierwsze.id, zaliczka_id),
    )
    # Druga faktura rozliczająca tę samą zaliczkę zliczyłaby VAT dwa razy.
    with pytest.raises(FakturyError, match="już rozliczona"):
        faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", (zaliczka_id,), nabywca_nip="1111111111")


def test_zaliczka_innego_nabywcy_jest_odmowa(conn, tmp_path):
    zaliczka_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10"
    )
    faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", (zaliczka_id,), nabywca_nip="1111111111")

    with pytest.raises(FakturyError) as blad:
        faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", (zaliczka_id,), nabywca_nip="1234563218")

    assert blad.value.kod == "faktury.zaliczka_innego_nabywcy"


def test_zaliczka_innego_nabywcy_bez_nip_i_innej_waluty_jest_odmowa(conn, tmp_path):
    """Zaliczka 1230,00 zł brutto przy 23 % (VAT 230,00 zł = 1230 × 23/123) wystawiona nabywcy z DE bez numeru.
    NIP obu stron jest pusty, więc porównanie NIP ich nie rozróżnia. ROZ dla nabywcy z FR bez numeru zjadłaby tę
    zaliczkę: do zapłaty 0,00 zł i VAT od sprzedaży zaniżony o 230,00 zł. Zaliczka w EUR przy ROZ w PLN też odmawia,
    bo kwot nie przelicza się między walutami."""
    zaliczka_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10"
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_nip = '', nabywca_rodzaj_id = 'nr_id', nabywca_kod_kraju = 'DE' "
        "WHERE id = ?",
        (zaliczka_id,),
    )
    faktury_wystaw.sprawdz_tozsamosc_zaliczek(
        conn, (zaliczka_id,), rodzaj_id="nr_id", kod_kraju="DE", waluta="PLN"
    )

    with pytest.raises(FakturyError) as inny_kraj:
        faktury_wystaw.sprawdz_tozsamosc_zaliczek(
            conn, (zaliczka_id,), rodzaj_id="nr_id", kod_kraju="FR", waluta="PLN"
        )
    assert inny_kraj.value.kod == "faktury.zaliczka_innego_nabywcy"

    with pytest.raises(FakturyError) as inna_waluta:
        faktury_wystaw.sprawdz_tozsamosc_zaliczek(
            conn, (zaliczka_id,), rodzaj_id="nr_id", kod_kraju="DE", waluta="EUR"
        )
    assert inna_waluta.value.kod == "faktury.zaliczka_inna_waluta"


def test_roz_bez_zaliczek_i_zaliczka_w_serii_fv_sa_odmowa(conn):
    with pytest.raises(FakturyError):
        faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", (), nabywca_nip="")
    with pytest.raises(FakturyError):
        faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, "FV", (1,), nabywca_nip="")


# --- ROZ: zaliczka odejmowana netto i VAT w swojej stawce (art. 106f ust. 3) -----------------


def test_roz_odejmuje_zaliczke_netto_i_vat_w_jej_stawce():
    """Zamówienie: 23% netto 4500,00, VAT 1035,00; 8% netto 307500,00, VAT 24600,00. Zaliczka 30000,00
    brutto w 8%: K_P = 30000 × 8 / 108 = 2222,22, netto 27777,78. ROZ: 23% bez zmian (4500,00, VAT 1035,00);
    8%: netto 307500,00 − 27777,78 = 279722,22, VAT 24600,00 − 2222,22 = 22377,78, brutto 302100,00.
    Razem brutto ROZ 307635,00, VAT ROZ 23412,78 = 25635,00 − 2222,22, czyli to, co ustawa każe odjąć."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE_DWIE_STAWKI,
        rozliczone_zaliczki=(
            ZaliczkaRozliczana(
                numer="ZAL/2026/1",
                nr_ksef=None,
                zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("30000.00"), stawka="8", data_otrzymania=date(2026, 3, 10)),
            ),
        ),
    )
    assert dane.sumy_per_stawka() == {
        "23": (Decimal("4500.00"), Decimal("1035.00")),
        "8": (Decimal("279722.22"), Decimal("22377.78")),
    }
    assert dane.brutto == Decimal("307635.00")
    # Przychód w KPiR to pełne netto zamówienia, zaliczka go nie zmniejsza (art. 14 ust. 3 pkt 1 PIT).
    assert dane.netto_do_przychodu == Decimal("312000.00")
    xml = buduj_fa3(dane)
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:P_13_1", namespaces=_NS) == "4500.00"
    assert fa.findtext("f:P_14_1", namespaces=_NS) == "1035.00"
    assert fa.findtext("f:P_13_2", namespaces=_NS) == "279722.22"
    assert fa.findtext("f:P_14_2", namespaces=_NS) == "22377.78"
    assert fa.findtext("f:P_15", namespaces=_NS) == "307635.00"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_roz_odmawia_gdy_zaliczka_przekracza_zamowienie_w_swojej_stawce():
    """Zaliczka 30000,00 brutto w 5%: zamówienie nie ma stawki 5%. K_P = 30000 × 5 / 105 = 1428,57, netto
    28571,43, a netto 5% zamówienia to 0. Wynik 0 − 28571,43 < 0: program odmawia, nie przesuwa kwoty między stawkami."""
    zaliczka = ZaliczkaRozliczana(
        numer="ZAL/2026/1",
        nr_ksef=None,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("30000.00"), stawka="5", data_otrzymania=date(2026, 3, 10)),
    )
    with pytest.raises(ValueError, match="Zaliczki w stawce 5"):
        podsumuj_rozliczenie(_ZAMOWIENIE_DWIE_STAWKI, (zaliczka,), date(2026, 4, 30), nabywca_podatnik=True)


# --- ROZ na zaliczce po korekcie: stan z XML KOR_ZAL -------------------------------


def test_roz_odlicza_zaliczke_po_korekcie_kor_zal_z_xml(conn, tmp_path):
    """Zaliczka 20000,00 zł brutto przy 8% skorygowana KOR_ZAL do 30000,00 zł (ta sama stawka).
    ROZ rozlicza stan PO korekcie, z XML KOR_ZAL, a nie 20000,00 sprzed korekty. Numer i numer
    KSeF w rozliczeniu to zaliczka ZAL, nie jej korekta. Liczby jak w test_roz_odejmuje_zaliczke_netto_i_vat_w_jej_stawce."""
    zal_id = _wystawiona_zaliczka(
        conn,
        tmp_path,
        data_otrzymania="2026-03-10",
        data_wystawienia="2026-03-10",
        kwota="20000.00",
        stawka="8",
        pozycje=_ZAMOWIENIE_DWIE_STAWKI,
        nr_ksef=_NR_KSEF_ZAL_KOR,
    )
    zbuduj = faktury_korekta.przygotuj_korekte_zaliczki(
        faktury_odtworz.odtworz_z_bazy(conn, zal_id),
        nr_ksef_korygowanej=_NR_KSEF_ZAL_KOR,
        nowa_kwota_zaplaty=Decimal("30000.00"),
        przyczyna="Zaniżona kwota zaliczki",
        typ_korekty=2,
        data_wystawienia=date(2026, 4, 2),
        termin_platnosci=None,
        okres_obowiazku="2026-03",
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 4, 2),
    )
    kor = zarezerwuj_numer(conn, 2026, "FK", koryguje_fakture_id=zal_id, typ_korekty=2)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', koryguje_fakture_id = ?, typ_korekty = 2, "
        "data_wystawienia = '2026-04-02', data_sprzedazy = '2026-03-10', nr_ksef = ? WHERE id = ?",
        (zal_id, "1234563218-20260402-FEDCBA654321-CD", kor.id),
    )
    # Korekta ma w bazie te same wiersze co XML: po korekcie i przed (stan_przed), jak zapisuje `wystaw`.
    dane_kor = zbuduj(kor.numer)
    for lp, p in enumerate(dane_kor.pozycje, start=1):
        conn.execute(
            "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
            "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (
                kor.id,
                lp,
                p.nazwa,
                str(p.ilosc),
                p.jm,
                str(p.cena_netto),
                str(p.wartosc_netto),
                p.stawka_vat,
                str(p.kwota_vat(dane_kor.data_sprzedazy)),
                str(p.wartosc_brutto(dane_kor.data_sprzedazy)),
                1 if p.stan_przed else 0,
            ),
        )
    _zapisz_xml(conn, tmp_path, kor.id, dane_kor)

    (zaliczka,) = faktury_uslugi.zaliczki_do_rozliczenia(conn, (zal_id,))
    assert zaliczka.numer == "ZAL/2026/1"
    assert zaliczka.nr_ksef == _NR_KSEF_ZAL_KOR
    assert zaliczka.zaliczka.kwota_zaplaty == Decimal("30000.00")
    assert zaliczka.zaliczka.stawka == "8"
    # Po korekcie rozliczenie jest dozwolone (odmowa z poprzednich wersji została zdjęta).
    faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, "ROZ", (zal_id,), nabywca_nip="1111111111")
    roz = DaneFaktury(
        jst=False, gv=False,
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE_DWIE_STAWKI,
        rozliczone_zaliczki=(zaliczka,),
    )
    assert roz.sumy_per_stawka() == {
        "23": (Decimal("4500.00"), Decimal("1035.00")),
        "8": (Decimal("279722.22"), Decimal("22377.78")),
    }
    assert roz.brutto == Decimal("307635.00")


def test_korekta_zaliczki_po_rozliczeniu_odmawia_i_wskazuje_kor_roz(conn, tmp_path, cfg):
    zal_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10", nr_ksef=_NR_KSEF_ZAL_KOR
    )
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', nr_ksef = ? WHERE id = ?",
        ("1234563218-20260430-0A0B0C0D0E0F-EF", roz.id),
    )
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz.id, zal_id)
    )
    with pytest.raises(FakturyError, match="korektę faktury rozliczeniowej \\(KOR_ROZ\\)"):
        faktury_uslugi._przygotuj_korekte(
            cfg,
            conn,
            numer_korygowanej="ZAL/2026/1",
            nowe_netto=None,
            nowa_kwota_zaplaty=Decimal("30000.00"),
            przyczyna="Zaniżona kwota zaliczki",
            typ_korekty=2,
            data_wystawienia=date(2026, 4, 2),
            dzisiaj=date(2026, 4, 2),
            termin_platnosci=None,
        )


def test_korekta_zaliczki_odmawia_gdy_rozliczenie_ma_nierozstrzygnieta_wysylke(conn, tmp_path, cfg):
    """C202#5: ROZ po utraconej odpowiedzi KSeF stoi w `robocza` z otwartą próbą, a mogła zostać przyjęta. Korekta
    zaliczki 1230,00 zł brutto do 615,00 zł zmieniłaby o -500,00 zł netto kwotę, którą ROZ już odjęło. Odmowa ma paść
    przed numerem, z kodem nierozstrzygniętej wysyłki na ROZ."""
    zal_id = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10", nr_ksef=_NR_KSEF_ZAL
    )
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz.id, zal_id)
    )
    conn.execute("INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')", (roz.id,))

    with pytest.raises(KsefError) as blad:
        faktury_uslugi._przygotuj_korekte(
            cfg,
            conn,
            numer_korygowanej="ZAL/2026/1",
            nowe_netto=None,
            nowa_kwota_zaplaty=Decimal("615.00"),
            przyczyna="Zaniżona kwota zaliczki",
            typ_korekty=2,
            data_wystawienia=date(2026, 4, 2),
            dzisiaj=date(2026, 4, 2),
            termin_platnosci=None,
        )
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"
    assert "ROZ/2026/1" in str(blad.value)
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy WHERE seria = 'FK'").fetchone()[0] == 0


def test_odtworzenie_roz_bierze_identyfikacje_zaliczki_z_xml(conn, tmp_path):
    """ZAL wystawiona bez numeru KSeF i rozliczona ROZ: XML niesie NrKSeFZN=1 i NrFaZaliczkowej.
    Potem zaliczka dostaje numer KSeF (dosyłka). Odtworzenie ROZ z bazy ma dalej dawać NrKSeFZN,
    bo ROZ wystawiono bez numeru: inaczej PDF i KOR_ROZ nie odtwarzają tego samego dokumentu.
    Kwoty idą z zaliczki: 1230,00 zł brutto, K_P = 1230 × 23 / 123 = 230,00 zł."""
    zal_id = _wystawiona_zaliczka(conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10")
    _zapisz_xml(conn, tmp_path, zal_id, _zal())
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (roz.id,))
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Projekt instalacji', '1', 'szt.', '3000.00', '3000.00', '23', '690.00', '3690.00', 0, 0)",
        (roz.id,),
    )
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)",
        (roz.id, zal_id),
    )
    bez_ksef = ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=None, zaliczka=_ZALICZKA)
    _zapisz_xml(conn, tmp_path, roz.id, _roz((bez_ksef,)))
    # Dosyłka: zaliczka dostaje numer KSeF już po wystawieniu ROZ.
    conn.execute("UPDATE faktura_sprzedazy SET nr_ksef = ? WHERE id = ?", (_NR_KSEF_ZAL, zal_id))

    odtworzone = faktury_odtworz.odtworz_z_bazy(conn, roz.id)

    (rozliczana,) = odtworzone.rozliczone_zaliczki
    assert rozliczana.nr_ksef is None
    assert rozliczana.numer == "ZAL/2026/1"
    assert rozliczana.zaliczka.kwota_zaplaty == Decimal("1230.00")
    zaliczka_xml = etree.fromstring(buduj_fa3(odtworzone)).find("f:Fa/f:FakturaZaliczkowa", _NS)
    assert zaliczka_xml.findtext("f:NrKSeFZN", namespaces=_NS) == "1"
    assert zaliczka_xml.find("f:NrKSeFFaZaliczkowej", _NS) is None


def test_korekta_roz_zachowuje_kolejnosc_zaliczek_z_xml(conn, tmp_path, cfg):
    """ROZ rozlicza dwie zaliczki podane w kolejności malejącej: ZAL/2026/2 przed ZAL/2026/1. Jej XML niesie
    `FakturaZaliczkowa` w tej kolejności, a odtworzenie paruje z nią wiersze `rozliczenie_zaliczki` po `rowid`.
    Korekta ROZ (KOR_ROZ) ma zapisać zaliczki w tej samej kolejności. Posortowane po id przestawiłyby pary:
    odtworzenie KOR_ROZ przypięłoby numer KSeF ZAL/2026/2 do ZAL/2026/1.
    Liczby policzone ręcznie: zamówienie 3000,00 zł netto przy 23 % (brutto 3690,00). Dwie zaliczki po 1230,00 zł
    brutto (netto 1000,00, VAT 230,00 każda). ROZ: netto 3000,00 − 2000,00 = 1000,00, VAT 690,00 − 460,00 = 230,00,
    do zapłaty 3690,00 − 2460,00 = 1230,00. KOR_ROZ zmniejsza zamówienie do 2500,00 zł netto, zaliczki zostają."""
    nr_ksef_druga = "1234563218-20260310-ABCDEF654321-CD"
    zal_pierwsza = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10", nr_ksef=_NR_KSEF_ZAL
    )
    zal_druga = _wystawiona_zaliczka(
        conn, tmp_path, data_otrzymania="2026-03-10", data_wystawienia="2026-03-10", nr_ksef=nr_ksef_druga
    )
    numer_pierwsza = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zal_pierwsza,)).fetchone()[0]
    numer_druga = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zal_druga,)).fetchone()[0]
    _zapisz_xml(conn, tmp_path, zal_pierwsza, replace(_zal(), numer=numer_pierwsza))
    _zapisz_xml(conn, tmp_path, zal_druga, replace(_zal(), numer=numer_druga))

    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = '2026-04-30', "
        "data_sprzedazy = '2026-04-30', sprzedawca_nip = '1234563218', nabywca_nip = '1111111111', "
        "nabywca_nazwa = 'Nabywca Testowy', tryb_vat = 'vat', netto = '1000.00', vat = '230.00', "
        "brutto = '1230.00', netto_przychodu = '3000.00', nr_ksef = ? WHERE id = ?",
        ("1234563218-20260430-0A0B0C0D0E0F-EF", roz.id),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
        "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Projekt instalacji', '1', 'szt.', '3000.00', '3000.00', '23', '690.00', '3690.00', 0, 0)",
        (roz.id,),
    )
    for zal_id in (zal_druga, zal_pierwsza):
        conn.execute(
            "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz.id, zal_id)
        )
    _zapisz_xml(
        conn,
        tmp_path,
        roz.id,
        _roz(
            (
                ZaliczkaRozliczana(numer=numer_druga, nr_ksef=nr_ksef_druga, zaliczka=_ZALICZKA),
                ZaliczkaRozliczana(numer=numer_pierwsza, nr_ksef=_NR_KSEF_ZAL, zaliczka=_ZALICZKA),
            )
        ),
    )
    rv_model.zasilanie_sprzedaz(conn, roz.id)

    odtworzona = faktury_odtworz.odtworz_z_bazy(conn, roz.id)
    assert [(z.numer, z.nr_ksef) for z in odtworzona.rozliczone_zaliczki] == [
        (numer_druga, nr_ksef_druga),
        (numer_pierwsza, _NR_KSEF_ZAL),
    ]

    plan = faktury_uslugi._przygotuj_korekte(
        cfg,
        conn,
        numer_korygowanej=roz.numer,
        nowe_netto={1: Decimal("2500.00")},
        nowa_kwota_zaplaty=None,
        przyczyna="Zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=date(2026, 5, 4),
        termin_platnosci=None,
        dzisiaj=date(2026, 5, 4),
        kpir=False,
    )
    # `wystaw` zapisuje `plan.zaliczki_ids` w tej kolejności, więc rowid wierszy KOR_ROZ idzie jak w ROZ.
    assert plan.zaliczki_ids == (zal_druga, zal_pierwsza)


# --- ROZ z poprzedniej reguły: kwoty stawek i P_15 czyta się z XML (migracja 0433) ---------------
#
# Zamówienie 1000,00 zł netto przy 23 % i 1000,00 zł netto przy 8 %, zaliczka 1230,00 zł brutto w 23 %.
# Do zapłaty 2310,00 − 1230,00 = 1080,00 zł. Poprzednia reguła dzieliła tę kwotę proporcją brutto zamówienia:
# 23 % dostaje 1080,00 × 1230,00 / 2310,00 = 575,06 zł, 8 % reszty 504,94 zł. Netto i VAT wynikają z brutto:
# 23 %: 575,06 / 1,23 = 467,53 zł netto, VAT 107,53 zł; 8 %: 504,94 / 1,08 = 467,54 zł netto, VAT 37,40 zł.
# Program po zmianie reguły tych kwot nie wylicza, więc test wpisuje je do XML jak zapisała je poprzednia wersja.
_ZAMOWIENIE_1000_23_I_8 = (
    PozycjaFaktury(nazwa="Usługa A", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("1000.00"), stawka_vat="23"),
    PozycjaFaktury(nazwa="Usługa B", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("1000.00"), stawka_vat="8"),
)
_NR_KSEF_ROZ_STARA = "1234563218-20260430-ABCDEF654321-AB"


def _roz_starej_reguly(conn, tmp_path: Path) -> int:
    """ROZ wystawiona poprzednią wersją programu: XML z kwotami tamtej reguły i `regula_sum = 1`. Zaliczka
    1230,00 zł z numerem KSeF, rozliczona w całości."""
    zal_id = _wystawiona_zaliczka(
        conn,
        tmp_path,
        data_otrzymania="2026-03-10",
        data_wystawienia="2026-03-10",
        pozycje=_ZAMOWIENIE_1000_23_I_8,
        nr_ksef=_NR_KSEF_ZAL,
    )
    zal_numer, zal_nr_ksef = conn.execute(
        "SELECT numer, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (zal_id,)
    ).fetchone()
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = '2026-04-30', "
        "data_sprzedazy = '2026-04-30', sprzedawca_nip = '1234563218', nabywca_nip = '1111111111', "
        "nabywca_nazwa = 'Nabywca Testowy', tryb_vat = 'vat', netto = '935.07', vat = '144.93', "
        "brutto = '1080.00', netto_przychodu = '2000.00', nr_ksef = ?, regula_sum = 1 WHERE id = ?",
        (_NR_KSEF_ROZ_STARA, roz.id),
    )
    for lp, p in enumerate(_ZAMOWIENIE_1000_23_I_8, start=1):
        conn.execute(
            "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, "
            "wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)",
            (
                roz.id,
                lp,
                p.nazwa,
                str(p.ilosc),
                p.jm,
                str(p.cena_netto),
                str(p.wartosc_netto),
                p.stawka_vat,
                str(p.kwota_vat(date(2026, 4, 30))),
                str(p.wartosc_brutto(date(2026, 4, 30))),
            ),
        )
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz.id, zal_id)
    )
    dane = DaneFaktury(
        jst=False,
        gv=False,
        numer=roz.numer,
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE_1000_23_I_8,
        rozliczone_zaliczki=(
            ZaliczkaRozliczana(
                numer=zal_numer,
                nr_ksef=zal_nr_ksef,
                zaliczka=DaneZaliczki(
                    kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10)
                ),
            ),
        ),
    )
    # Nowa reguła wylicza całe 23 % jako zapłacone, więc w XML zostaje tylko 8 %. Starą kwotę 23 % dopisuje się ręcznie.
    root = etree.fromstring(buduj_fa3(dane))
    fa = root.find("f:Fa", _NS)
    fa.find("f:P_13_2", _NS).text = "467.54"
    fa.find("f:P_14_2", _NS).text = "37.40"
    fa.find("f:P_15", _NS).text = "1080.00"
    grupa_23 = etree.Element(f"{{{_NS_MAIN}}}P_13_1")
    grupa_23.text = "467.53"
    vat_23 = etree.Element(f"{{{_NS_MAIN}}}P_14_1")
    vat_23.text = "107.53"
    p13_2 = fa.find("f:P_13_2", _NS)
    p13_2.addprevious(grupa_23)
    p13_2.addprevious(vat_23)
    sciezka = tmp_path / f"faktura-{roz.id}.xml"
    sciezka.write_bytes(etree.tostring(root, xml_declaration=True, encoding="UTF-8"))
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(sciezka), roz.id))
    return roz.id


def test_roz_starej_reguly_ma_w_rejestrze_kwoty_z_xml(conn, tmp_path):
    roz_id = _roz_starej_reguly(conn, tmp_path)
    odtworzona = faktury_odtworz.odtworz_z_bazy(conn, roz_id)
    assert odtworzona.sumy_per_stawka() == {
        "23": (Decimal("467.53"), Decimal("107.53")),
        "8": (Decimal("467.54"), Decimal("37.40")),
    }
    assert odtworzona.brutto == Decimal("1080.00")
    rv_model.zasilanie_sprzedaz(conn, roz_id)
    wiersz = conn.execute(
        "SELECT k_17, k_18, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (roz_id,)
    ).fetchone()
    # Rejestr niesie kwoty z XML: 8 % w K_17 i K_18, 23 % w K_19 i K_20.
    assert tuple(wiersz) == ("467.54", "37.40", "467.53", "107.53")


def test_roz_starej_reguly_daje_sie_skorygowac(conn, tmp_path):
    roz_id = _roz_starej_reguly(conn, tmp_path)
    korygowana = faktury_odtworz.odtworz_z_bazy(conn, roz_id)
    faktury_odtworz.sprawdz_odtworzenie(korygowana, (tmp_path / f"faktura-{roz_id}.xml").read_bytes())
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana,
        nr_ksef_korygowanej=_NR_KSEF_ROZ_STARA,
        nowe_netto={2: Decimal("1100.00")},
        przyczyna="Zmiana wartości usługi B",
        typ_korekty=2,
        data_wystawienia=date(2026, 5, 4),
        termin_platnosci=None,
        okres_obowiazku="2026-04",
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 5, 4),
    )
    korekta = zbuduj("FK/2026/1")
    # Korekta podnosi 8 % o 100,00 zł netto i 8,00 zł VAT. Przed korektą do zapłaty zostało 1080,00 zł z XML.
    assert korekta.kwota_przed_korekty == Decimal("1080.00")
    assert korekta.sumy_per_stawka() == {"8": (Decimal("100.00"), Decimal("8.00"))}
    assert korekta.brutto == Decimal("108.00")
