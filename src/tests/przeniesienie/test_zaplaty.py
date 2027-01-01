"""Zapłaty z czterech starych źródeł i pytanie przy nadwyżce: wartości wpisane ręcznie.

Dane są fikcyjne. Wiersze tabel podaje zwykły słownik zamiast pliku starej bazy, a `cast` mówi mypy,
że taki słownik czyta się jak `Zrodlo`. Oczekiwane kwoty są wpisane ręcznie, nie liczone funkcją.
"""

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from typing import cast

import pytest

from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.wartosci import KOD_ZLA_WARTOSC
from eliczydlo.przeniesienie.zaplaty import (
    KOD_BEZ_ZLOTYCH,
    KOD_BRAK_WALUTY,
    Polaczenie,
    StaraZaplata,
    Strona,
    ZrodloZaplaty,
    polacz,
    zbierz,
)
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

Wiersz = dict[str, int | str | None]

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
IBAN_PLN = "PL61 1090 1014 0000 0712 1981 2874"
IBAN_EUR = "DE89 3704 0044 0532 0130 00"


class _ZrodloWPamieci:
    def __init__(self, tabele: dict[str, list[Wiersz]]) -> None:
        self._tabele = tabele

    def wiersze(self, tabela: str) -> Iterator[Wiersz]:
        return iter(self._tabele.get(tabela, []))


def _zrodlo(**tabele: list[Wiersz]) -> Zrodlo:
    # Bez jawnej kartoteki rachunek własny to PLN, jak w większości testów. Test walut podaje swoją.
    tabele.setdefault("rachunek_bankowy", [_rachunek(IBAN_PLN, "PLN")])
    return cast(Zrodlo, _ZrodloWPamieci(tabele))


def _cel() -> Cel:
    return Cel(sqlite3.connect(":memory:"), (), ZEGAR)


class _Pytanie:
    """Zapisuje, o jakie wybory pytano, i zwraca z góry ustaloną odpowiedź."""

    def __init__(self, odpowiedz: str | None) -> None:
        self.odpowiedz = odpowiedz
        self.pytano: list[tuple[str, ...]] = []

    def __call__(self, wiersze: tuple[StaraZaplata, ...], opcje: tuple[str, ...]) -> str | None:
        self.pytano.append(opcje)
        return self.odpowiedz


def _rachunek(iban: str, waluta: str | None) -> Wiersz:
    return {"id": 1, "iban": iban, "waluta": waluta}


def _wyciag(
    id: int,
    data: str,
    kwota: str,
    *,
    sprzedaz: int | None = None,
    zakup: int | None = None,
    rachunek: str = IBAN_PLN,
) -> Wiersz:
    return {
        "id": id,
        "data_waluty": data,
        "kwota": kwota,
        "rachunek_wlasny": rachunek,
        "faktura_sprzedazy_id": sprzedaz,
        "faktura_zakupu_id": zakup,
    }


def _vat_sprzedazy(id: int, data: str, kwota: str, faktura: int) -> Wiersz:
    return {"id": id, "faktura_sprzedazy_id": faktura, "data_zaplaty": data, "kwota_brutto": kwota}


def _vat_zakupu(id: int, data: str, kwota: str, faktura: int) -> Wiersz:
    return {"id": id, "faktura_zakupu_id": faktura, "data_zaplaty": data, "kwota_brutto": kwota}


def test_wyciag_dopasowany_wprost_daje_jeden_wiersz_123000_gr() -> None:
    z = _zrodlo(wyciag_pozycja=[_wyciag(1, "2026-10-10", "1230.00", sprzedaz=1)])
    pytanie = _Pytanie(None)
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)
    wynik = polacz(zaplaty, 123000, pytanie)

    assert len(zaplaty) == 1
    assert zaplaty[0].rodzaj is ZrodloZaplaty.WYCIAG
    assert zaplaty[0].kwota_gr == 123000
    assert zaplaty[0].waluta == "PLN"
    assert zaplaty[0].kwota_wal is None
    assert zaplaty[0].zrodlo.stara_tabela == "wyciag_pozycja"
    assert zaplaty[0].zrodlo.stare_id == "1"
    assert wynik == Polaczenie(zaplaty=((zaplaty[0],),), niejasne=())
    assert pytanie.pytano == []
    assert cel.ostrzezenia == ()


def test_przelew_i_wpis_reczny_po_1230_zl_daja_jeden_wiersz_z_dwoma_pochodzeniami() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "1230.00", sprzedaz=1)],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "1230.00", 1)],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, pytanie)

    assert len(wynik.zaplaty) == 1
    grupa = wynik.zaplaty[0]
    assert {w.rodzaj for w in grupa} == {ZrodloZaplaty.WYCIAG, ZrodloZaplaty.VAT_KASOWY}
    assert {w.zrodlo.stara_tabela for w in grupa} == {"wyciag_pozycja", "vat_kasowy_zaplata"}
    assert wynik.niejasne == ()
    assert pytanie.pytano == []


def test_pytanie_przy_sumie_nieprzekraczajacej_brutta_zaplat_2_daje_dwie_zaplaty_po_50000_gr() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "500.00", sprzedaz=1)],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "500.00", 1)],
    )
    pytanie = _Pytanie("zaplat_2")

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, pytanie)

    assert pytanie.pytano == [("zaplat_1", "zaplat_2")]
    assert len(wynik.zaplaty) == 2
    assert all(len(grupa) == 1 for grupa in wynik.zaplaty)
    assert [grupa[0].kwota_gr for grupa in wynik.zaplaty] == [50000, 50000]
    # Obie zapłaty razem to 1000,00 zł, a każda osobno 500,00 zł.
    assert sum(grupa[0].kwota_gr or 0 for grupa in wynik.zaplaty) == 100000
    assert wynik.niejasne == ()


def test_pytanie_przy_sumie_nieprzekraczajacej_brutta_zaplat_1_laczy_wiersze_w_jedna_zaplate() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "500.00", sprzedaz=1)],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "500.00", 1)],
    )
    pytanie = _Pytanie("zaplat_1")

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, pytanie)

    assert len(wynik.zaplaty) == 1
    assert len(wynik.zaplaty[0]) == 2
    assert wynik.zaplaty[0][0].kwota_gr == 50000
    # Jedna zapłata 500,00 zł składa się z dwóch wierszy, więc suma zapłat to 50000 gr, a nie 100000.
    assert sum(grupa[0].kwota_gr or 0 for grupa in wynik.zaplaty) == 50000
    assert wynik.niejasne == ()


def test_pytanie_bez_odpowiedzi_trafia_do_niejasnych_a_nie_do_zera() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "500.00", sprzedaz=1)],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "500.00", 1)],
    )

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, _Pytanie(None))

    assert wynik.zaplaty == ()
    assert len(wynik.niejasne) == 1
    assert len(wynik.niejasne[0]) == 2


def test_dwie_daty_daja_dwa_wiersze_bez_pytania() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "1230.00", sprzedaz=1)],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-11", "1230.00", 1)],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, pytanie)

    assert len(wynik.zaplaty) == 2
    assert all(len(grupa) == 1 for grupa in wynik.zaplaty)
    assert [grupa[0].kwota_gr for grupa in wynik.zaplaty] == [123000, 123000]
    assert pytanie.pytano == []


def test_dwa_wiersze_jednego_zrodla_i_jeden_drugiego_daja_wybory_zaplat_2_i_zaplat_3() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "400.00", sprzedaz=1),
            _wyciag(2, "2026-10-10", "400.00", sprzedaz=1),
        ],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "400.00", 1)],
    )
    pytanie = _Pytanie("zaplat_3")

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 120000, pytanie)

    assert pytanie.pytano == [("zaplat_2", "zaplat_3")]
    assert len(wynik.zaplaty) == 3
    assert wynik.niejasne == ()


def test_dwa_przelewy_i_wpis_400_przy_odpowiedzi_zaplat_2_daja_dwie_zaplaty() -> None:
    # Wiersze idą według źródła i id: pierwsze dwa to przelewy, każdy zakłada zapłatę. Wpis ręczny
    # dopina się do pierwszej zapłaty bez wiersza z jego źródła, czyli do przelewu 1.
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "400.00", sprzedaz=1),
            _wyciag(2, "2026-10-10", "400.00", sprzedaz=1),
        ],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "400.00", 1)],
    )
    pytanie = _Pytanie("zaplat_2")

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 120000, pytanie)

    assert pytanie.pytano == [("zaplat_2", "zaplat_3")]
    assert [[(w.rodzaj, w.zrodlo.stare_id) for w in grupa] for grupa in wynik.zaplaty] == [
        [(ZrodloZaplaty.WYCIAG, "1"), (ZrodloZaplaty.VAT_KASOWY, "1")],
        [(ZrodloZaplaty.WYCIAG, "2")],
    ]
    assert wynik.niejasne == ()


def test_przydzial_700_i_530_z_jednego_przelewu_1230_zl_daje_po_jednym_wierszu() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "1230.00")],
        wyciag_pozycja_przypisanie=[
            {"id": 1, "pozycja_id": 1, "faktura_sprzedazy_id": 1, "kwota_grosze": 70000},
            {"id": 2, "pozycja_id": 1, "faktura_sprzedazy_id": 2, "kwota_grosze": 53000},
        ],
    )
    pytanie = _Pytanie(None)
    cel = _cel()

    pierwsza = zbierz(cel, z, Strona.SPRZEDAZ, 1)
    druga = zbierz(cel, z, Strona.SPRZEDAZ, 2)

    assert len(pierwsza) == 1
    assert pierwsza[0].rodzaj is ZrodloZaplaty.PRZYDZIAL
    assert pierwsza[0].kwota_gr == 70000
    assert pierwsza[0].zrodlo.stara_tabela == "wyciag_pozycja_przypisanie"
    assert pierwsza[0].zrodlo.stare_id == "1"
    assert len(druga) == 1
    assert druga[0].kwota_gr == 53000
    assert len(polacz(pierwsza, 123000, pytanie).zaplaty) == 1
    assert len(polacz(druga, 123000, pytanie).zaplaty) == 1
    assert pytanie.pytano == []


def test_zwrot_100_zl_za_zakup_daje_minus_10000_gr() -> None:
    z = _zrodlo(wyciag_pozycja=[_wyciag(3, "2026-10-15", "100.00", zakup=5)])

    zaplaty = zbierz(_cel(), z, Strona.ZAKUP, 5)

    assert len(zaplaty) == 1
    assert zaplaty[0].rodzaj is ZrodloZaplaty.WYCIAG
    assert zaplaty[0].kwota_gr == -10000


def test_wydatek_z_wyciagu_przy_zakupie_daje_dodatnie_123000_gr() -> None:
    z = _zrodlo(wyciag_pozycja=[_wyciag(4, "2026-10-15", "-1230.00", zakup=6)])

    zaplaty = zbierz(_cel(), z, Strona.ZAKUP, 6)

    assert [w.kwota_gr for w in zaplaty] == [123000]


def test_zaplata_bez_rachunku_daje_gotowke_przy_zakupie() -> None:
    z = _zrodlo(zaplata_bez_rachunku=[{"id": 1, "faktura_zakupu_id": 7, "data": "2026-10-07", "kwota": "200.00"}])

    zaplaty = zbierz(_cel(), z, Strona.ZAKUP, 7)

    assert len(zaplaty) == 1
    assert zaplaty[0].rodzaj is ZrodloZaplaty.BEZ_RACHUNKU
    assert zaplaty[0].kwota_gr == 20000
    assert zaplaty[0].waluta == "PLN"
    assert zaplaty[0].zrodlo.stara_tabela == "zaplata_bez_rachunku"


def test_sprzedaz_nie_ma_zrodla_bez_rachunku() -> None:
    z = _zrodlo(zaplata_bez_rachunku=[{"id": 1, "faktura_zakupu_id": 7, "data": "2026-10-07", "kwota": "200.00"}])

    assert zbierz(_cel(), z, Strona.SPRZEDAZ, 7) == ()


def test_vat_kasowy_daje_wiersz_przy_sprzedazy_i_przy_zakupie() -> None:
    z = _zrodlo(
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-12", "300.00", 1)],
        vat_kasowy_zaplata_zakup=[_vat_zakupu(1, "2026-10-13", "100.00", 2)],
    )

    sprzedaz = zbierz(_cel(), z, Strona.SPRZEDAZ, 1)
    zakup = zbierz(_cel(), z, Strona.ZAKUP, 2)

    assert [(w.rodzaj, w.kwota_gr) for w in sprzedaz] == [(ZrodloZaplaty.VAT_KASOWY, 30000)]
    assert [(w.rodzaj, w.kwota_gr) for w in zakup] == [(ZrodloZaplaty.VAT_KASOWY, 10000)]
    assert zakup[0].zrodlo.stara_tabela == "vat_kasowy_zaplata_zakup"


def test_cztery_zrodla_na_fakturze_zakupu_z_roznymi_datami_daja_cztery_wiersze() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(11, "2026-10-05", "-500.00", zakup=7),
            _wyciag(12, "2026-10-06", "-300.00"),
        ],
        wyciag_pozycja_przypisanie_zakup=[
            {"id": 21, "pozycja_id": 12, "faktura_zakupu_id": 7, "kwota_grosze": 30000},
        ],
        zaplata_bez_rachunku=[{"id": 31, "faktura_zakupu_id": 7, "data": "2026-10-07", "kwota": "200.00"}],
        vat_kasowy_zaplata_zakup=[_vat_zakupu(41, "2026-10-08", "100.00", 7)],
    )
    pytanie = _Pytanie(None)

    zaplaty = zbierz(_cel(), z, Strona.ZAKUP, 7)
    wynik = polacz(zaplaty, 110000, pytanie)

    assert {w.rodzaj for w in zaplaty} == set(ZrodloZaplaty)
    assert sorted(w.kwota_gr or 0 for w in zaplaty) == [10000, 20000, 30000, 50000]
    assert len(wynik.zaplaty) == 4
    assert all(len(grupa) == 1 for grupa in wynik.zaplaty)
    assert pytanie.pytano == []


def test_1000_eur_na_rachunku_eur_daje_kwote_walutowa_i_ostrzezenie_bez_zlotych() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "1000.00", sprzedaz=1, rachunek=IBAN_EUR)],
        rachunek_bankowy=[_rachunek(IBAN_EUR, "EUR")],
    )
    pytanie = _Pytanie(None)
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert len(zaplaty) == 1
    assert zaplaty[0].waluta == "EUR"
    assert zaplaty[0].kwota_wal == Decimal("1000.00")
    assert zaplaty[0].kwota_gr is None
    assert [o.kod for o in cel.ostrzezenia] == [KOD_BEZ_ZLOTYCH]
    assert cel.odmowy == ()
    # Zapłata w walucie obcej nie łączy się z niczym i nie trafia do pytania, ale wraca jako osobna zapłata.
    assert polacz(zaplaty, 100000, pytanie) == Polaczenie(zaplaty=((zaplaty[0],),), niejasne=())
    assert pytanie.pytano == []


def test_zaplata_w_eur_razem_z_para_zlotowa_wraca_osobno_a_para_sie_laczy() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "1000.00", sprzedaz=1, rachunek=IBAN_EUR),
            _wyciag(2, "2026-10-10", "1230.00", sprzedaz=1),
        ],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "1230.00", 1)],
        rachunek_bankowy=[_rachunek(IBAN_PLN, "PLN"), _rachunek(IBAN_EUR, "EUR")],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, pytanie)

    assert [[(w.rodzaj, w.zrodlo.stare_id) for w in grupa] for grupa in wynik.zaplaty] == [
        [(ZrodloZaplaty.WYCIAG, "1")],
        [(ZrodloZaplaty.WYCIAG, "2"), (ZrodloZaplaty.VAT_KASOWY, "1")],
    ]
    assert wynik.zaplaty[0][0].kwota_gr is None
    assert wynik.zaplaty[0][0].kwota_wal == Decimal("1000.00")
    # Sama para 1230 zł ma sumę 2460 zł, a po odjęciu dubla mieści się w brutto 1230 zł, więc łączy się sama.
    assert pytanie.pytano == []
    assert wynik.niejasne == ()


def test_dwa_przelewy_tej_samej_daty_i_kwoty_wyciag_i_przydzial_daja_dwie_zaplaty_bez_pytania() -> None:
    # Pozycja 1 płaci fakturę wprost, a pozycja 2 płaci tę samą fakturę przydziałem. To dwie wpłaty z wyciągu,
    # więc nie ma dubla do połączenia i nie ma pytania.
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "1230.00", sprzedaz=1),
            _wyciag(2, "2026-10-10", "1230.00"),
        ],
        wyciag_pozycja_przypisanie=[
            {"id": 1, "pozycja_id": 2, "faktura_sprzedazy_id": 1, "kwota_grosze": 123000},
        ],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 123000, pytanie)

    assert pytanie.pytano == []
    assert [[(w.rodzaj, w.zrodlo.stare_id) for w in grupa] for grupa in wynik.zaplaty] == [
        [(ZrodloZaplaty.WYCIAG, "1")],
        [(ZrodloZaplaty.PRZYDZIAL, "1")],
    ]
    assert wynik.niejasne == ()


def test_zakup_w_eur_zapisuje_wydatek_jako_dodatnia_kwote_walutowa() -> None:
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(2, "2026-10-11", "-250.50", zakup=9, rachunek=IBAN_EUR)],
        rachunek_bankowy=[_rachunek(IBAN_EUR, "EUR")],
    )
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.ZAKUP, 9)

    assert [(w.kwota_wal, w.kwota_gr) for w in zaplaty] == [(Decimal("250.50"), None)]
    assert len(cel.ostrzezenia) == 1


@pytest.mark.parametrize("kartoteka", [[], [_rachunek(IBAN_PLN, None)]], ids=["brak_rachunku", "brak_waluty"])
def test_rachunek_bez_waluty_w_kartotece_to_odmowa_wiersza(kartoteka: list[Wiersz]) -> None:
    z = _zrodlo(wyciag_pozycja=[_wyciag(1, "2026-10-10", "1230.00", sprzedaz=1)], rachunek_bankowy=kartoteka)
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert zaplaty == ()
    assert [o.kod for o in cel.odmowy] == [KOD_BRAK_WALUTY]
    assert cel.odmowy[0].zrodla == (Pochodzenie("wyciag_pozycja", "1"),)


def test_zla_data_wyciagu_odrzuca_tylko_jej_wiersz_z_tabela_i_polem() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-13-45", "1230.00", sprzedaz=1),
            _wyciag(2, "2026-10-11", "500.00", sprzedaz=1),
        ],
    )
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert [w.zrodlo.stare_id for w in zaplaty] == ["2"]
    assert [o.kod for o in cel.odmowy] == [KOD_ZLA_WARTOSC]
    assert cel.odmowy[0].zrodla == (Pochodzenie("wyciag_pozycja", "1"),)
    assert "Wiersz wyciag_pozycja nr 1: pole data_waluty ma wartość '2026-13-45'" in cel.odmowy[0].opis


def test_zla_data_zaplaty_bez_rachunku_to_odmowa_z_tabela_i_polem() -> None:
    z = _zrodlo(zaplata_bez_rachunku=[{"id": 5, "faktura_zakupu_id": 7, "data": "2026-02-30", "kwota": "200.00"}])
    cel = _cel()

    assert zbierz(cel, z, Strona.ZAKUP, 7) == ()
    assert [o.kod for o in cel.odmowy] == [KOD_ZLA_WARTOSC]
    assert cel.odmowy[0].zrodla == (Pochodzenie("zaplata_bez_rachunku", "5"),)
    assert "pole data ma wartość '2026-02-30'" in cel.odmowy[0].opis


def test_2460_i_trzy_wiersze_po_1230_pytaja_i_nie_laczą_sie_same() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "1230.00", sprzedaz=1),
            _wyciag(2, "2026-10-10", "1230.00"),
        ],
        wyciag_pozycja_przypisanie=[
            {"id": 1, "pozycja_id": 2, "faktura_sprzedazy_id": 1, "kwota_grosze": 123000},
        ],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "1230.00", 1)],
    )
    # Pozycja 1 i przydział z pozycji 2 to dwie wpłaty z wyciągu, a wpis ręczny to trzeci wiersz.
    # Dwie wpłaty z wyciągu to minimum, więc wybór zaczyna się od zaplat_2.
    pytanie = _Pytanie("zaplat_2")

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 246000, pytanie)

    assert pytanie.pytano == [("zaplat_2", "zaplat_3")]
    assert [[(w.rodzaj, w.zrodlo.stare_id) for w in grupa] for grupa in wynik.zaplaty] == [
        [(ZrodloZaplaty.WYCIAG, "1"), (ZrodloZaplaty.VAT_KASOWY, "1")],
        [(ZrodloZaplaty.PRZYDZIAL, "1")],
    ]
    assert wynik.niejasne == ()


def test_3000_z_dwiema_grupami_pyta_przy_kazdej() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "1500.00", sprzedaz=1),
            _wyciag(2, "2026-10-11", "1500.00", sprzedaz=1),
        ],
        vat_kasowy_zaplata=[
            _vat_sprzedazy(1, "2026-10-10", "1500.00", 1),
            _vat_sprzedazy(2, "2026-10-11", "1500.00", 1),
        ],
    )
    pytanie = _Pytanie("zaplat_1")

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 300000, pytanie)

    assert pytanie.pytano == [("zaplat_1", "zaplat_2"), ("zaplat_1", "zaplat_2")]
    assert len(wynik.zaplaty) == 2
    assert [len(grupa) for grupa in wynik.zaplaty] == [2, 2]


def test_laczenie_ktore_nie_miesci_sie_w_brutto_pyta() -> None:
    # Suma 2460,00 przekracza brutto 1000,00, ale po odjęciu dubla 1230,00 dalej go przekracza.
    z = _zrodlo(
        wyciag_pozycja=[_wyciag(1, "2026-10-10", "1230.00", sprzedaz=1)],
        vat_kasowy_zaplata=[_vat_sprzedazy(1, "2026-10-10", "1230.00", 1)],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), 100000, pytanie)

    assert pytanie.pytano == [("zaplat_1", "zaplat_2")]
    assert wynik.zaplaty == ()
    assert len(wynik.niejasne) == 1


def test_korekta_minus_1230_ze_zwrotami_minus_500_i_minus_500_nie_laczy_sie() -> None:
    # Dwa zwroty z tego samego wyciągu to dwie różne operacje, więc się nie łączą i nie ma pytania.
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "-500.00", sprzedaz=1),
            _wyciag(2, "2026-10-10", "-500.00", sprzedaz=1),
        ],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), -123000, pytanie)

    assert pytanie.pytano == []
    assert [[w.kwota_gr for w in grupa] for grupa in wynik.zaplaty] == [[-50000], [-50000]]
    assert wynik.niejasne == ()


def test_korekta_minus_1230_z_roznymi_zrodlami_nie_pyta_bo_to_dwie_zaplaty() -> None:
    # Zwrot z pozycji wyciągu i przydział z drugiej pozycji to dwie różne pozycje wyciągu, czyli dwie zapłaty.
    # Dwa wiersze z wyciągu nie tworzą dubla, więc nie ma czego łączyć ani o co pytać.
    z = _zrodlo(
        wyciag_pozycja=[
            _wyciag(1, "2026-10-10", "-500.00", sprzedaz=1),
            _wyciag(2, "2026-10-10", "-500.00"),
        ],
        wyciag_pozycja_przypisanie=[
            {"id": 1, "pozycja_id": 2, "faktura_sprzedazy_id": 1, "kwota_grosze": 50000},
        ],
    )
    pytanie = _Pytanie(None)

    wynik = polacz(zbierz(_cel(), z, Strona.SPRZEDAZ, 1), -123000, pytanie)

    assert pytanie.pytano == []
    assert [[w.kwota_gr for w in grupa] for grupa in wynik.zaplaty] == [[-50000], [-50000]]
    assert wynik.niejasne == ()
