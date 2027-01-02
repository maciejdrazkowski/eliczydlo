"""Umowa z członkiem zarządu, oświadczenie jedynego wspólnika i zakaz konkurencji: reguły, usługa i odmowy.

Wartości oczekiwane są przepisane z opisu kroku N10-2-10 i z tekstu KSH (art. 156, 173 § 1, 203(1), 210, 211),
a nie liczone funkcjami testowanymi. Zegar testowy to 1.07.2026 w Warszawie. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import DodajUdzialowca, ObejmijUdzialy, ObjecieUdzialow
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_umowy_zarzadu import (
    DaneKonkurencji,
    DaneKontroliUmowy,
    DaneOswiadczenia,
    DaneUmowyZarzadu,
    FormaCzynnosci,
    Reprezentant,
    SprawdzKonkurencje,
    SprawdzOswiadczenie,
)
from eliczydlo.moduly.rdzen.dane_zarzad import ZapiszCzlonka
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_umowy_zarzadu import W_KONKURENCJA, W_OSWIADCZENIE, W_UMOWA_ZARZADU
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import dodaj_udzialowca, obejmij_udzialy
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_umowy_zarzadu import (
    jedyny_wspolnik,
    sprawdz_konkurencje,
    sprawdz_oswiadczenie,
    sprawdz_umowe_z_zarzadem,
)
from eliczydlo.moduly.rdzen.usluga_zarzad import zapisz_czlonka
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_CECHY_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.ZWOLNIONY,
)
_UMOWA = date(2026, 1, 10)
_DZIEN = date(2026, 6, 30)
_BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "umowy.sqlite")
    firma = Firma(
        id="firma-umowy",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    zegar = Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma, zegar=zegar)
    conn.close()


def _osoba(k: Kontekst, imie: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=None,
            data_urodzenia=date(1985, 3, 7),
            kobieta=True,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=_BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
            kraj_zamieszkania=None,
            adres_zagraniczny=None,
            nr_zagraniczny=None,
            kraj_wydania_numeru=None,
        ),
    )


def _czlonek(k: Kontekst, osoba_id: int | None) -> None:
    zapisz_czlonka(
        k,
        ZapiszCzlonka(
            imie="Anna",
            nazwisko="Testowa",
            funkcja="prezes zarządu",
            osoba_id=osoba_id,
            powolano=date(2026, 1, 10),
            kadencja_lat=None,
            umowa_do=None,
            ostatni_rok_do=date(2030, 12, 31),
            wspolna_od=None,
        ),
    )


def _umowa_spolki(k: Kontekst, kapital: str) -> None:
    usluga_zlozenia.zapisz_zdarzenie(
        k,
        NoweZdarzenie(
            RodzajZdarzenia.UMOWA_SPOLKI,
            data=_UMOWA,
            forma=FormaUmowy.NOTARIALNA,
            kapital=Decimal(kapital),
            udzial=Decimal("50"),
        ),
    )


def _wspolnik_jedyny(k: Kontekst, osoba_id: int | None, *, fizyczny: bool = True) -> int:
    """Jedyny wspólnik ze wszystkimi udziałami: kapitał 5000 zł i 100 udziałów po 50 zł."""
    udzialowiec_id = dodaj_udzialowca(
        k,
        DodajUdzialowca(
            nazwa="Anna Testowa" if fizyczny else "Holding Testowy Sp. z o.o.",
            osoba_fizyczna=fizyczny,
            osoba_id=osoba_id,
            adres="ul. Testowa 1",
        ),
    )
    obejmij_udzialy(
        k,
        ObejmijUdzialy(
            _UMOWA,
            False,
            (
                ObjecieUdzialow(
                    udzialowiec_id=udzialowiec_id,
                    liczba=100,
                    wartosc_nominalna=Decimal("50"),
                    cena_objecia=Decimal("50"),
                    glosow_na_udzial=1,
                    mnoznik_dywidendy=Decimal("1"),
                    uprzywilejowanie_likwidacja=False,
                ),
            ),
        ),
    )
    return udzialowiec_id


def _umowa_zarzad(osoba_id: int, forma: FormaCzynnosci, reprezentant: Reprezentant = Reprezentant.ZARZAD) -> DaneUmowyZarzadu:
    return DaneUmowyZarzadu(
        dzien=_DZIEN,
        osoba_id=osoba_id,
        reprezentant=reprezentant,
        forma=forma,
        wynagrodzenie=None,
        wynagrodzenie_maks=None,
    )


def _kontrola(
    przepisy: ZbiorPrzepisow,
    *,
    jedyny: bool,
    reprezentant: Reprezentant = Reprezentant.RADA_NADZORCZA,
    forma: FormaCzynnosci = FormaCzynnosci.PISEMNA,
    wynagrodzenie: str | None = None,
    wynagrodzenie_maks: str | None = None,
) -> Obliczenie:
    return policz(
        W_UMOWA_ZARZADU,
        DaneKontroliUmowy(
            jedyny_wspolnik_i_zarzad=jedyny,
            reprezentant=reprezentant,
            forma=forma,
            wynagrodzenie=None if wynagrodzenie is None else Decimal(wynagrodzenie),
            wynagrodzenie_maks=None if wynagrodzenie_maks is None else Decimal(wynagrodzenie_maks),
        ),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )


# Reguły: wybór ZOO, umowa z członkiem zarządu.


def test_jedyny_wspolnik_zarzad_z_aktem_przechodzi_i_notariusz_zawiadamia_sad(przepisy: ZbiorPrzepisow) -> None:
    wynik = _kontrola(przepisy, jedyny=True, forma=FormaCzynnosci.AKT_NOTARIALNY, reprezentant=Reprezentant.ZARZAD)
    assert wynik.ustalenie("umowa_dozwolona").wartosc is True
    assert wynik.ustalenie("notariusz_zawiadamia_sad").wartosc is True


def test_jedyny_wspolnik_zarzad_ustnie_odmawia_aktu(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _kontrola(przepisy, jedyny=True, forma=FormaCzynnosci.USTNA, reprezentant=Reprezentant.ZARZAD)
    assert blad.value.kod == "rdzen.wymagany_akt_notarialny"
    assert blad.value.pole == "forma"


def test_jedyny_wspolnik_zarzad_we_wzorcu_s24_przechodzi_bez_zawiadomienia(przepisy: ZbiorPrzepisow) -> None:
    wynik = _kontrola(przepisy, jedyny=True, forma=FormaCzynnosci.WZORZEC_S24, reprezentant=Reprezentant.ZARZAD)
    assert wynik.ustalenie("umowa_dozwolona").wartosc is True
    # Ustalenie o notariuszu jest tylko przy akcie, więc przy wzorcu go nie ma.
    assert "notariusz_zawiadamia_sad" not in [u.klucz for u in wynik.ustalenia]


def test_zarzad_bez_jedynego_wspolnika_odmawia_zlego_reprezentanta(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _kontrola(przepisy, jedyny=False, reprezentant=Reprezentant.ZARZAD, forma=FormaCzynnosci.PISEMNA)
    assert blad.value.kod == "rdzen.zly_reprezentant"
    assert blad.value.pole == "reprezentant"


def test_rada_nadzorcza_i_pelnomocnik_przechodza(przepisy: ZbiorPrzepisow) -> None:
    for reprezentant in (Reprezentant.RADA_NADZORCZA, Reprezentant.PELNOMOCNIK_Z_UCHWALY):
        wynik = _kontrola(przepisy, jedyny=False, reprezentant=reprezentant)
        assert wynik.ustalenie("umowa_dozwolona").wartosc is True


@pytest.mark.parametrize(("wynagrodzenie", "dozwolone"), [("5000.00", True), ("5000.01", False)])
def test_wynagrodzenie_rowne_maksimum_przechodzi_a_grosz_wyzej_odmawia(
    przepisy: ZbiorPrzepisow, wynagrodzenie: str, dozwolone: bool
) -> None:
    if dozwolone:
        wynik = _kontrola(przepisy, jedyny=False, wynagrodzenie=wynagrodzenie, wynagrodzenie_maks="5000.00")
        assert wynik.ustalenie("umowa_dozwolona").wartosc is True
    else:
        with pytest.raises(Odmowa) as blad:
            _kontrola(przepisy, jedyny=False, wynagrodzenie=wynagrodzenie, wynagrodzenie_maks="5000.00")
        assert blad.value.kod == "rdzen.wynagrodzenie_ponad_uchwale"
        assert blad.value.pole == "wynagrodzenie"


def test_bez_maksimum_z_uchwaly_wynagrodzenie_nie_jest_sprawdzane(przepisy: ZbiorPrzepisow) -> None:
    wynik = _kontrola(przepisy, jedyny=False, wynagrodzenie="999999.00", wynagrodzenie_maks=None)
    assert wynik.ustalenie("umowa_dozwolona").wartosc is True


def test_umowa_w_jdg_odmawia_tylko_spolka_zoo(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            W_UMOWA_ZARZADU,
            DaneKontroliUmowy(
                jedyny_wspolnik_i_zarzad=False,
                reprezentant=Reprezentant.RADA_NADZORCZA,
                forma=FormaCzynnosci.PISEMNA,
                wynagrodzenie=None,
                wynagrodzenie_maks=None,
            ),
            cechy=_CECHY_JDG,
            na_dzien=_DZIEN,
            przepisy=przepisy,
        )
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"


# Reguły: oświadczenie jedynego wspólnika.


def test_oswiadczenie_jedynego_wspolnika_ustne_odmawia_a_pisemne_przechodzi(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            W_OSWIADCZENIE,
            DaneOswiadczenia(jedyny_wspolnik=True, forma=FormaCzynnosci.USTNA),
            cechy=_CECHY_ZOO,
            na_dzien=_DZIEN,
            przepisy=przepisy,
        )
    assert blad.value.kod == "rdzen.oswiadczenie_niewazne"
    wynik = policz(
        W_OSWIADCZENIE,
        DaneOswiadczenia(jedyny_wspolnik=True, forma=FormaCzynnosci.PISEMNA),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )
    assert wynik.ustalenie("wykonuje_prawa_zgromadzenia").wartosc is True


def test_oswiadczenie_wspolnika_z_wieloma_wspolnikami_moze_byc_ustne(przepisy: ZbiorPrzepisow) -> None:
    wynik = policz(
        W_OSWIADCZENIE,
        DaneOswiadczenia(jedyny_wspolnik=False, forma=FormaCzynnosci.USTNA),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )
    assert wynik.ustalenie("wykonuje_prawa_zgromadzenia").wartosc is False


# Reguły: zakaz konkurencji, próg jednej dziesiątej.


@pytest.mark.parametrize(
    ("udzial", "zakaz"),
    [(Decimal("0.10"), True), (Decimal("0.0999"), False), (Decimal("0.50"), True), (None, False)],
)
def test_zakaz_konkurencji_od_progu_jednej_dziesiatej_udzialu(
    przepisy: ZbiorPrzepisow, udzial: Decimal | None, zakaz: bool
) -> None:
    wynik = policz(
        W_KONKURENCJA,
        DaneKonkurencji(spolka_osobowa_lub_organ=False, udzial=udzial, powoluje_zarzad=False, zgoda=False),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )
    assert wynik.ustalenie("zakaz").wartosc is zakaz
    assert wynik.ustalenie("potrzebna_zgoda").wartosc is zakaz


def test_zakaz_bez_zgody_daje_potrzebna_zgode_a_ze_zgoda_nie(przepisy: ZbiorPrzepisow) -> None:
    bez_zgody = policz(
        W_KONKURENCJA,
        DaneKonkurencji(spolka_osobowa_lub_organ=True, udzial=None, powoluje_zarzad=False, zgoda=False),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )
    assert bez_zgody.ustalenie("potrzebna_zgoda").wartosc is True
    ze_zgoda = policz(
        W_KONKURENCJA,
        DaneKonkurencji(spolka_osobowa_lub_organ=True, udzial=None, powoluje_zarzad=False, zgoda=True),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )
    assert ze_zgoda.ustalenie("zakaz").wartosc is True
    assert ze_zgoda.ustalenie("potrzebna_zgoda").wartosc is False


def test_prawo_powolania_zarzadu_daje_zakaz_bez_udzialu(przepisy: ZbiorPrzepisow) -> None:
    wynik = policz(
        W_KONKURENCJA,
        DaneKonkurencji(spolka_osobowa_lub_organ=False, udzial=None, powoluje_zarzad=True, zgoda=False),
        cechy=_CECHY_ZOO,
        na_dzien=_DZIEN,
        przepisy=przepisy,
    )
    assert wynik.ustalenie("zakaz").wartosc is True


# Usługa: jedyny wspólnik, skład zarządu i odmowy z księgi.


def test_pusta_ksiega_udzialow_odmawia_brakiem_wspolnikow(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        jedyny_wspolnik(k, _DZIEN)
    assert blad.value.kod == "rdzen.brak_udzialowcow"


def test_jedyny_wspolnik_zarzad_z_ta_sama_osoba_przechodzi_na_akcie(k: Kontekst, przepisy: ZbiorPrzepisow) -> None:
    _umowa_spolki(k, "5000")
    osoba = _osoba(k, "Anna")
    _wspolnik_jedyny(k, osoba)
    _czlonek(k, osoba)
    wynik = sprawdz_umowe_z_zarzadem(k, _umowa_zarzad(osoba, FormaCzynnosci.AKT_NOTARIALNY))
    assert wynik.ustalenie("umowa_dozwolona").wartosc is True
    assert wynik.ustalenie("notariusz_zawiadamia_sad").wartosc is True


def test_wspolnik_z_inna_osoba_niz_czlonek_zarzadu_nie_jest_jedynym_zarzadem(k: Kontekst) -> None:
    _umowa_spolki(k, "5000")
    wspolnik = _osoba(k, "Anna")
    czlonek = _osoba(k, "Bogdan")
    _wspolnik_jedyny(k, wspolnik)
    _czlonek(k, czlonek)
    with pytest.raises(Odmowa) as blad:
        sprawdz_umowe_z_zarzadem(k, _umowa_zarzad(czlonek, FormaCzynnosci.USTNA))
    assert blad.value.kod == "rdzen.zly_reprezentant"


def test_wspolnik_bez_osoby_odmawia_przy_jedynym_zarzadzie(k: Kontekst) -> None:
    _umowa_spolki(k, "5000")
    osoba = _osoba(k, "Anna")
    _wspolnik_jedyny(k, None)
    _czlonek(k, osoba)
    with pytest.raises(Odmowa) as blad:
        sprawdz_umowe_z_zarzadem(k, _umowa_zarzad(osoba, FormaCzynnosci.AKT_NOTARIALNY))
    assert blad.value.kod == "rdzen.udzialowiec_bez_osoby"


def test_czlonek_bez_osoby_odmawia_gdy_jedyny_wspolnik_to_osoba(k: Kontekst) -> None:
    _umowa_spolki(k, "5000")
    osoba = _osoba(k, "Anna")
    _wspolnik_jedyny(k, osoba)
    _czlonek(k, None)
    with pytest.raises(Odmowa) as blad:
        sprawdz_umowe_z_zarzadem(k, _umowa_zarzad(osoba, FormaCzynnosci.AKT_NOTARIALNY))
    assert blad.value.kod == "rdzen.czlonek_bez_osoby"
    assert blad.value.pole == "osoba_id"


def test_osoba_spoza_zarzadu_odmawia(k: Kontekst) -> None:
    _umowa_spolki(k, "5000")
    czlonek = _osoba(k, "Anna")
    obca = _osoba(k, "Bogdan")
    _wspolnik_jedyny(k, None, fizyczny=False)
    _czlonek(k, czlonek)
    with pytest.raises(Odmowa) as blad:
        sprawdz_umowe_z_zarzadem(k, _umowa_zarzad(obca, FormaCzynnosci.PISEMNA, Reprezentant.RADA_NADZORCZA))
    assert blad.value.kod == "rdzen.nie_czlonek_zarzadu"
    assert blad.value.pole == "osoba_id"


def test_wspolnik_prawny_jest_jedynym_wspolnikiem_bez_bledu_osoby(k: Kontekst) -> None:
    # Spółka jako jedyny wspólnik nie ma osoby, a to nie jest odmowa: jedyny wspólnik i zarząd się nie łączą,
    # więc umowa z członkiem zarządu wymaga reprezentanta, a nie aktu.
    _umowa_spolki(k, "5000")
    czlonek = _osoba(k, "Anna")
    _wspolnik_jedyny(k, None, fizyczny=False)
    _czlonek(k, czlonek)
    wspolnik = jedyny_wspolnik(k, _DZIEN)
    assert wspolnik is not None
    assert wspolnik.osoba_fizyczna is False
    with pytest.raises(Odmowa) as blad:
        sprawdz_umowe_z_zarzadem(k, _umowa_zarzad(czlonek, FormaCzynnosci.USTNA))
    assert blad.value.kod == "rdzen.zly_reprezentant"


def test_oswiadczenie_bez_ksiegi_udzialow_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_oswiadczenie(k, SprawdzOswiadczenie(dzien=_DZIEN, forma=FormaCzynnosci.PISEMNA))
    assert blad.value.kod == "rdzen.brak_udzialowcow"


def test_konkurencja_sprawdz_uzywa_progu_z_przepisow(k: Kontekst) -> None:
    wynik = sprawdz_konkurencje(
        k,
        SprawdzKonkurencje(
            dzien=_DZIEN,
            spolka_osobowa_lub_organ=False,
            udzial=Decimal("0.10"),
            powoluje_zarzad=False,
            zgoda=False,
        ),
    )
    assert wynik.ustalenie("zakaz").wartosc is True
