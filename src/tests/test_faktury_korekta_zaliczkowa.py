"""Korekty faktur zaliczkowych i rozliczeniowych (KOR_ZAL, KOR_ROZ) — treść, XML i odtworzenie.

Stan przed korektą jest w XML (`P_15ZK`, `StanPrzed` i `StanPrzedZ`), więc odtworzenie
czyta go stamtąd i bajt w bajt sprawdza zgodność (`sprawdz_odtworzenie`).

Rachunki (kwoty zapłaty brutto 1230,00 przy 23%: netto 1000,00, VAT 230,00):
- KOR_ZAL: zaliczka 1230,00 -> 615,00 daje różnicę netto -500,00, VAT -115,00, brutto -615,00.
- KOR_ROZ: zamówienie 3000,00 netto -> 2500,00, zaliczka 1230,00 zostaje; różnica netto -500,00,
  VAT -115,00; pozostało do zapłaty przed korektą (`P_15ZK`) 2460,00.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

import eliczydlo
from eliczydlo.bledy import FakturyError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury import korekta as faktury_korekta
from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3
from eliczydlo.faktury.model import (
    DaneFaktury,
    DaneKorekty,
    DaneZaliczki,
    Podmiot,
    PodmiotTrzeci,
    PozycjaFaktury,
    ZaliczkaRozliczana,
    podsumuj_korekte_zaliczki,
)
from eliczydlo.faktury.odtworz import dane_z_fa3, sprawdz_odtworzenie
from eliczydlo.faktury.wystaw import _sprawdz_zgodnosc_serii

_NS = {"f": _NS_MAIN}
_XSD = Path(eliczydlo.__file__).resolve().parent / "core" / "schematy_xsd" / "schemat_FA(3)_v1-0E.xsd"

_DATA_ZAL = date(2026, 3, 10)
_KSEF_ZAL = "1122003017-20260310-1A2B3C400000-11"
_KSEF_ROZ = "1122003017-20260402-8B7671800000-23"
_DATA_KOR = date(2026, 4, 2)


def _podmiot(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _zamowienie_netto(cena: str) -> PozycjaFaktury:
    return PozycjaFaktury(
        nazwa="Projekt instalacji",
        ilosc=Decimal("1"),
        jm="szt.",
        cena_netto=Decimal(cena),
        stawka_vat="23",
    )


def _para(przed: PozycjaFaktury, po: PozycjaFaktury) -> tuple[PozycjaFaktury, ...]:
    """Wiersze korekty w kolejności FA(3): najpierw stan przed, potem po korekcie."""
    return (replace(przed, stan_przed=True), po)


def _faktura_zal(zaliczka: DaneZaliczki) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="ZAL/2026/1",
        data_wystawienia=_DATA_ZAL,
        data_sprzedazy=zaliczka.data_otrzymania,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=(_zamowienie_netto("1000.00"),),
        zaliczka=zaliczka,
    )


def _kor_zal(nowa_kwota: str) -> DaneFaktury:
    przed = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL)
    po = DaneZaliczki(kwota_zaplaty=Decimal(nowa_kwota), stawka="23", data_otrzymania=_DATA_ZAL)
    zamowienie = _zamowienie_netto("1000.00")
    return DaneFaktury(
        jst=False, gv=False,
        numer="FK/2026/1",
        data_wystawienia=_DATA_KOR,
        data_sprzedazy=_DATA_ZAL,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_para(zamowienie, zamowienie),
        zaliczka=po,
        korekta=DaneKorekty(
            przyczyna="Zmiana wysokosci zaliczki",
            typ=2,
            data_wystawienia_korygowanej=_DATA_ZAL,
            numer_korygowanej="ZAL/2026/1",
            nr_ksef_korygowanej=_KSEF_ZAL,
            rodzaj_korygowanej="ZAL",
            zaliczka_przed=przed,
        ),
    )


def _zaliczka_do_rozliczenia() -> ZaliczkaRozliczana:
    return ZaliczkaRozliczana(
        numer="ZAL/2026/1",
        nr_ksef=None,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL),
    )


def _kor_roz() -> DaneFaktury:
    przed = _zamowienie_netto("3000.00")
    po = replace(przed, cena_netto=Decimal("2500.00"))
    return DaneFaktury(
        jst=False, gv=False,
        numer="FK/2026/2",
        data_wystawienia=_DATA_KOR,
        data_sprzedazy=_DATA_KOR,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_para(przed, po),
        rozliczone_zaliczki=(_zaliczka_do_rozliczenia(),),
        korekta=DaneKorekty(
            przyczyna="Zmiana wartosci uslugi",
            typ=2,
            data_wystawienia_korygowanej=_DATA_KOR,
            numer_korygowanej="ROZ/2026/1",
            nr_ksef_korygowanej=_KSEF_ROZ,
            rodzaj_korygowanej="ROZ",
            # Pozostało do zapłaty przed korektą (3000 netto w 23 % = 3690 brutto, minus zaliczka 1230).
            kwota_przed=Decimal("2460.00"),
        ),
    )


# --- treść: różnice sum i P_15ZK ---------------------------------------------


def test_korekta_zaliczki_sumy_sa_roznica_zaliczki_po_i_przed():
    dane = _kor_zal("615.00")
    assert dane.netto == Decimal("-500.00")
    assert dane.vat == Decimal("-115.00")
    assert dane.brutto == Decimal("-615.00")
    assert dane.kwota_przed_korekty == Decimal("1230.00")


def test_podsumuj_korekte_zaliczki_odmawia_zmiany_stawki():
    przed = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL)
    po = DaneZaliczki(kwota_zaplaty=Decimal("615.00"), stawka="8", data_otrzymania=_DATA_ZAL)
    with pytest.raises(ValueError, match="stawki"):
        podsumuj_korekte_zaliczki(po, przed, (_zamowienie_netto("1000.00"),), _DATA_ZAL, nabywca_podatnik=True)


def test_korekta_roz_sumy_sa_roznica_pozycji_a_zaliczka_zostaje():
    dane = _kor_roz()
    assert dane.netto == Decimal("-500.00")
    assert dane.vat == Decimal("-115.00")
    assert dane.brutto == Decimal("-615.00")
    assert dane.netto_do_przychodu == Decimal("-500.00")
    assert dane.kwota_przed_korekty == Decimal("2460.00")


def test_korekta_zaliczki_bez_stanu_przed_albo_z_nim_w_zlym_rodzaju_jest_odmowa():
    przed = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL)
    with pytest.raises(ValueError, match="stan zaliczki"):
        DaneKorekty(
            przyczyna="x", typ=2, data_wystawienia_korygowanej=_DATA_ZAL,
            numer_korygowanej="ZAL/2026/1", nr_ksef_korygowanej="KSEF-1",
            rodzaj_korygowanej="ZAL", zaliczka_przed=None,
        )
    with pytest.raises(ValueError, match="stan zaliczki"):
        DaneKorekty(
            przyczyna="x", typ=2, data_wystawienia_korygowanej=_DATA_ZAL,
            numer_korygowanej="FV/2026/1", nr_ksef_korygowanej="KSEF-1",
            rodzaj_korygowanej="VAT", zaliczka_przed=przed,
        )


def test_korekta_zaliczki_bez_nowej_zaliczki_jest_odmowa():
    dane = _kor_zal("615.00")
    with pytest.raises(ValueError, match="KOR_ZAL"):
        replace(dane, zaliczka=None)


def _roz_oryginal() -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="ROZ/2026/1",
        data_wystawienia=_DATA_KOR,
        data_sprzedazy=_DATA_KOR,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=(_zamowienie_netto("3000.00"),),
        rozliczone_zaliczki=(_zaliczka_do_rozliczenia(),),
    )


def test_przygotuj_korekte_zaliczki_daje_kor_zal_z_roznica_i_przechodzi_xsd():
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL))
    zbuduj = faktury_korekta.przygotuj_korekte_zaliczki(
        korygowana,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="Zmiana wysokosci zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-03",
    )
    dane = zbuduj("FK/2026/1")
    assert dane.korekta.rodzaj_korygowanej == "ZAL"
    assert dane.korekta.zaliczka_przed.kwota_zaplaty == Decimal("1230.00")
    assert dane.zaliczka.kwota_zaplaty == Decimal("615.00")
    assert dane.brutto == Decimal("-615.00")
    # Zamówienie bez zmian: wiersz przed (StanPrzed) i po, z tą samą wartością.
    assert [p.stan_przed for p in dane.pozycje] == [True, False]
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(buduj_fa3(dane))


def test_korekta_zaliczki_dziedziczy_znaczniki_jst_i_podmiot3():
    """C025#4 (luka r10): KOR_ZAL dziedziczy JST i Podmiot3 z zaliczki, bo dotyczy tej samej sprzedaży i odbiorcy.
    Ręcznie: zaliczka 1230,00 zł brutto (1000,00 zł netto) zmienia się na 615,00 zł; znaczniki zostają bez zmian."""
    podmiot = PodmiotTrzeci(rola=8, nip="1234567890", nazwa="Szkoła Podstawowa Testowa")
    korygowana = replace(
        _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL)),
        jst=True,
        podmiot3=(podmiot,),
    )
    zbuduj = faktury_korekta.przygotuj_korekte_zaliczki(
        korygowana,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="Zmiana wysokosci zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-03",
    )
    dane = zbuduj("FK/2026/1")
    assert (dane.jst, dane.gv) == (True, False)
    assert dane.podmiot3 == (podmiot,)
    xml = etree.fromstring(buduj_fa3(dane))
    assert xml.find(".//f:Podmiot2/f:JST", _NS).text == "1"
    assert xml.find(".//f:Podmiot2/f:GV", _NS).text == "2"
    assert len(xml.findall(".//f:Podmiot3", _NS)) == 1


def test_przygotuj_korekte_zaliczki_odmawia_braku_zmiany_i_obnizenia_z_typem_1():
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL))

    def proba(kwota: str, typ: int = 2):
        return faktury_korekta.przygotuj_korekte_zaliczki(
            korygowana,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowa_kwota_zaplaty=Decimal(kwota),
            przyczyna="x",
            typ_korekty=typ,
            data_wystawienia=_DATA_KOR,
            termin_platnosci=None,
            okres_obowiazku="2026-03",
        )

    with pytest.raises(FakturyError, match="nie ma czego"):
        proba("1230.00")
    with pytest.raises(FakturyError, match="ujemna"):
        proba("-1.00")
    with pytest.raises(FakturyError, match="TypKorekty=1"):
        proba("615.00", typ=1)


def test_zwrot_calej_zaliczki_do_zera_jest_korekta_a_nie_odmowa():
    """Zaliczka 12300,00 zł brutto (23 %) zwrócona w całości: nowa kwota 0,00 to KOR_ZAL, nie odmowa.
    Rachunek ręczny: netto 12300,00 / 1,23 = 10000,00; VAT 12300,00 - 10000,00 = 2300,00.
    Różnica: P_15 = -12300,00, netto -10000,00, VAT -2300,00. Stan po zaliczka 0,00; odtworzenie z XML bajt w bajt."""
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("12300.00"), stawka="23", data_otrzymania=_DATA_ZAL))
    dane = faktury_korekta.przygotuj_korekte_zaliczki(
        korygowana,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowa_kwota_zaplaty=Decimal("0.00"),
        przyczyna="Rezygnacja z zamówienia, zwrot zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-03",
    )("FK/2026/3")
    assert dane.zaliczka.kwota_zaplaty == Decimal("0.00")
    assert dane.netto == Decimal("-10000.00")
    assert dane.vat == Decimal("-2300.00")
    xml = buduj_fa3(dane)
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:P_15", namespaces=_NS) == "-12300.00"
    assert fa.findtext("f:P_15ZK", namespaces=_NS) == "12300.00"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)
    odtworzona = dane_z_fa3(xml, zalacznik_15_wierszy=[False, False], usluga_budowlana=False)
    assert odtworzona.zaliczka.kwota_zaplaty == Decimal("0.00")
    sprawdz_odtworzenie(odtworzona, xml)


def _podwyzka_zal(przyczyna_od_wystawienia, data_przyczyny=None):
    """ZAL 1230,00 zł z 10.03.2026 podniesiona do 2460,00 zł korektą z 02.04.2026 (inny miesiąc, TypKorekty=2)."""
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL))
    return faktury_korekta.przygotuj_korekte_zaliczki(
        korygowana,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowa_kwota_zaplaty=Decimal("2460.00"),
        przyczyna="Zwiększenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-03",
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
    )


def test_podwyzka_z_innego_miesiaca_bez_wskazania_przyczyny_odmawia():
    with pytest.raises(FakturyError, match="nie zgaduje") as blad:
        _podwyzka_zal(None)
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_podwyzka_z_innego_miesiaca_przyczyna_od_wystawienia_wskazuje_typ_1():
    with pytest.raises(FakturyError, match="TypKorekty=1") as blad:
        _podwyzka_zal(True)
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "JPK_V7" not in str(blad.value)


def test_podwyzka_z_innego_miesiaca_nowa_przyczyna_idzie_korekta():
    dane = _podwyzka_zal(False, data_przyczyny=_DATA_KOR)("FK/2026/4")
    assert dane.zaliczka.kwota_zaplaty == Decimal("2460.00")
    assert dane.korekta.typ == 2


def test_podwyzka_nowa_przyczyna_bez_daty_odmawia_z_pytaniem_o_date():
    """Przy przyczynie późniejszej program pyta o datę jej powstania, nie zgaduje okresu."""
    with pytest.raises(FakturyError, match="Podaj datę") as blad:
        _podwyzka_zal(False)
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_podwyzka_nowa_przyczyna_w_miesiacu_obowiazku_wskazuje_typ_1():
    """Przyczyna powstała w marcu, czyli w miesiącu obowiązku zaliczki (10.03), a korekta jest w kwietniu:
    podwyżka należy do okresu obowiązku, więc program odmawia i wskazuje TypKorekty=1."""
    with pytest.raises(FakturyError, match="TypKorekty=1") as blad:
        _podwyzka_zal(False, data_przyczyny=date(2026, 3, 25))
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "2026-03-25" in str(blad.value)


@pytest.mark.parametrize("data_przyczyny", [date(2026, 3, 9), date(2026, 4, 3)])
def test_podwyzka_nowa_przyczyna_poza_zakresem_faktury_i_korekty_odmawia(data_przyczyny):
    """Przyczyna musi powstać między wystawieniem faktury (10.03) a wystawieniem korekty (02.04)."""
    with pytest.raises(FakturyError, match="mieścić się między") as blad:
        _podwyzka_zal(False, data_przyczyny=data_przyczyny)
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def _fv_zamowienie(data_wystawienia: date, data_sprzedazy: date) -> DaneFaktury:
    return DaneFaktury(
        jst=False,
        gv=False,
        numer="FV/2026/1",
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=(_zamowienie_netto("1000.00"),),
    )


def test_podwyzka_FV_porownuje_z_obowiazkiem_sprzedazy_a_nie_z_wystawieniem():
    """FV wystawiona 02.04.2026 z dostawą 10.03.2026: obowiązek to marzec. Korekta 10.04.2026 podwyższająca
    jest w innym miesiącu niż obowiązek, więc program pyta o przyczynę. Porównanie z wystawieniem (kwiecień = kwiecień)
    przepuściłoby ją bez pytania."""
    fv = _fv_zamowienie(data_wystawienia=_DATA_KOR, data_sprzedazy=_DATA_ZAL)
    with pytest.raises(FakturyError, match="nie zgaduje") as blad:
        faktury_korekta.przygotuj_korekte(
            fv,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowe_netto={1: Decimal("1100.00")},
            przyczyna="Zmiana ceny",
            typ_korekty=2,
            data_wystawienia=date(2026, 4, 10),
            termin_platnosci=None,
            okres_obowiazku="2026-03",
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_podwyzka_FV_przyczyna_w_miesiacu_korekty_idzie_korekta_typ_2():
    """Ta sama FV: przyczyna powstała 05.04.2026, czyli w miesiącu korekty, więc korekta TypKorekty=2 jest właściwa."""
    fv = _fv_zamowienie(data_wystawienia=_DATA_KOR, data_sprzedazy=_DATA_ZAL)
    zbuduj = faktury_korekta.przygotuj_korekte(
        fv,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="Zmiana ceny",
        typ_korekty=2,
        data_wystawienia=date(2026, 4, 10),
        termin_platnosci=None,
        okres_obowiazku="2026-03",
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 4, 5),
    )
    dane = zbuduj("FK/2026/5")
    assert dane.korekta.typ == 2


@pytest.mark.parametrize(
    "ilosc, cena_przed, netto_po, cena_oczekiwana",
    [
        # Ręcznie: cena = netto po / ilość, zaokrąglona do 8 miejsc, potem bez zer na końcu (min. 2 miejsca).
        ("1", "1000.00", "900.00", "900.00"),
        ("4", "1000.00", "1000.00", "250.00"),
        ("3", "1000.00", "100.00", "33.33333333"),
        ("8", "1000.00", "0.10", "0.0125"),
    ],
)
def test_cena_po_korekcie_ma_najkrotszy_zapis_zwykly(ilosc, cena_przed, netto_po, cena_oczekiwana):
    """Cena w korekcie nie niesie zer na końcu (`900.00`, nie `900.00000000`). Wartość netto pozycji
    zostaje ta sama co przed skróceniem, bo skrócenie dotyczy tylko zapisu."""
    przed = replace(_zamowienie_netto(cena_przed), ilosc=Decimal(ilosc))
    fv = replace(_fv_zamowienie(data_wystawienia=_DATA_ZAL, data_sprzedazy=_DATA_ZAL), pozycje=(przed,))
    zbuduj = faktury_korekta.przygotuj_korekte(
        fv,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowe_netto={1: Decimal(netto_po)},
        przyczyna="Zmiana ceny",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-03",
    )
    dane = zbuduj("FK/2026/8")
    assert str(dane.pozycje[1].cena_netto) == cena_oczekiwana
    assert dane.pozycje[1].wartosc_netto == Decimal(netto_po)


def test_przygotuj_korekte_roz_daje_kor_roz_z_roznica_pozycji():
    zbuduj = faktury_korekta.przygotuj_korekte(
        _roz_oryginal(),
        nr_ksef_korygowanej=_KSEF_ROZ,
        nowe_netto={1: Decimal("2500.00")},
        przyczyna="Zmiana wartosci uslugi",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-04",
    )
    dane = zbuduj("FK/2026/2")
    assert dane.korekta.rodzaj_korygowanej == "ROZ"
    assert dane.netto == Decimal("-500.00")
    assert dane.kwota_przed_korekty == Decimal("2460.00")
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(buduj_fa3(dane))


def test_przygotuj_korekte_zaliczki_odmawia_faktury_nie_zaliczkowej():
    with pytest.raises(FakturyError, match="nie jest fakturą zaliczkową"):
        faktury_korekta.przygotuj_korekte_zaliczki(
            _roz_oryginal(),
            nr_ksef_korygowanej=_KSEF_ROZ,
            nowa_kwota_zaplaty=Decimal("615.00"),
            przyczyna="x",
            typ_korekty=2,
            data_wystawienia=_DATA_KOR,
            termin_platnosci=None,
            okres_obowiazku="2026-04",
        )


def test_seria_fk_dla_korekt_i_odmowa_dla_zlej_serii():
    _sprawdz_zgodnosc_serii(_kor_zal("615.00"), "FK", 2)
    _sprawdz_zgodnosc_serii(_kor_roz(), "FK", 2)
    with pytest.raises(FakturyError):
        _sprawdz_zgodnosc_serii(_kor_zal("615.00"), "ZAL", 2)
    with pytest.raises(FakturyError):
        _sprawdz_zgodnosc_serii(_kor_roz(), "ROZ", 2)


# --- XML FA(3): rodzaj, P_15ZK, zamówienie i FakturaZaliczkowa ---------------


def test_fa3_korekty_zaliczki_ma_kor_zal_p15zk_i_wiersze_zamowienia_przed_i_po():
    xml = buduj_fa3(_kor_zal("615.00"))
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:RodzajFaktury", namespaces=_NS) == "KOR_ZAL"
    assert fa.findtext("f:P_15ZK", namespaces=_NS) == "1230.00"
    assert fa.findtext("f:P_15", namespaces=_NS) == "-615.00"
    assert fa.find("f:FaWiersz", _NS) is None
    zamowienie = fa.find("f:Zamowienie", _NS)
    # Zamówienie się nie zmienia, więc wartość to brutto po korekcie (1230,00), a wiersz
    # występuje dwa razy: przed (StanPrzedZ) i po.
    assert zamowienie.findtext("f:WartoscZamowienia", namespaces=_NS) == "1230.00"
    wiersze = zamowienie.findall("f:ZamowienieWiersz", _NS)
    assert len(wiersze) == 2
    assert wiersze[0].find("f:StanPrzedZ", _NS).text == "1"
    assert wiersze[1].find("f:StanPrzedZ", _NS) is None
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_odtworzenie_korekty_zaliczki_zachowuje_stan_przed_i_bajty():
    dane = _kor_zal("615.00")
    xml = buduj_fa3(dane)
    odtworzona = dane_z_fa3(xml, zalacznik_15_wierszy=[False, False], usluga_budowlana=False)
    assert odtworzona.korekta == dane.korekta
    assert odtworzona.zaliczka == dane.zaliczka
    sprawdz_odtworzenie(odtworzona, xml)


def test_fa3_korekty_roz_ma_kor_roz_p15zk_pozostalo_i_fakture_zaliczkowa():
    xml = buduj_fa3(_kor_roz())
    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:RodzajFaktury", namespaces=_NS) == "KOR_ROZ"
    assert fa.findtext("f:P_15ZK", namespaces=_NS) == "2460.00"
    assert fa.findtext("f:FakturaZaliczkowa/f:NrFaZaliczkowej", namespaces=_NS) == "ZAL/2026/1"
    wiersze = fa.findall("f:FaWiersz", _NS)
    assert len(wiersze) == 2
    assert wiersze[0].find("f:StanPrzed", _NS).text == "1"
    WalidatorXSD(_XSD).waliduj_lub_wyjatek(xml)


def test_odtworzenie_korekty_roz_wymaga_zaliczek_z_bazy_i_zachowuje_bajty():
    dane = _kor_roz()
    xml = buduj_fa3(dane)
    with pytest.raises(ValueError, match="zaliczek do rozliczenia"):
        dane_z_fa3(xml, zalacznik_15_wierszy=[False, False], usluga_budowlana=False)
    odtworzona = dane_z_fa3(
        xml,
        zalacznik_15_wierszy=[False, False],
        usluga_budowlana=False,
        rozliczone_zaliczki=(_zaliczka_do_rozliczenia(),),
    )
    assert odtworzona.korekta == dane.korekta
    sprawdz_odtworzenie(odtworzona, xml)


def test_podwyzka_fv_obowiazek_z_rejestru_a_nie_z_p_6():
    """F2, najem: FV wystawiona 25.03.2027, P_6 30.04.2027. Rejestr VAT ujął ją w marcu (wystawienie było przed
    dostawą), więc korekta 08.04.2027 podwyższająca w innym miesiącu niż ten okres musi wskazać przyczynę.
    Porównanie z P_6 (kwiecień = kwiecień) przepuściłoby ją bez pytania."""
    fv = _fv_zamowienie(data_wystawienia=date(2027, 3, 25), data_sprzedazy=date(2027, 4, 30))
    with pytest.raises(FakturyError, match="nie zgaduje") as blad:
        faktury_korekta.przygotuj_korekte(
            fv,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowe_netto={1: Decimal("1100.00")},
            przyczyna="Zmiana ceny",
            typ_korekty=2,
            data_wystawienia=date(2027, 4, 8),
            termin_platnosci=date(2027, 4, 10),
            okres_obowiazku="2027-03",
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_podwyzka_fv_gdy_rejestr_ujal_w_miesiacu_korekty_nie_pyta_o_przyczyne():
    """Ta sama FV, ale rejestr ujął ją w kwietniu (miesiąc korekty): okres obowiązku równa się miesiącowi korekty,
    więc program nie pyta o przyczynę i korekta TypKorekty=2 przechodzi."""
    fv = _fv_zamowienie(data_wystawienia=date(2027, 3, 25), data_sprzedazy=date(2027, 4, 30))
    zbuduj = faktury_korekta.przygotuj_korekte(
        fv,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="Zmiana ceny",
        typ_korekty=2,
        data_wystawienia=date(2027, 4, 8),
        termin_platnosci=date(2027, 4, 10),
        okres_obowiazku="2027-04",
    )
    assert zbuduj("FK/2027/1").korekta.typ == 2


def test_podwyzka_bez_wiersza_rejestru_odmawia_przed_numerem():
    """Faktura korygowana bez wiersza rejestru VAT nie ma znanego okresu obowiązku. Podwyżka TypKorekty=2 od niego
    zależy, więc program odmawia zamiast zgadywać z P_6."""
    fv = _fv_zamowienie(data_wystawienia=date(2027, 3, 25), data_sprzedazy=date(2027, 4, 30))
    with pytest.raises(FakturyError, match="nie ma wiersza rejestru VAT") as blad:
        faktury_korekta.przygotuj_korekte(
            fv,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowe_netto={1: Decimal("1100.00")},
            przyczyna="Zmiana ceny",
            typ_korekty=2,
            data_wystawienia=date(2027, 4, 8),
            termin_platnosci=date(2027, 4, 10),
            okres_obowiazku=None,
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_podwyzka_zal_przyczyna_w_innym_miesiacu_niz_obowiazek_i_korekta_wskazuje_jpk():
    """F7: ZAL 10.03.2026 (obowiązek marzec), korekta podwyższająca 04.05.2026, przyczyna powstała 15.04.2026.
    Kwiecień to miesiąc inny niż obowiązek i inny niż korekta, więc program nie wybiera okresu za użytkownika.
    Komunikat wskazuje korektę JPK_V7 za kwiecień, bo to ta droga poza programem, a nie TypKorekty=1."""
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL))
    with pytest.raises(FakturyError, match="korekta JPK_V7 za 2026-04") as blad:
        faktury_korekta.przygotuj_korekte_zaliczki(
            korygowana,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowa_kwota_zaplaty=Decimal("2460.00"),
            przyczyna="Zwiększenie zaliczki",
            typ_korekty=2,
            data_wystawienia=date(2026, 5, 4),
            termin_platnosci=None,
            okres_obowiazku="2026-03",
            przyczyna_od_wystawienia=False,
            data_przyczyny=date(2026, 4, 15),
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_podwyzka_z_innego_miesiaca_bez_typu_1_mowi_wprost_ze_program_nie_ujmie():
    """F3: TypKorekty=1 przechodzi tylko, gdy okres obowiązku nie jest w złożonym JPK ani zamknięty w KPiR.
    Gdy nie przechodzi, komunikat nie wskazuje TypKorekty=1, tylko mówi, że tej korekty program nie ujmie, i podaje drogę
    poza programem (korekta JPK za okres obowiązku, marzec 2026)."""
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL))
    with pytest.raises(FakturyError, match="nie ujmie") as blad:
        faktury_korekta.przygotuj_korekte_zaliczki(
            korygowana,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowa_kwota_zaplaty=Decimal("2460.00"),
            przyczyna="Zwiększenie zaliczki",
            typ_korekty=2,
            data_wystawienia=_DATA_KOR,
            termin_platnosci=None,
            okres_obowiazku="2026-03",
            przyczyna_od_wystawienia=True,
            typ_1_mozliwy=False,
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "Użyj TypKorekty=1" not in str(blad.value)
    assert "korekta JPK_V7 za 2026-03" in str(blad.value)


def test_przyczyna_w_miesiacu_obowiazku_bez_typu_1_nie_wskazuje_typu_1():
    """F3, drugi wariant: przyczyna z marca (miesiąc obowiązku), a TypKorekty=1 niemożliwy. Komunikat nie zaleca
    korekty z TypKorekty=1, tylko mówi, że program jej nie ujmie, i wskazuje deklarację za marzec poza programem."""
    korygowana = _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL))
    with pytest.raises(FakturyError, match="nie ujmie") as blad:
        faktury_korekta.przygotuj_korekte_zaliczki(
            korygowana,
            nr_ksef_korygowanej=_KSEF_ZAL,
            nowa_kwota_zaplaty=Decimal("2460.00"),
            przyczyna="Zwiększenie zaliczki",
            typ_korekty=2,
            data_wystawienia=_DATA_KOR,
            termin_platnosci=None,
            okres_obowiazku="2026-03",
            przyczyna_od_wystawienia=False,
            data_przyczyny=date(2026, 3, 25),
            typ_1_mozliwy=False,
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "wystaw korektę z TypKorekty=1" not in str(blad.value)
    assert "korekta JPK_V7 za 2026-03" in str(blad.value)


@pytest.mark.parametrize("flaga", [None, True, False])
def test_korekta_zaliczki_dziedziczy_flage_dostawy_srodka(flaga):
    """Korekta zaliczki (KOR_ZAL) koryguje tę samą zaliczkę, więc flaga idzie z korygowanej, tak jak w korekcie zwykłej.
    Przed poprawką miała zawsze `None`."""
    korygowana = replace(
        _faktura_zal(DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=_DATA_ZAL)),
        dostawa_srodka_trwalego=flaga,
    )
    zbuduj = faktury_korekta.przygotuj_korekte_zaliczki(
        korygowana,
        nr_ksef_korygowanej=_KSEF_ZAL,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="Zmiana wysokosci zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOR,
        termin_platnosci=None,
        okres_obowiazku="2026-03",
    )
    assert zbuduj("FK/2026/1").dostawa_srodka_trwalego is flaga
