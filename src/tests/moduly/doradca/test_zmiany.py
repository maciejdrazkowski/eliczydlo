"""„Zmiany w prawie”: usługa, walidator i dane startowe. Wartości oczekiwane są z przykładów 6.1 do 6.22.

Dane startowe są w `zmiany.toml`. Testy z nimi czytają prawdziwy plik, a przepisy i cechy firmy są próbne. Gdzie
test nie bada karty ani sposobu, katalogi kart i sposobów są puste, bo ich oceniają testy N15-3-3.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.doradca import sposoby, usluga_zmiany
from eliczydlo.moduly.doradca.dane_sposoby import WartoscTekstu
from eliczydlo.moduly.doradca.dane_zmiany import (
    PokazZmianyPrawa,
    TerminZmiany,
    WierszZmiany,
    ZmianaPrawa,
    ZmianyPrawa,
)
from eliczydlo.moduly.doradca.usluga_zmiany import zmiany_na_miesiac, zmiany_prawa
from eliczydlo.moduly.doradca.zmiany import bledy_zmian, wczytaj, wczytaj_zmiany
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Termin, Wartosc
from eliczydlo.silnik.wybor import Gdy

DZIEN = date(2026, 12, 27)
STAN_PRAWNY = date(2026, 12, 27)
PODSTAWA = Podstawa(eli="DU/2026/1541", jednostka="art. 1 pkt 1 lit. a", cytat="Próbny cytat.")
WARTOSCI_PROBNE: dict[str, tuple[Decimal, Jednostka]] = {
    "ryczalt.punkt4_stawka_powiazany": (Decimal("0.15"), Jednostka.ULAMEK),
    "ryczalt.punkt4_limit": (Decimal("100000"), Jednostka.ZL),
    "ryczalt.stawka_1b": (Decimal("0.17"), Jednostka.ULAMEK),
}
ZDANIE_BRAK_TERMINU = "(tego terminu program jeszcze nie zna)"
DLA_ESTONSKIEGO = (Gdy(opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,)),)
DLA_CIT = (Gdy(opodatkowanie=(Opodatkowanie.CIT,)),)
TERMIN_ESTONSKI = TerminZmiany(
    nazwa="termin", klucz="cit.estonski_sprawozdanie_przejsciowe", zdarzenie=date(2026, 12, 31)
)


class _Przepisy:
    # Fikcyjne wartości. Termin estońskiego sprawozdania jest tylko w tym próbnym zbiorze.
    stan_prawny = STAN_PRAWNY

    def __init__(self, terminy: Mapping[str, date] | None = None) -> None:
        self._terminy: dict[str, date] = (
            {"cit.estonski_sprawozdanie_przejsciowe": date(2027, 1, 31)} if terminy is None else dict(terminy)
        )

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz not in WARTOSCI_PROBNE:
            raise Odmowa("przepisy.brak_wartosci", "Nie znamy wartości.", "Uzupełnij przepis.")
        wartosc, jednostka = WARTOSCI_PROBNE[klucz]
        return Wartosc(klucz, klucz, wartosc, jednostka, Okno(od=date(2000, 1, 1), do=None), ())

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz not in self._terminy:
            raise Odmowa("przepisy.brak_terminu", "Nie znamy terminu.", "Uzupełnij przepis.")
        dzien = self._terminy[klucz]
        return Termin(klucz, klucz, None, dzien, dzien, ())


PRZEPISY = _Przepisy()


def _firma(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie, vat: StatusVat = StatusVat.CZYNNY) -> Firma:
    okres = OkresCech(Okno(od=date(2000, 1, 1), do=date(2100, 12, 31)), Cechy(forma, ksiega, opodatkowanie, vat))
    return Firma(id="F1", nazwa="Firma próbna", okresy=(okres,))


JDG_SKALA = _firma(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)
JDG_LINIOWY = _firma(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY)
JDG_RYCZALT = _firma(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)
SPOLKA_CIT = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
SPOLKA_ESTONSKI = _firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI)


def _k(firma: Firma, przepisy: _Przepisy = PRZEPISY, dzis: date = DZIEN) -> Kontekst:
    return cast(
        Kontekst,
        SimpleNamespace(przepisy=przepisy, firma=firma, zegar=SimpleNamespace(dzis=lambda: dzis)),
    )


def _zmiana(
    kod: str = "Z01",
    od: date = date(2027, 1, 1),
    *,
    wedlug_roku_cit: bool = False,
    zdanie: str = "Zdanie próbne.",
    dotyczy: tuple[Gdy, ...] = (),
    karty: tuple[str, ...] = (),
    sposoby: tuple[str, ...] = (),
    wartosci: tuple[WartoscTekstu, ...] = (),
    terminy: tuple[TerminZmiany, ...] = (),
    podstawy: tuple[Podstawa, ...] = (PODSTAWA,),
) -> ZmianaPrawa:
    return ZmianaPrawa(
        kod=kod,
        od=od,
        wedlug_roku_cit=wedlug_roku_cit,
        zdanie=zdanie,
        dotyczy=dotyczy,
        dotyczy_opis="Firmy próbne.",
        karty=karty,
        sposoby=sposoby,
        wartosci=wartosci,
        terminy=terminy,
        podstawy=podstawy,
    )


def _zmiany(*zmiany: ZmianaPrawa) -> ZmianyPrawa:
    return ZmianyPrawa(sprawdzono_do=DZIEN, zmiany=zmiany)


def _ustaw(monkeypatch: pytest.MonkeyPatch, *zmiany: ZmianaPrawa) -> None:
    lista = _zmiany(*zmiany)
    monkeypatch.setattr(usluga_zmiany, "wczytaj_zmiany", lambda: lista)


def _rok_kalendarzowy(k: Kontekst, dzien: date) -> Okres:
    return Okres.rok(dzien.year)


@pytest.fixture(autouse=True)
def _bez_zewnetrznych(monkeypatch: pytest.MonkeyPatch) -> None:
    # Rok CIT, karty i sposoby mają własne testy, więc tu są rokiem kalendarzowym albo puste.
    monkeypatch.setattr(cit_usluga, "rok_podatkowy", _rok_kalendarzowy)
    monkeypatch.setattr(usluga_zmiany, "karty_firmy", lambda k, kody, dzien: ())
    monkeypatch.setattr(sposoby, "katalog", lambda: ())


def _ids(k: Kontekst, dzien: date) -> tuple[int, ...]:
    return tuple(w.id for w in zmiany_prawa(k, PokazZmianyPrawa(dzien=dzien)).wiersze)


def _wiersz(k: Kontekst, dzien: date, id: int) -> WierszZmiany:
    return next(w for w in zmiany_prawa(k, PokazZmianyPrawa(dzien=dzien)).wiersze if w.id == id)


# 6.1 do 6.6: kolejność, liczba na Miesiącu, granice i dzień dzisiejszy.


def test_6_1_przyszle_od_najblizszej_potem_obowiazujace(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(
        monkeypatch,
        _zmiana("Z01", date(2026, 12, 1)),
        _zmiana("Z02", date(2027, 1, 1)),
        _zmiana("Z03", date(2027, 3, 1)),
    )
    assert _ids(_k(JDG_SKALA), DZIEN) == (2, 3, 1)


def test_6_2_zmiany_na_miesiac_dla_trzech_zmian(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(
        monkeypatch,
        _zmiana("Z01", date(2026, 12, 1)),
        _zmiana("Z02", date(2027, 1, 1)),
        _zmiana("Z03", date(2027, 3, 1)),
    )
    assert zmiany_na_miesiac(_k(JDG_SKALA)) == 2


def test_6_3_granica_60_dni_naprzod_wlacznie(monkeypatch: pytest.MonkeyPatch) -> None:
    # Od 27.12.2026 sześćdziesiąt dni to 25.02.2027.
    _ustaw(monkeypatch, _zmiana("Z01", date(2027, 2, 25)))
    assert zmiany_na_miesiac(_k(JDG_SKALA)) == 1
    _ustaw(monkeypatch, _zmiana("Z01", date(2027, 2, 26)))
    assert zmiany_na_miesiac(_k(JDG_SKALA)) == 0


def test_6_4_granica_30_dni_wstecz_wlacznie(monkeypatch: pytest.MonkeyPatch) -> None:
    # Od 27.12.2026 trzydzieści dni wstecz to 27.11.2026.
    _ustaw(monkeypatch, _zmiana("Z01", date(2026, 11, 27)))
    assert zmiany_na_miesiac(_k(JDG_SKALA)) == 1
    _ustaw(monkeypatch, _zmiana("Z01", date(2026, 11, 26)))
    assert zmiany_na_miesiac(_k(JDG_SKALA)) == 0


def test_6_5_bez_terminu_widoczna_do_roku_od_daty_wlacznie(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(monkeypatch, _zmiana("Z01", date(2027, 1, 1)))
    assert _ids(_k(JDG_SKALA), date(2028, 1, 1)) == (1,)
    assert _ids(_k(JDG_SKALA), date(2028, 1, 2)) == ()


def test_6_6_zmiana_od_dzisiaj_nie_jest_przyszla(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(monkeypatch, _zmiana("Z01", DZIEN))
    wiersz = zmiany_prawa(_k(JDG_SKALA), PokazZmianyPrawa(dzien=None)).wiersze[0]
    assert wiersz.przyszla is False
    assert wiersz.od_opis == "Od 27.12.2026"


# 6.7 do 6.12: dane startowe dla konkretnych form firmy.


def test_6_7_ulga_na_internet_tylko_dla_skali_i_ryczaltu() -> None:
    assert 1 in _ids(_k(JDG_RYCZALT), DZIEN)
    assert 1 not in _ids(_k(JDG_LINIOWY), DZIEN)
    assert 1 not in _ids(_k(SPOLKA_CIT), DZIEN)


def test_6_8_zmiana_wedlug_roku_cit_zaczyna_sie_z_rokiem(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(monkeypatch, _zmiana("Z03", date(2027, 1, 1), wedlug_roku_cit=True, dotyczy=DLA_CIT))
    assert _wiersz(_k(SPOLKA_CIT), DZIEN, 3).od == date(2027, 1, 1)
    monkeypatch.setattr(cit_usluga, "rok_podatkowy", lambda k, d: Okres(date(2026, 7, 1), date(2027, 6, 30)))
    wiersz = _wiersz(_k(SPOLKA_CIT), DZIEN, 3)
    assert wiersz.od == date(2027, 7, 1)
    assert wiersz.od_opis == "Od 1.07.2027"


def test_6_9_odmowa_cit_podaje_rok_po_dniu_przed_od(monkeypatch: pytest.MonkeyPatch) -> None:
    def odmowa(k: Kontekst, dzien: date) -> Okres:
        raise Odmowa("cit.brak_roku", "Nie ma roku.", "Uzupełnij.")

    monkeypatch.setattr(cit_usluga, "rok_podatkowy", odmowa)
    _ustaw(monkeypatch, _zmiana("Z03", date(2027, 1, 1), wedlug_roku_cit=True, dotyczy=DLA_CIT))
    assert _wiersz(_k(SPOLKA_CIT), DZIEN, 3).od_opis == "Od roku podatkowego, który zaczyna się po 31.12.2026"
    _ustaw(monkeypatch, _zmiana("Z03", date(2029, 1, 1), wedlug_roku_cit=True, dotyczy=DLA_CIT))
    assert _wiersz(_k(SPOLKA_CIT), DZIEN, 3).od_opis == "Od roku podatkowego, który zaczyna się po 31.12.2028"


def test_6_10_ulga_na_robotyzacje_od_konca_2026() -> None:
    assert _wiersz(_k(JDG_SKALA), DZIEN, 4).od == date(2026, 12, 31)
    assert _wiersz(_k(SPOLKA_CIT), DZIEN, 5).od == date(2026, 12, 31)


def test_6_11_zakup_transportu_z_ue_dla_zwolnionego_i_czynnego() -> None:
    zwolniony = _firma(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
    assert 11 in _ids(_k(JDG_SKALA), DZIEN)
    assert 11 in _ids(_k(zwolniony), DZIEN)


def test_6_12_estonski_cit_tylko_dla_estonskiego() -> None:
    assert 7 in _ids(_k(SPOLKA_ESTONSKI), DZIEN)
    assert 7 not in _ids(_k(SPOLKA_CIT), DZIEN)


# 6.13 do 6.17: pusta lista, błędy walidatora, terminy i rok CIT.


def test_6_13_pusty_spis_pisze_zdanie_o_braku_i_dacie(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(monkeypatch)
    wynik = zmiany_prawa(_k(JDG_SKALA), PokazZmianyPrawa(dzien=DZIEN))
    assert wynik.wiersze == ()
    assert wynik.zdanie == (
        "Nie mamy zapisanych zmian dla Twojej firmy. "
        "Zmiany w prawie sprawdzono do 27.12.2026. Późniejszych program nie zna."
    )


def test_6_14_walidator_podaje_wiersz_przy_trzech_bledach() -> None:
    zmiany = _zmiany(
        _zmiana("Z01", podstawy=(Podstawa(eli="DU/2026/1541", jednostka="art. 1", cytat=""),)),
        _zmiana("Z02", karty=("Z99",)),
        _zmiana("Z01"),
    )
    bledy = bledy_zmian(zmiany, STAN_PRAWNY)
    assert len(bledy) == 3
    assert bledy[0] == "wiersz 1 (Z01): podstawa art. 1 bez cytatu"
    assert bledy[1] == "wiersz 2 (Z02): karta Z99 nie pasuje do litery A-N i dwóch cyfr"
    assert bledy[2] == "wiersz 3 (Z01): powtórzony kod"


_TEKST_ZMIANY = """
[[zmiana]]
kod = "Z01"
od = 2027-01-01
wedlug_roku_cit = false
zdanie = "Zdanie próbne."
dotyczy_opis = "Firmy próbne."
[[zmiana.podstawa]]
eli = "DU/2026/1541"
jednostka = "art. 1"
cytat = "Próbny cytat."
"""


def test_6_15_sprawdzono_do_nie_pozniej_niz_stan_prawny() -> None:
    przyjety = wczytaj(f"sprawdzono_do = 2026-12-27\n{_TEKST_ZMIANY}", "probny.toml")
    assert bledy_zmian(przyjety, STAN_PRAWNY) == ()
    pozniejszy = wczytaj(f"sprawdzono_do = 2026-12-28\n{_TEKST_ZMIANY}", "probny.toml")
    assert pozniejszy.sprawdzono_do == date(2026, 12, 28)
    assert bledy_zmian(pozniejszy, STAN_PRAWNY) == (
        "sprawdzono_do: 28.12.2026 jest późniejsze niż stan prawny programu 27.12.2026",
    )


def test_6_16_estonski_termin_widoczny_do_dnia_wlacznie(monkeypatch: pytest.MonkeyPatch) -> None:
    assert 7 in _ids(_k(SPOLKA_ESTONSKI), date(2027, 1, 31))
    assert 7 not in _ids(_k(SPOLKA_ESTONSKI), date(2027, 2, 1))
    # Sama zmiana Z07 na Miesiącu: 31.01.2027 jest w oknie, 1.02.2027 nie, bo zmiana już nie jest widoczna.
    zmiana = _zmiana("Z07", date(2027, 1, 1), dotyczy=DLA_ESTONSKIEGO, karty=("D09",), terminy=(TERMIN_ESTONSKI,))
    _ustaw(monkeypatch, zmiana)
    assert zmiany_na_miesiac(_k(SPOLKA_ESTONSKI, dzis=date(2027, 1, 31))) == 1
    assert zmiany_na_miesiac(_k(SPOLKA_ESTONSKI, dzis=date(2027, 2, 1))) == 0


def test_6_17_rok_cit_nie_zmienia_zmiany_z_datą_stałą(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw(monkeypatch, _zmiana("Z06", date(2027, 1, 1), dotyczy=DLA_CIT))
    monkeypatch.setattr(cit_usluga, "rok_podatkowy", lambda k, d: Okres(date(2026, 7, 1), date(2027, 6, 30)))
    wiersz = _wiersz(_k(SPOLKA_CIT), DZIEN, 6)
    assert wiersz.od == date(2027, 1, 1)
    assert wiersz.od_opis == "Od 1.01.2027"


# 6.18 do 6.22: wartości z przepisów, kwoty w cytatach, terminy i walidacja.


def test_6_18_ryczalt_od_podmiotu_powiazanego_dla_wszystkich() -> None:
    for firma in (JDG_SKALA, JDG_RYCZALT, SPOLKA_CIT):
        wiersz = _wiersz(_k(firma), DZIEN, 8)
        assert "wynosi 15 % od nadwyżki ponad 100 000,00 zł" in wiersz.zdanie


def test_6_19_najem_wlasnosci_intelektualnej_17_procent() -> None:
    wiersz = _wiersz(_k(JDG_SKALA), DZIEN, 9)
    assert "17 % ryczałtu od pierwszej złotówki" in wiersz.zdanie


def test_6_20_oki_kwoty_sa_w_cytatach_i_walidator_je_przyjmuje() -> None:
    z10 = next(z for z in wczytaj_zmiany().zmiany if z.kod == "Z10")
    cytaty = " ".join(p.cytat for p in z10.podstawy)
    assert "100 000 zł" in cytaty
    assert "25 000 zł" in cytaty
    assert "0,85 %" in cytaty
    assert bledy_zmian(wczytaj_zmiany(), STAN_PRAWNY) == ()


def test_6_21_trzy_odmowy_kwota_wstawka_wpis() -> None:
    zmiana = _zmiana(
        "Z01",
        zdanie="Limit to 20 000 zł i {x}.",
        wartosci=(WartoscTekstu(nazwa="y", klucz="ryczalt.stawka_1b", na_dzien=None),),
    )
    bledy = bledy_zmian(_zmiany(zmiana), STAN_PRAWNY)
    assert bledy == (
        "wiersz 1 (Z01): {x} w zdaniu nie ma wpisu w wartosci ani w terminy",
        "wiersz 1 (Z01): wpis y nie jest użyty w zdaniu",
        "wiersz 1 (Z01): kwota 20 000 zł nie stoi w cytacie żadnej podstawy",
    )


def test_6_22_termin_bez_danych_pokazuje_brak_i_widoczny_rok(monkeypatch: pytest.MonkeyPatch) -> None:
    zmiana = _zmiana(
        "Z07",
        zdanie="Sporządź do {termin}.",
        terminy=(TerminZmiany(nazwa="termin", klucz="cit.nieznany", zdarzenie=date(2026, 12, 31)),),
    )
    _ustaw(monkeypatch, zmiana)
    wiersz = zmiany_prawa(_k(JDG_SKALA), PokazZmianyPrawa(dzien=date(2028, 1, 1))).wiersze[0]
    assert wiersz.zdanie == f"Sporządź do {ZDANIE_BRAK_TERMINU}."
    assert zmiany_prawa(_k(JDG_SKALA), PokazZmianyPrawa(dzien=date(2028, 1, 2))).wiersze == ()
