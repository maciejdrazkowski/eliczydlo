"""Dane uzupełniające do urzędu i REGON: terminy po wpisie do KRS, zmiana w REGON i odnotowanie złożenia.

Wartości oczekiwane są przepisane z przykładów N10-3-2 (wiersze 2-01 do 2-33) i z opisu kroku, a nie liczone
funkcjami testowanymi. Wpis do KRS to 2.03.2026, chyba że test podaje inaczej. Zegar testowy to 2.07.2026 w Warszawie.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_rejestr, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_rejestr import (
    DaneUzupelniajace,
    DaneZmianyRegon,
    OdnotujRejestr,
    PierwszaSprzedaz,
    SprawdzDaneUzupelniajace,
    ZmianaRegon,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    NoweZdarzenie,
    NoweZlozenie,
    RodzajZdarzenia,
    StatusZlozenia,
    ZrodloZlozenia,
)
from eliczydlo.moduly.rdzen.operacje_rejestr import OPERACJE_REJESTRU
from eliczydlo.moduly.rdzen.reguly_rejestr import W_DANE, W_ZMIANY_REGON
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.moduly.rdzen.test_firma import _firma_w_bazie, _kontekst, przepisy  # noqa: F401

_WPIS = date(2026, 3, 2)
_NIP = "rdzen.nip8_uzupelnienie"
_REGON = "rdzen.regon_uzupelnienie"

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
    vat=StatusVat.CZYNNY,
)
_CECHY_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    """Spółka z o.o. z zegarem w połowie roku, bez zdarzeń."""
    kontekst = _kontekst(tmp_path, przepisy, cechy=_CECHY_ZOO)
    kontekst = replace(kontekst, zegar=Zegar(staly=datetime(2026, 7, 2, 12, 0, tzinfo=WARSZAWA)))
    _firma_w_bazie(kontekst)
    yield kontekst


def _dane(
    *,
    wpis: date = _WPIS,
    sprzedaz: PierwszaSprzedaz = PierwszaSprzedaz.NIE_WPISANO,
    pierwsza: date | None = None,
    nip: date | None = None,
    regon: date | None = None,
) -> DaneUzupelniajace:
    return DaneUzupelniajace(
        wpis_krs=wpis,
        sprzedaz=sprzedaz,
        pierwsza_czynnosc=pierwsza,
        zlozono_nip=nip,
        zlozono_regon=regon,
        skrocona_nazwa=True,
        rachunki=True,
        miejsca_dzialalnosci=True,
        prowadzacy_ksiegi=True,
        miejsce_dokumentacji=True,
        kontakt=True,
    )


def _liczy(d: DaneUzupelniajace, przepisy: ZbiorPrzepisow, cechy: Cechy = _CECHY_ZOO) -> Obliczenie:
    return policz(W_DANE, d, cechy=cechy, na_dzien=d.wpis_krs, przepisy=przepisy)


def _zmiana(
    zmiana: ZmianaRegon, dzien: date, cechy: Cechy, przepisy: ZbiorPrzepisow
) -> Obliczenie:
    return policz(
        W_ZMIANY_REGON,
        DaneZmianyRegon(zmiana=zmiana, dzien=dzien),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=przepisy,
    )


def _dzien(o: Obliczenie, klucz: str) -> date:
    termin = o.termin(klucz)
    assert termin is not None, klucz
    return termin.dzien


def _klucze(o: Obliczenie) -> set[str]:
    return {u.klucz for u in o.ustalenia}


def _wszystko_gotowe() -> SprawdzDaneUzupelniajace:
    return SprawdzDaneUzupelniajace(
        skrocona_nazwa=True,
        rachunki=True,
        miejsca_dzialalnosci=True,
        prowadzacy_ksiegi=True,
        miejsce_dokumentacji=True,
        kontakt=True,
    )


def _wpis(k: Kontekst, dzien: date = _WPIS) -> int:
    return usluga_zlozenia.zapisz_zdarzenie(k, NoweZdarzenie(rodzaj=RodzajZdarzenia.WPIS_KRS, data=dzien))


def _sprzedaz(k: Kontekst, kod: str, okres: Okres) -> None:
    usluga_zapisy.zapisz_oswiadczenie(k, "vat_rozpoczecie", kod, okres, "pierwsza sprzedaż", None)


def _zloz_nip(k: Kontekst, wpis: int, dzien: date, status: StatusZlozenia) -> int:
    return usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj="NIP-8",
            okres=f"wpis_krs:{wpis}",
            zlozono=datetime(dzien.year, dzien.month, dzien.day, tzinfo=WARSZAWA),
            status=status,
            zrodlo=ZrodloZlozenia.RECZNIE,
        ),
    )


def _zobowiazania(k: Kontekst) -> dict[str, Zobowiazanie]:
    okres = Okres(date(2026, 3, 1), date(2026, 3, 31))
    return {z.klucz: z for z in usluga_rejestr.zobowiazania_rejestru(k, okres)}


# Reguła dane_uzupelniajace, sprawdzana przez policz na danych wejściowych.


def test_2_01_bez_sprzedazy_nip_i_regon_do_23_03(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(), przepisy)
    assert o.ustalenie("nip_do").wartosc == date(2026, 3, 23)
    assert _dzien(o, "termin_regon") == date(2026, 3, 23)
    assert o.ustalenie("braki_danych").wartosc == "brak"


def test_2_02_zlozono_w_terminie_21_dni(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(nip=date(2026, 3, 22), regon=date(2026, 3, 23)), przepisy)
    assert o.ustalenie("nip_w_terminie").wartosc is True
    assert o.ustalenie("regon_w_terminie").wartosc is True


def test_2_03_zlozono_po_terminie(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(nip=date(2026, 3, 24), regon=date(2026, 3, 24)), przepisy)
    assert o.ustalenie("nip_w_terminie").wartosc is False
    assert o.ustalenie("regon_w_terminie").wartosc is False


def test_2_04_sprzedaz_10_03_daje_nip_do_9_03(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(sprzedaz=PierwszaSprzedaz.DZIEN, pierwsza=date(2026, 3, 10)), przepisy)
    assert o.ustalenie("nip_do").wartosc == date(2026, 3, 9)
    assert _dzien(o, "termin_regon") == date(2026, 3, 23)


@pytest.mark.parametrize(
    ("sprzedaz", "nip_do"),
    [(date(2026, 3, 23), date(2026, 3, 22)), (date(2026, 3, 24), date(2026, 3, 23)), (date(2026, 3, 25), date(2026, 3, 23))],
)
def test_2_05_sprzedaz_po_wpisie_bierze_wczesniejszy_termin(
    sprzedaz: date, nip_do: date, przepisy: ZbiorPrzepisow
) -> None:
    o = _liczy(_dane(sprzedaz=PierwszaSprzedaz.DZIEN, pierwsza=sprzedaz), przepisy)
    assert o.ustalenie("nip_do").wartosc == nip_do


def test_2_06_nip_zlozony_20_03_jest_w_terminie_bo_liczy_sie_21_dni(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(sprzedaz=PierwszaSprzedaz.DZIEN, pierwsza=date(2026, 3, 10), nip=date(2026, 3, 20)), przepisy)
    assert o.ustalenie("nip_do").wartosc == date(2026, 3, 9)
    assert o.ustalenie("nip_w_terminie").wartosc is True


def test_2_07_braki_wymieniaja_skrocona_nazwe_i_kontakt(przepisy: ZbiorPrzepisow) -> None:
    d = replace(_dane(), skrocona_nazwa=False, kontakt=False)
    o = _liczy(d, przepisy)
    assert o.ustalenie("braki_danych").wartosc == "skrócona nazwa, dane kontaktowe"


def test_2_08_jdg_odmawia_tylko_spolki_zoo(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(_dane(), przepisy, cechy=_CECHY_JDG)
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"


def test_2_10_najstarszy_okres_wpis_2_01_2025(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(wpis=date(2025, 1, 2)), przepisy)
    assert o.ustalenie("nip_do").wartosc == date(2025, 1, 23)
    assert _dzien(o, "termin_regon") == date(2025, 1, 23)


@pytest.mark.parametrize(
    ("sprzedaz", "nip_do"),
    [(date(2026, 3, 1), date(2026, 3, 23)), (date(2026, 3, 2), date(2026, 3, 23)), (date(2026, 3, 3), date(2026, 3, 2))],
)
def test_2_27_sprzedaz_przed_lub_w_dniu_wpisu_daje_zloz_od_razu(
    sprzedaz: date, nip_do: date, przepisy: ZbiorPrzepisow
) -> None:
    o = _liczy(_dane(sprzedaz=PierwszaSprzedaz.DZIEN, pierwsza=sprzedaz), przepisy)
    assert o.ustalenie("nip_do").wartosc == nip_do
    assert ("zloz_od_razu" in _klucze(o)) is (sprzedaz <= _WPIS)


def test_2_28_oswiadczenie_wczesniej_daje_zloz_od_razu(przepisy: ZbiorPrzepisow) -> None:
    o = _liczy(_dane(sprzedaz=PierwszaSprzedaz.WCZESNIEJ), przepisy)
    assert o.ustalenie("nip_do").wartosc == date(2026, 3, 23)
    assert "zloz_od_razu" in _klucze(o)


# Reguła aktualizacja_regon przez policz: terminy zmian i odmowy.


def test_2_11_zoo_dane_uzupelniajace_1_06_daja_8_06(przepisy: ZbiorPrzepisow) -> None:
    o = _zmiana(ZmianaRegon.DANE_UZUPELNIAJACE, date(2026, 6, 1), _CECHY_ZOO, przepisy)
    assert _dzien(o, "termin_aktualizacji") == date(2026, 6, 8)


def test_2_12_zoo_skreslenie_idzie_z_krs_automatycznie(przepisy: ZbiorPrzepisow) -> None:
    o = _zmiana(ZmianaRegon.SKRESLENIE, date(2026, 6, 1), _CECHY_ZOO, przepisy)
    assert o.ustalenie("automatycznie").wartosc is True
    assert o.termin("termin_aktualizacji") is None


def test_2_13_spolka_cywilna_skreslenie_1_06_daje_8_06(przepisy: ZbiorPrzepisow) -> None:
    o = _zmiana(ZmianaRegon.SKRESLENIE, date(2026, 6, 1), _CECHY_CYWILNA, przepisy)
    assert _dzien(o, "termin_aktualizacji") == date(2026, 6, 8)


def test_2_14_zoo_inne_dane_odmawia_zmiany_krs(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(ZmianaRegon.INNE_DANE, date(2026, 6, 1), _CECHY_ZOO, przepisy)
    assert blad.value.kod == "rdzen.regon_zmiana_krs"


def test_2_15_spolka_cywilna_dane_z_krs_odmawia_braku_krs(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(ZmianaRegon.DANE_Z_KRS, date(2026, 6, 1), _CECHY_CYWILNA, przepisy)
    assert blad.value.kod == "rdzen.regon_bez_krs"


def test_2_16_jdg_zmiana_idzie_przez_ceidg(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(ZmianaRegon.DANE_UZUPELNIAJACE, date(2026, 6, 1), _CECHY_JDG, przepisy)
    assert blad.value.kod == "rdzen.regon_przez_ceidg"


def test_2_17_spolka_cywilna_do_31_10_2028_daje_7_11(przepisy: ZbiorPrzepisow) -> None:
    o = _zmiana(ZmianaRegon.DANE_UZUPELNIAJACE, date(2028, 10, 31), _CECHY_CYWILNA, przepisy)
    assert _dzien(o, "termin_aktualizacji") == date(2028, 11, 7)


def test_2_17_spolka_cywilna_od_1_11_2028_odsyla_do_ceidg(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(ZmianaRegon.DANE_UZUPELNIAJACE, date(2028, 11, 1), _CECHY_CYWILNA, przepisy)
    assert blad.value.kod == "rdzen.regon_przez_ceidg"


def test_2_18_zoo_dane_z_krs_idzie_automatycznie(przepisy: ZbiorPrzepisow) -> None:
    o = _zmiana(ZmianaRegon.DANE_Z_KRS, date(2026, 6, 1), _CECHY_ZOO, przepisy)
    assert o.ustalenie("automatycznie").wartosc is True


# Usługa z bazą: karta, odnotowanie złożenia i lista zobowiązań.


def test_2_01_karta_ma_uwage_o_dniu_sprzedazy(k: Kontekst) -> None:
    _wpis(k)
    wynik = usluga_rejestr.dane_uzupelniajace(k, _wszystko_gotowe())
    assert wynik.uwagi == ("Wpisz dzień pierwszej sprzedaży, bo termin może być wcześniejszy.",)
    assert "23.03.2026" in wynik.zdanie


def test_2_28_karta_dla_oswiadczenia_wczesniej_ma_zloz_od_razu(k: Kontekst) -> None:
    _wpis(k)
    _sprzedaz(k, "WCZESNIEJ", Okres(date(2026, 1, 15), date(2026, 1, 15)))
    wynik = usluga_rejestr.dane_uzupelniajace(k, _wszystko_gotowe())
    assert wynik.uwagi == ("Złóż od razu.",)
    assert wynik.obliczenie.ustalenie("nip_do").wartosc == date(2026, 3, 23)


def test_2_09_bez_wpisu_do_krs_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_rejestr.dane_uzupelniajace(k, _wszystko_gotowe())
    assert blad.value.kod == "rdzen.brak_wpisu_krs"


def test_2_29_zlozenia_zalatwiaja_pozycje_w_zobowiazaniach(k: Kontekst) -> None:
    _wpis(k)
    usluga_rejestr.zlozono_rejestr(
        k, OdnotujRejestr(kanal=KanalZlozenia.URZAD, dzien=date(2026, 3, 20), identyfikator=None)
    )
    usluga_rejestr.zlozono_rejestr(
        k, OdnotujRejestr(kanal=KanalZlozenia.GUS, dzien=date(2026, 3, 20), identyfikator=None)
    )
    zob = _zobowiazania(k)
    assert zob[_NIP].zalatwiono == date(2026, 3, 20)
    assert zob[_REGON].zalatwiono == date(2026, 3, 20)


def test_2_30_odrzucone_zlozenie_nie_zalatwia_pozycji(k: Kontekst) -> None:
    wpis = _wpis(k)
    _zloz_nip(k, wpis, date(2026, 3, 10), StatusZlozenia.ODRZUCONE)
    assert _zobowiazania(k)[_NIP].zalatwiono is None
    _zloz_nip(k, wpis, date(2026, 3, 21), StatusZlozenia.PRZYJETE)
    assert _zobowiazania(k)[_NIP].zalatwiono == date(2026, 3, 21)


def test_2_31_kanal_zus_odmawia(k: Kontekst) -> None:
    _wpis(k)
    with pytest.raises(Odmowa) as blad:
        usluga_rejestr.zlozono_rejestr(
            k, OdnotujRejestr(kanal=KanalZlozenia.ZUS, dzien=date(2026, 3, 20), identyfikator=None)
        )
    assert blad.value.kod == "rdzen.rejestr_zly_kanal"


def test_2_32_zlozenie_przed_wpisem_odmawia(k: Kontekst) -> None:
    _wpis(k)
    with pytest.raises(Odmowa) as blad:
        usluga_rejestr.zlozono_rejestr(
            k, OdnotujRejestr(kanal=KanalZlozenia.URZAD, dzien=date(2026, 3, 1), identyfikator=None)
        )
    assert blad.value.kod == "rdzen.rejestr_przed_wpisem"


def test_2_33_zobowiazanie_i_karta_maja_te_same_dni(k: Kontekst) -> None:
    _wpis(k)
    _sprzedaz(k, "DZIEN", Okres(date(2026, 3, 10), date(2026, 3, 10)))
    wynik = usluga_rejestr.dane_uzupelniajace(k, _wszystko_gotowe())
    assert wynik.obliczenie.ustalenie("nip_do").wartosc == date(2026, 3, 9)
    assert _dzien(wynik.obliczenie, "termin_regon") == date(2026, 3, 23)
    zob = _zobowiazania(k)
    assert zob[_NIP].termin.dzien == date(2026, 3, 9)
    assert zob[_REGON].termin.dzien == date(2026, 3, 23)


def test_operacje_rejestru_maja_trzy_klucze_i_cofniecie_zlozenia() -> None:
    klucze = {op.klucz for op in OPERACJE_REJESTRU}
    assert klucze == {"rdzen.dane_uzupelniajace", "rdzen.regon_zmiana", "rdzen.rejestr_zlozono"}
    (zlozono,) = [op for op in OPERACJE_REJESTRU if op.klucz == "rdzen.rejestr_zlozono"]
    assert zlozono.cofa_operacja is not None
    assert zlozono.cofa_operacja.operacja == "rdzen.zlozenie_cofnij"
